"""The standard current graph of each compound, built from its normal detected batches.

Normal batches: finished, linked to the compound through the operator's entry, with a load point, and not
excluded by an admin. A standard needs IOT_STANDARD_MIN_BATCHES (15; 30 recommended). Curves are aligned at
load_ts and resampled every 10 s; the standard is the median with a 5th-95th percentile band. The standard
duration, energy, peak, time to peak and steady current are stored as median + allowed range (same
percentiles, never narrower than the minimum ranges in iot_config.min_allowed_range). Standards are versioned; rebuilding with an unchanged set of batches keeps the current version.
"""
from __future__ import annotations

import math
import statistics
from datetime import timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from django.conf import settings
from django.db import transaction

from . import iot_config
from .models import IST_TIMEZONE, DetectedBatch, StandardCurve

STAT_FIELDS = ("duration_s", "energy_kwh", "peak_current", "time_to_peak_s", "steady_current")


class StandardBuildError(ValueError):
    pass


def _machine_id() -> str:
    return (getattr(settings, "IOT_MACHINE_ID_DEFAULT", "") or "").strip()


def active_standard(compound_code: str) -> Optional[StandardCurve]:
    if not compound_code:
        return None
    return StandardCurve.objects.filter(compound_code=compound_code, is_active=True).order_by("-version").first()


def active_standards() -> List[StandardCurve]:
    return list(StandardCurve.objects.filter(is_active=True).order_by("compound_code"))


def normal_batches(compound_code: str):
    """The compound's usable batches from every day, within the lookback window of its newest one."""
    usable = DetectedBatch.objects.filter(
        compound_code=compound_code,
        excluded=False,
        is_open=False,
        is_partial=False,
        load_at__isnull=False,
    ).exclude(curve=[]).exclude(log_run__compound_needs_confirm=True)
    newest = usable.order_by("-start_at").values_list("start_at", flat=True).first()
    if newest is None:
        return usable
    return usable.filter(start_at__gte=newest - timedelta(days=iot_config.standard_lookback_days()))


def readiness(compound_code: str) -> Tuple[int, int]:
    """(normal batches so far, batches needed)."""
    return normal_batches(compound_code).count(), iot_config.standard_min_batches()


def percentile(values: Sequence[float], pct: float) -> float:
    ordered = sorted(values)
    if not ordered:
        raise ValueError("no values")
    position = (len(ordered) - 1) * pct / 100.0
    low, high = math.floor(position), math.ceil(position)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def band(values: Sequence[float]) -> Tuple[float, float, float]:
    """(median, low, high) with low/high at the configured percentiles."""
    low_pct, high_pct = iot_config.standard_percentiles()
    return statistics.median(values), percentile(values, low_pct), percentile(values, high_pct)


def _stat(name: str, values: Iterable[Optional[float]]) -> Optional[Dict[str, float]]:
    """Median and allowed range (5th-95th percentile, widened to at least the configured minimum)."""
    numbers = [float(value) for value in values if value is not None]
    if not numbers:
        return None
    median, low, high = band(numbers)
    margin = iot_config.min_allowed_range(name, median)
    low, high = min(low, median - margin), max(high, median + margin)
    return {"median": round(median, 2), "low": round(low, 2), "high": round(high, 2)}


def build_standard(compound_code: str, *, user=None, force: bool = False) -> StandardCurve:
    """Build the compound's next standard version and make it active."""
    minimum = iot_config.standard_min_batches()
    batches = list(normal_batches(compound_code).order_by("start_at"))
    if len(batches) < minimum:
        raise StandardBuildError(
            f"Standard not ready for {compound_code} ({len(batches)}/{minimum} normal batches; 30 recommended)."
        )
    source_ids = sorted(batch.pk for batch in batches)
    current = active_standard(compound_code)
    if current is not None and not force and sorted(current.source_batch_ids or []) == source_ids:
        return current

    step = iot_config.curve_step_s()
    by_index: Dict[int, List[float]] = {}
    for batch in batches:
        for index, value in enumerate(batch.curve or []):
            by_index.setdefault(index, []).append(float(value))
    # Keep the stretch most batches reach, so a few long batches don't define the tail alone.
    needed = max(3, math.ceil(len(batches) / 2))
    points = []
    for index in sorted(by_index):
        values = by_index[index]
        if len(values) < needed:
            continue
        median, low, high = band(values)
        points.append({"t": index * step, "median": round(median, 1), "lower": round(low, 1), "upper": round(high, 1)})
    stats: Dict[str, Any] = {}
    for name in STAT_FIELDS:
        stat = _stat(name, (getattr(batch, name) for batch in batches))
        if stat is not None:
            stats[name] = stat

    with transaction.atomic():
        latest = (
            StandardCurve.objects.select_for_update().filter(compound_code=compound_code).order_by("-version").first()
        )
        StandardCurve.objects.filter(compound_code=compound_code, is_active=True).update(is_active=False)
        standard = StandardCurve.objects.create(
            machine_id=_machine_id(),
            compound_code=compound_code,
            version=(latest.version if latest else 0) + 1,
            built_from_n=len(batches),
            source_batch_ids=source_ids,
            step_s=step,
            points=points,
            stats=stats,
            is_active=True,
            created_by=user,
        )
    # Every past batch of the compound is judged again against the new standard.
    from . import iot_compare

    for batch in DetectedBatch.objects.filter(compound_code=compound_code, is_open=False):
        iot_compare.compare_batch(batch)
    return standard


def compounds_seen() -> List[str]:
    # order_by() matters: the model's default ordering would otherwise make distinct() return every batch.
    return list(
        DetectedBatch.objects.exclude(compound_code="")
        .order_by("compound_code")
        .values_list("compound_code", flat=True)
        .distinct()
    )


def preview(standard: Optional[StandardCurve], width: int = 160, height: int = 44) -> Optional[Dict[str, str]]:
    """SVG polyline points for a small picture of the standard curve and its band."""
    if standard is None or len(standard.points) < 2:
        return None
    points = standard.points
    last = points[-1]["t"] or 1
    top = max(point["upper"] for point in points) or 1

    def xy(t: float, value: float) -> str:
        return f"{t / last * width:.1f},{height - value / top * height:.1f}"

    upper = [xy(p["t"], p["upper"]) for p in points]
    lower = [xy(p["t"], p["lower"]) for p in reversed(points)]
    return {"band": " ".join(upper + lower), "median": " ".join(xy(p["t"], p["median"]) for p in points)}


def overview() -> List[Dict[str, Any]]:
    """One row per compound, counted across all days."""
    minimum = iot_config.standard_min_batches()
    rows = []
    for compound in compounds_seen():
        starts = list(
            DetectedBatch.objects.filter(compound_code=compound, is_open=False, is_partial=False)
            .order_by("start_at")
            .values_list("start_at", flat=True)
        )
        days = sorted({start.astimezone(IST_TIMEZONE).date() for start in starts})
        count = normal_batches(compound).count()
        standard = active_standard(compound)
        rows.append({
            "compound": compound,
            "total": len(starts),
            "days": len(days),
            "first_day": days[0] if days else None,
            "last_day": days[-1] if days else None,
            "count": count,
            "needed": minimum,
            "ready": count >= minimum,
            "standard": standard,
            "preview": preview(standard),
        })
    return rows


def auto_build(compounds: Iterable[str]) -> List[str]:
    """Build the first standard of any of these compounds that has just reached the minimum."""
    built = []
    for compound in sorted({code for code in compounds if code}):
        if active_standard(compound) is None and normal_batches(compound).count() >= iot_config.standard_min_batches():
            build_standard(compound)
            built.append(compound)
    return built


def rebuild_all(*, user=None) -> List[Dict[str, Any]]:
    """Rebuild every compound with enough batches (the weekly cron). Unchanged sets keep their version."""
    report = []
    for row in overview():
        if not row["ready"]:
            report.append({"compound": row["compound"], "built": False, "batches": row["count"]})
            continue
        before = row["standard"]
        standard = build_standard(row["compound"], user=user)
        report.append({"compound": row["compound"], "built": before is None or before.pk != standard.pk,
                       "version": standard.version, "batches": row["count"]})
    return report
