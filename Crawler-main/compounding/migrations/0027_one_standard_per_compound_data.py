"""Before the "one active standard per compound" constraint: keep only the newest active standard of each
compound (older versions stay as history), and move batch results to matched / not matched."""
from django.db import migrations


def forwards(apps, schema_editor):
    StandardCurve = apps.get_model("compounding", "StandardCurve")
    DetectedBatch = apps.get_model("compounding", "DetectedBatch")
    seen = set()
    for standard in StandardCurve.objects.filter(is_active=True).order_by("compound_code", "-version"):
        if standard.compound_code in seen:
            StandardCurve.objects.filter(pk=standard.pk).update(is_active=False)
        seen.add(standard.compound_code)
    DetectedBatch.objects.filter(result="ok").update(result="matched")
    DetectedBatch.objects.filter(result__in=["variation", "major"]).update(result="not_matched")


class Migration(migrations.Migration):
    dependencies = [("compounding", "0026_iot_auto_log")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
