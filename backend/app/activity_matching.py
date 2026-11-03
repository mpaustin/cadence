"""Rules for identifying two recordings of the same ride."""

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo


def _timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _durations(activity: dict[str, Any]) -> list[float]:
    return [
        float(value) for value in (
            activity.get("moving_time_s"), activity.get("elapsed_time_s")
        ) if value
    ]


def activities_match(first: dict[str, Any], second: dict[str, Any],
                     timezone_name: str) -> bool:
    first_start = _timestamp(first["started_at"])
    second_start = _timestamp(second["started_at"])
    # A distance-less companion can cover only part of a ride, or extend
    # beyond either end. Compare wall-clock intervals before the ordinary
    # same-ride duration/start checks; merging clips samples to the ride.
    if not first.get("distance_m") or not second.get("distance_m"):
        first_duration = first.get("elapsed_time_s") or first.get("moving_time_s")
        second_duration = second.get("elapsed_time_s") or second.get("moving_time_s")
        if not first_duration or not second_duration:
            return False
        first_end = first_start + timedelta(seconds=first_duration)
        second_end = second_start + timedelta(seconds=second_duration)
        return max(first_start, second_start) < min(first_end, second_end)

    timezone = ZoneInfo(timezone_name)
    if first_start.astimezone(timezone).date() != second_start.astimezone(timezone).date():
        return False
    if abs((first_start - second_start).total_seconds()) > 10 * 60:
        return False

    first_durations = _durations(first)
    second_durations = _durations(second)
    if not first_durations or not second_durations:
        return False
    duration_difference = min(
        abs(first_duration - second_duration)
        for first_duration in first_durations
        for second_duration in second_durations
    )
    longest_duration = max(first_durations + second_durations)
    if duration_difference > max(180, longest_duration * .12):
        return False

    first_distance = float(first.get("distance_m") or 0)
    second_distance = float(second.get("distance_m") or 0)
    if not first_distance or not second_distance:
        return True
    return abs(first_distance - second_distance) <= max(
        800, max(first_distance, second_distance) * .06
    )
