"""Deterministic scheduling clock and its read-only MCP interface."""

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

FIXED_TODAY = date(2026, 11, 20)


def reference_time(timezone: str = "Asia/Kolkata") -> str:
    """Return noon on November 20, 2026 in the requested IANA timezone."""
    return datetime.combine(FIXED_TODAY, time(12), ZoneInfo(timezone)).isoformat()


def get_today(timezone: str = "Asia/Kolkata") -> dict[str, str]:
    """Return Postbox's fixed scheduling date and offset-aware reference time."""
    return {"date": FIXED_TODAY.isoformat(), "timezone": timezone,
            "reference_time": reference_time(timezone)}


def main():
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("Postbox Clock")

    server.tool()(get_today)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
