from typing import Any


def recover_zone_times(
    snapshot: dict[str, Any] | None, samples: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Fill empty totals from recorded HR, preserving the workout's saved bounds."""
    if not snapshot or any((zone.get("time_s") or 0) > 0 for zone in snapshot["zones"]):
        return snapshot
    zones = [{**zone, "time_s": 0.0} for zone in snapshot["zones"]]
    for sample, following in zip(samples, samples[1:]):
        heart_rate = sample.get("hr")
        if heart_rate is None:
            continue
        duration = max(0, min(30, following["t"] - sample["t"]))
        for zone in zones:
            maximum = zone.get("max_bpm")
            if heart_rate >= zone["min_bpm"] and (maximum is None or heart_rate <= maximum):
                zone["time_s"] += duration
                break
    return {**snapshot, "zones": zones}
