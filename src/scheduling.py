"""Normalize a bounded set of relative-date phrases using explicit owner policy."""

import re
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


DEFAULT_POLICY = {"afternoon_start": "13:00", "afternoon_end": "17:00"}
WORKDAY_START = time(9)
WORKDAY_END = time(17)


def workday_windows(begin, finish, zone):
    """Intersect an offset-aware request with the owner's local working days."""
    day = begin.astimezone(zone).date()
    last_day = finish.astimezone(zone).date()
    while day <= last_day:
        start = max(begin, datetime.combine(day, WORKDAY_START, zone).astimezone(timezone.utc))
        end = min(finish, datetime.combine(day, WORKDAY_END, zone).astimezone(timezone.utc))
        if start < end:
            yield start, end
        day += timedelta(days=1)


def resolve_requested_windows(body: str, reference_time: str, policy: dict) -> dict:
    """Only resolve 'next week', named weekdays, afternoon, and an explicit zone."""
    for key in DEFAULT_POLICY:
        time.fromisoformat(policy[key])
    if time.fromisoformat(policy["afternoon_end"]) <= time.fromisoformat(policy["afternoon_start"]):
        raise ValueError("Afternoon policy end must be after its start.")
    zones = {"uk time": "Europe/London", "london time": "Europe/London",
             "india time": "Asia/Kolkata", "utc": "UTC"}
    zone_names = {zone for phrase, zone in zones.items() if re.search(r"\b" + phrase + r"\b", body, re.I)}
    if len(zone_names) != 1 or not re.search(r"\bnext week\b", body, re.I) or not re.search(r"\bafternoon\b", body, re.I):
        return {}
    zone = ZoneInfo(zone_names.pop())
    reference = datetime.fromisoformat(reference_time).astimezone(zone)
    monday = reference.date() + timedelta(days=7 - reference.weekday())
    names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    days = [i for i, name in enumerate(names) if re.search(r"\b" + name + r"\b", body, re.I)]
    durations = set(int(n) for n in re.findall(r"\b(\d{1,4})\s*(?:minutes?|mins?)\b", body, re.I))
    if not days or len(durations) != 1:
        return {}
    duration = durations.pop()
    if not 1 <= duration <= 1440:
        return {}
    windows = []
    for index in days:
        day = monday + timedelta(days=index)
        start = datetime.combine(day, time.fromisoformat(policy["afternoon_start"]), zone)
        end = datetime.combine(day, time.fromisoformat(policy["afternoon_end"]), zone)
        windows.append({"start": start.isoformat(), "end": end.isoformat()})
    return {"duration_minutes": duration, "windows": windows[:4],
            "basis": "Explicit next-week weekdays and sender zone; afternoon range from owner policy."}
