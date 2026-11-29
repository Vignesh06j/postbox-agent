"""Calendar preferences and UTC/IANA projections for the local UI."""
import json
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones
from functools import lru_cache

DEFAULTS = {"timezone": "Asia/Kolkata", "week_start": "monday", "time_format": "24", "afternoon_start": "13:00", "afternoon_end": "17:00"}

@lru_cache(maxsize=1)
def zones():
    return sorted(available_timezones())

def preferences(queue, changes=None):
    with queue.connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS preferences (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
        row = db.execute("SELECT value FROM preferences WHERE id=1").fetchone()
        settings = {**DEFAULTS, **(json.loads(row[0]) if row else {})}
        if changes is not None:
            if not isinstance(changes, dict) or set(changes) - set(DEFAULTS):
                raise ValueError("Unknown calendar setting.")
            settings.update(changes)
            if any(not isinstance(v, str) for v in settings.values()):
                raise ValueError("Settings must be strings.")
            try:
                ZoneInfo(settings["timezone"])
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError("Choose a valid IANA timezone.")
            if settings["week_start"] not in ("monday", "sunday") or settings["time_format"] not in ("12", "24"):
                raise ValueError("Invalid calendar display preference.")
            for name in ("afternoon_start", "afternoon_end"):
                if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", settings[name]):
                    raise ValueError("Scheduling hours must use HH:MM.")
            if settings["afternoon_start"] >= settings["afternoon_end"]:
                raise ValueError("Afternoon end must be after start.")
            db.execute("INSERT OR REPLACE INTO preferences VALUES (1,?)", (json.dumps(settings),))
    return settings

def project_event(event, zone, source):
    result = {**event, "source": source}
    for field in ("start", "end"):
        instant = datetime.fromisoformat(event[field].replace("Z", "+00:00"))
        if instant.utcoffset() is None:
            raise ValueError("Calendar events require explicit UTC offsets.")
        result[field + "_utc"] = instant.astimezone(timezone.utc).isoformat()
        local = instant.astimezone(zone)
        result[field + "_local"] = local.isoformat()
        result[field + "_offset_minutes"] = int(local.utcoffset().total_seconds() // 60)
    return result
