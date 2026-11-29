"""Enquiries forwarded to Marketing from the Negotiation page, and the shared follow-up limit."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from dashboard.follow_up_templates import max_auto_followups
from enquiries import auto_follow_up, scheduler
from enquiries.constants import MAX_AUTO_FOLLOWUPS
from enquiries.models import EnquiryAssignment, EnquiryContact, FollowUpSent, FollowUpStart
from kyc.models import Department
from marketing import campaigns, lost
from marketing.forms import CampaignForm
from marketing.models import MarketingLead

SETTINGS = dict(FOLLOW_UP_MAX_COUNT=MAX_AUTO_FOLLOWUPS, FOLLOW_UP_CLOSE_AFTER_DAYS=2,
                STATICFILES_STORAGE="django.contrib.staticfiles.storage.StaticFilesStorage")


def _enquiry(enquiry_id, status="open"):
    return {"enquiry_id": enquiry_id, "status": status, "customer_name": f"Customer {enquiry_id}",
            "subject": f"Gasket {enquiry_id}", "customer_reference": "", "remarks": "",
            "received_at_dt": timezone.now() - timedelta(days=30)}


class Base(TestCase):
    def setUp(self):
        call_command("seed_departments", stdout=mock.MagicMock())
        self.user = get_user_model().objects.create_user("rep", "rep@example.com", "x")
        self.client.force_login(self.user)

    def forward(self, enquiry_id, department="Marketing", **extra):
        return EnquiryAssignment.objects.create(enquiry_id=enquiry_id, assigned_by=self.user, comment="Please call them",
                                                to_department=Department.objects.get(name=department), **extra)


@override_settings(**SETTINGS)
class ForwardedLeadTests(Base):
    def test_a_forwarded_enquiry_is_listed_whatever_its_status(self):
        statuses = ("open", "closed", "accepted", "converted")
        for s in statuses:
            self.forward(f"E-{s}")
        rows = lost.build_lost_leads([_enquiry(f"E-{s}", s) for s in statuses])
        self.assertEqual({r["enquiry_id"] for r in rows}, {f"E-{s}" for s in statuses})
        self.assertEqual({r["kind"] for r in rows}, {lost.FORWARDED})
        self.assertEqual({r["source_badge"] for r in rows}, {"Forwarded from Negotiation"})

    def test_other_departments_do_not_bring_it_to_marketing(self):
        self.forward("E1", "Sales")
        self.assertEqual(lost.build_lost_leads([_enquiry("E1")]), [])

    def test_rejected_enquiries_appear_as_before_and_once(self):
        self.forward("E2")
        self.forward("E2", status="COMPLETED")
        rows = {r["enquiry_id"]: r for r in lost.build_lost_leads([_enquiry("E1", "rejected"), _enquiry("E2", "rejected")])}
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows["E1"]["kind"], rows["E1"]["source_badge"], rows["E1"]["forward"]),
                         (lost.REJECTED, "Rejected", None))
        self.assertEqual(rows["E2"]["kind"], lost.REJECTED)
        self.assertEqual(rows["E2"]["forward"].status, "PENDING")  # the open forward wins

    def test_progress_filter_and_counters(self):
        self.forward("P")
        self.forward("W", status="IN_PROGRESS")
        self.forward("D", status="COMPLETED")
        self.forward("R")
        rows = lost.build_lost_leads([_enquiry("P"), _enquiry("W"), _enquiry("D"), _enquiry("R", "rejected"),
                                      _enquiry("X", "rejected"), _enquiry("Y")])
        self.assertEqual({r["enquiry_id"]: r["progress"] for r in rows},
                         {"P": "action", "W": "running", "D": "done", "R": "action", "X": "action"})
        only, chosen = lost.filter_leads(rows, {"kind": "forwarded"})
        self.assertEqual({r["enquiry_id"] for r in only}, {"P", "W", "D", "R"})
        self.assertEqual(chosen["kind"], "forwarded")
        s = lost.summarise(rows)
        self.assertEqual((s["total"], s["rejected"], s["no_response"], s["forwarded"], s["action"], s["running"], s["done"]),
                         (5, 2, 0, 4, 3, 1, 1))
        self.assertEqual(s["by_reason"], [("Reason not recorded", 2)])  # only the lost ones

    def test_forwarding_from_negotiation_shows_on_the_marketing_pages(self):
        enquiry = _enquiry("ENQ-1")
        with mock.patch("enquiries.services.fetch_enquiry", return_value=enquiry), \
                mock.patch("enquiries.services.list_enquiries", return_value=[enquiry]), \
                mock.patch("enquiries.services.update_enquiry") as update, \
                mock.patch("enquiries.views._get_api_root", return_value="http://svc"):
            board = reverse("marketing:board")
            self.assertNotContains(self.client.get(board), "ENQ-1")
            self.client.post(reverse("enquiries:negotiation_forward", args=["ENQ-1"]),
                             {"department": Department.objects.get(name="Marketing").pk, "comment": "Offer a trial"})
            page = self.client.get(board)  # at once: nothing is cached
            self.assertContains(page, "ENQ-1")
            self.assertContains(page, '<option value="forwarded">Forwarded from Negotiation</option>', html=True)
            self.assertContains(page, "Offer a trial")
            self.assertContains(page, "No response after 4 reminders")
            self.assertNotContains(page, "5 reminders")
            self.assertContains(self.client.get(board, {"kind": "forwarded"}), "ENQ-1")
            self.assertNotContains(self.client.get(board, {"kind": "rejected"}), "ENQ-1")
            detail = self.client.get(reverse("marketing:detail", args=["ENQ-1"]))
            self.assertContains(detail, "Forwarded from Negotiation")
            self.assertNotContains(detail, "Mark as accepted")
            for action in ("mark_accepted", "revive", "set_reason"):
                self.client.post(reverse("marketing:detail", args=["ENQ-1"]), {"action": action, "lost_reason": "price"})
            update.assert_not_called()  # the enquiry's own status never changes
        self.assertFalse(MarketingLead.objects.exclude(lost_reason="").exists())

    def test_the_detail_page_of_a_lost_enquiry_keeps_its_actions(self):
        with mock.patch("enquiries.services.fetch_enquiry", return_value=_enquiry("ENQ-1", "rejected")):
            detail = self.client.get(reverse("marketing:detail", args=["ENQ-1"]))
        for text in ("What was lost", "Reason lost", "Win back", "Mark as accepted", "Revive as new enquiry"):
            self.assertContains(detail, text)

    def test_campaigns_never_email_a_forwarded_enquiry(self):
        EnquiryContact.objects.create(enquiry_id="E1", customer_email="buyer@acme.example")
        self.forward("E1")
        audience = campaigns.build_audience(lost.build_lost_leads([_enquiry("E1")]), {})
        self.assertEqual(audience["recipients"], [])
        self.assertIn("forwarded", audience["skipped"][0]["reason"])
        self.assertNotIn("forwarded", dict(CampaignForm().fields["kind"].choices))

    @override_settings(FOLLOW_UP_AUTO_ENABLED=True, FOLLOW_UP_AUTO_DRY_RUN=True)
    def test_forwarding_starts_no_automatic_emails(self):
        self.forward("E1")
        scheduler.marketing_lead_step([_enquiry("E1")])
        self.assertFalse(MarketingLead.objects.exists())
        self.assertFalse(FollowUpStart.objects.filter(stage=auto_follow_up.MARKETING_STAGE).exists())


@override_settings(**SETTINGS)
class FollowUpLimitTests(Base):
    def _sent(self, enquiry_id, count):
        for n in range(count):
            FollowUpSent.objects.create(enquiry_id=enquiry_id, sent_by=self.user, status=FollowUpSent.STATUS_SENT,
                                        sent_at=timezone.now() - timedelta(days=10 + n))

    def test_four_unanswered_follow_ups_are_no_response(self):
        self._sent("E4", 4)
        self._sent("E3", 3)
        rows = lost.build_lost_leads([_enquiry("E4"), _enquiry("E3")])
        self.assertEqual([(r["enquiry_id"], r["kind"], r["source_badge"]) for r in rows],
                         [("E4", lost.NO_RESPONSE, "No response after 4 reminders")])

    def test_board_and_marketing_share_one_limit(self):
        from enquiries import views as enquiry_views
        self.assertEqual((MAX_AUTO_FOLLOWUPS, max_auto_followups()), (4, 4))
        self.assertEqual(enquiry_views._follow_up_stopped_reason(_enquiry("E"), 3), "")
        self.assertTrue(enquiry_views._follow_up_stopped_reason(_enquiry("E"), 4))
        with override_settings(FOLLOW_UP_MAX_COUNT=3):
            self._sent("E3", 3)
            self.assertEqual(lost.build_lost_leads([_enquiry("E3")])[0]["kind"], lost.NO_RESPONSE)
            self.assertTrue(enquiry_views._follow_up_stopped_reason(_enquiry("E"), 3))
