"""Adaptive polling: only check the mySuperior portal when a new reading is expected.

SMART tanks report about once a day, and the portal publishes each reading some
hours after it is taken. Polling every couple of hours all day long therefore
mostly fetches unchanged data. Instead, we remember *when* each new reading first
appeared (the detection time), estimate the usual interval between detections,
sleep until shortly before the next one is due, then poll at the configured
interval until it shows up.

This module has no Home Assistant dependency so it can be tested on its own.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from statistics import median

# Number of past detections kept per tank
MAX_DETECTIONS = 10
# Intervals shorter than this are treated as noise (duplicate/corrected readings)
MIN_INTERVAL = timedelta(hours=1)
# Bounds of the estimated interval between readings
MIN_EXPECTED_INTERVAL = timedelta(hours=2)
MAX_EXPECTED_INTERVAL = timedelta(days=7)
# Start polling this fraction of the interval before the next reading is due
WINDOW_FRACTION = 0.25
# Detections needed before the schedule is trusted (gives 2 intervals)
MIN_DETECTIONS = 3


def expected_interval(detections: list[datetime]) -> timedelta | None:
    """Return the median interval between recent detections, or None if unknown."""
    recent = sorted(detections)[-MAX_DETECTIONS:]
    if len(recent) < MIN_DETECTIONS:
        return None
    intervals = [b - a for a, b in zip(recent, recent[1:]) if b - a >= MIN_INTERVAL]
    if len(intervals) < MIN_DETECTIONS - 1:
        return None
    interval = median(intervals)
    return max(MIN_EXPECTED_INTERVAL, min(MAX_EXPECTED_INTERVAL, interval))


def next_poll_delay(now: datetime, detections: list[datetime], base: timedelta) -> timedelta:
    """Return how long to wait before the next poll for one tank.

    `base` is the configured update interval: it is used while a reading is
    expected (or overdue), and whenever there is not enough history yet.
    """
    interval = expected_interval(detections)
    if interval is None:
        return base

    last = max(detections)
    margin = max(base, interval * WINDOW_FRACTION)
    window_start = last + interval - margin
    delay = window_start - now
    if delay <= base:
        return base  # inside (or past) the expected window: poll normally
    return min(delay, interval)
