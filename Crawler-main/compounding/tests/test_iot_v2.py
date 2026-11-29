from __future__ import annotations

from datetime import date, timedelta

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from compounding import iot_samples, iot_segments, iot_standards
from compounding.iot_segments import ms_to_datetime
from compounding.models import (
    CompoundingIoTRun as Run,
    CompoundingMBPlan,
    CompoundingPlan,
    DetectedBatch,
    IoTRunAudit,
    StandardCurve,
)
from compounding.tests.iot_fixtures import ag7020, build_payloads, idle, ist_ms, make_detected_batch
from compounding.tests.test_iot_daily import SETTINGS, user_with

MACHINE = "mixing-mill-2"
DAY = date(2026, 11, 28)


def dip_and_surge(t: int, duration: int) -> float:
    """One batch with a one-minute dip 10 minutes in, followed by a surge above 90 A 11 minutes in."""
    if 600 <= t < 660:
        return 39.0
    if 660 <= t < 720:
        return 105.0
    return ag7020(t, duration)


@override_settings(**SETTINGS)
class DetectionTests(TestCase):
    def test_a_surge_after_a_short_dip_does_not_split_the_batch(self) -> None:
        plan = [(idle, "09:15", "09:23"), (dip_and_surge, "09:23", "09:42"), (ag7020, "09:42", "10:00"),
                (ag7020, "10:00", "10:18"), (idle, "10:18", "10:25")]
        rows = [{"ts_ms": p["ts"], "avg_current": p["raw"]["avg_current"]} for p in build_payloads(plan, day=DAY)]
        batches = [s for s in iot_segments.segment_samples(rows, machine_id=MACHINE) if s.state == "batch"]
        self.assertEqual(len(batches), 3)
        for segment, start in zip(batches, ("09:23", "09:42", "10:00")):
            self.assertLess(abs(segment.start_ts - ist_ms(start, DAY)), 90_000)

    def test_twelve_minute_night_batches_are_not_merged(self) -> None:
        plan = [(idle, "00:20", "00:24"), (ag7020, "00:24", "00:36:30"), (ag7020, "00:36:30", "00:51"),
                (idle, "00:51", "00:56")]
        rows = [{"ts_ms": p["ts"], "avg_current": p["raw"]["avg_current"]} for p in build_payloads(plan, day=DAY)]
        batches = [s for s in iot_segments.segment_samples(rows, machine_id=MACHINE) if s.state == "batch"]
        self.assertEqual(len(batches), 2)

    def test_catch_up_detects_past_days_once(self) -> None:
        plan = [(idle, "09:00", "09:10"), (ag7020, "09:10", "09:28"), (idle, "09:28", "09:35")]
        iot_samples.store_payloads(MACHINE, build_payloads(plan, day=DAY))
        with self.settings(IOT_BACKFILL_SINCE=DAY.isoformat(), IOT_PORTAL_URL=""):
            first = iot_segments.catch_up(MACHINE)
            second = iot_segments.catch_up(MACHINE)
        self.assertEqual([item["batches"] for item in first], [1])
        self.assertEqual(second, [])
        iot_segments.detect_day(MACHINE, DAY)
        self.assertEqual(DetectedBatch.objects.count(), 1)


@override_settings(**SETTINGS)
class LinkingTests(TestCase):
    def setUp(self) -> None:
        cache.clear()
        self.plan = CompoundingPlan.objects.create(plan_date=DAY, cjc_number=980)
        CompoundingMBPlan.objects.create(plan=self.plan, compound_code="AG-7020", total_quantity=10)
        plan = [(idle, "09:00", "09:10"), (ag7020, "09:10", "09:28"), (ag7020, "09:28", "09:46"),
                (ag7020, "09:46", "10:04"), (idle, "10:04", "10:15")]
        iot_samples.store_payloads(MACHINE, build_payloads(plan, day=DAY))

    def manual(self, start, end, compound="AG-7020", **extra):
        return Run.objects.create(
            plan=self.plan, machine_id=MACHINE, compound_code=compound,
            started_at=ms_to_datetime(ist_ms(start, DAY)), ended_at=ms_to_datetime(ist_ms(end, DAY)), **extra,
        )

    def test_duplicate_entries_keep_one(self) -> None:
        kept = self.manual("09:28", "09:46", stock_quality="good")
        twin = self.manual("09:29", "09:46")
        iot_segments.detect_day(MACHINE, DAY)
        kept.refresh_from_db()
        twin.refresh_from_db()
        self.assertEqual(twin.flag, "duplicate")
        self.assertIsNotNone(kept.detected_batch)
        self.assertTrue(IoTRunAudit.objects.filter(run=twin, action="duplicate").exists())
        iot_segments.detect_day(MACHINE, DAY)
        self.assertEqual(Run.objects.count(), 4)

    def test_a_long_entry_does_not_double_count_batches_that_have_entries(self) -> None:
        long = self.manual("09:08", "10:05")
        second = self.manual("09:28", "09:46")
        iot_segments.detect_day(MACHINE, DAY)
        iot_segments.detect_day(MACHINE, DAY)
        linked = DetectedBatch.objects.filter(log_run__isnull=False)
        self.assertEqual(linked.count(), 3)
        self.assertEqual(len(set(linked.values_list("log_run_id", flat=True))), 3)
        second.refresh_from_db()
        long.refresh_from_db()
        self.assertEqual(second.source, "operator")
        self.assertEqual(Run.objects.filter(flag="").count(), 3)

    def test_bulk_assign(self) -> None:
        iot_segments.detect_day(MACHINE, DAY)
        self.client.force_login(user_with(["compounding_board"], "assigner"))
        url = reverse("compounding:iot_assign")
        page = self.client.get(url, {"date": DAY.isoformat()})
        self.assertContains(page, "Shift 1")
        ids = [str(pk) for pk in DetectedBatch.objects.values_list("pk", flat=True)]
        self.client.post(url, {"date": DAY.isoformat(), "compound_code": "AG-7020", "batch": ids[:2]})
        self.assertEqual(DetectedBatch.objects.filter(compound_code="AG-7020").count(), 2)
        self.assertEqual(Run.objects.filter(compound_code="AG-7020", stock_quality="").count(), 2)


@override_settings(**SETTINGS)
class OneStandardPerCompoundTests(TestCase):
    def seed(self, count: int, first: date = date(2026, 11, 1)):
        return [
            make_detected_batch(ag7020, "10:00", "10:15:30", day=first + timedelta(days=index), compound="AG-7020",
                                scale=0.97 + (index % 7) * 0.01)
            for index in range(count)
        ]

    def test_batches_from_many_days_make_one_standard_and_one_row(self) -> None:
        self.seed(14)
        self.assertEqual(iot_standards.auto_build(["AG-7020"]), [])
        extra = make_detected_batch(ag7020, "11:00", "11:15:30", day=date(2026, 11, 20), compound="AG-7020")
        self.assertEqual(iot_standards.auto_build(["AG-7020"]), ["AG-7020"])
        rows = iot_standards.overview()
        self.assertEqual([(r["compound"], r["total"], r["days"]) for r in rows], [("AG-7020", 15, 15)])
        self.assertTrue(rows[0]["preview"]["median"])
        extra.refresh_from_db()
        self.assertIn(extra.result, {"matched", "not_matched"})

    def test_only_one_active_standard_per_compound(self) -> None:
        StandardCurve.objects.create(machine_id=MACHINE, compound_code="X", version=1, built_from_n=15)
        with self.assertRaises(IntegrityError), transaction.atomic():
            StandardCurve.objects.create(machine_id=MACHINE, compound_code="X", version=2, built_from_n=15)


@override_settings(**SETTINGS)
class PastDayPollingTests(TestCase):
    def setUp(self) -> None:
        self.client.force_login(user_with(["compounding_board"], "poller"))

    def test_past_date_page_is_marked_not_to_poll(self) -> None:
        past = self.client.get(reverse("compounding:iot_dashboard"), {"date": "2026-04-06"})
        self.assertContains(past, 'const iotPastDay = "2026\\u002D04\\u002D06";')
        self.assertContains(past, "return !iotPastDay && !selectedRange;")
        today = self.client.get(reverse("compounding:iot_dashboard"))
        self.assertContains(today, 'const iotPastDay = "";')

    def test_catchup_cron_is_for_the_scheduler_only(self) -> None:
        self.assertEqual(self.client.get(reverse("compounding:iot_cron_catchup")).status_code, 403)
