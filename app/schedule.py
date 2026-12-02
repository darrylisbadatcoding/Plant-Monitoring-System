"""When to capture and when to run the weekly disease check. Pure functions of the clock."""
import re
from datetime import datetime, time, timedelta


def parse_times(text):
    """'08:00, 17:00' -> [time(8, 0), time(17, 0)]. 1 to 4 distinct HH:MM times."""
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if not 1 <= len(parts) <= 4:
        raise ValueError("Give 1 to 4 capture times, for example 08:00,17:00.")
    times = []
    for part in parts:
        if not re.fullmatch(r"\d{1,2}:\d{2}", part):
            raise ValueError(f"'{part}' is not a time like 08:00.")
        hour, minute = map(int, part.split(":"))
        times.append(time(hour, minute))   # ValueError for 25:00
    if len(set(times)) != len(times):
        raise ValueError("Capture times must be different.")
    return sorted(times)


def due_capture(now, times, last_capture_at, grace_min=120):
    """The scheduled time to capture for now, or None.

    A time is due from its moment until grace_min later, unless a capture was
    already taken at or after it. Yesterday's times count so a late-evening
    slot can be caught up after midnight.
    """
    due = None
    for day in (now.date() - timedelta(days=1), now.date()):
        for t in times:
            scheduled = datetime.combine(day, t)
            if (scheduled <= now <= scheduled + timedelta(minutes=grace_min)
                    and (last_capture_at is None or last_capture_at < scheduled)):
                due = scheduled   # chronological order, so the latest due time wins
    return due


def weekly_due(now, last_weekly_at, every_days=7):
    return last_weekly_at is None or now - last_weekly_at >= timedelta(days=every_days)
