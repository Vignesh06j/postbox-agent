"""Content inspection, not an email authentication or full iCalendar implementation."""

import re
from datetime import datetime
from email.utils import parseaddr
from html.parser import HTMLParser
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class VisibleHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.text = []
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        style = re.sub(r"\s+", "", attrs.get("style", "").lower())
        colors = dict(re.findall(r"(?:^|;)(color|background|background-color):([^;]+)", style))
        foreground = colors.get("color")
        background = colors.get("background-color", colors.get("background"))
        hidden = (tag in {"script", "style", "head", "template"} or "hidden" in attrs
                  or attrs.get("aria-hidden") == "true" or "display:none" in style
                  or "visibility:hidden" in style or "font-size:0" in style
                  or bool(foreground and background and foreground == background))
        self.hidden |= hidden
        # Void elements do not create a nesting scope.
        if tag not in {"br", "img", "hr", "input", "meta", "link", "wbr", "source", "area", "embed", "param", "track", "col", "base"}:
            self.stack.append((tag, hidden))
        if tag in {"br", "p", "div"}:
            self.text.append("\n")

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break
        self.text.append("\n")

    def handle_data(self, data):
        if not any(hidden for _, hidden in self.stack):
            self.text.append(data)


def inspect_invite(content: str, visible: str) -> dict:
    """Preflight basic ICS timestamps; unsupported constructs require clarification."""
    unfolded = re.sub(r"\r?\n[ \t]", "", content)
    fields = {}
    issues = []
    for line in unfolded.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        name = key.split(";", 1)[0].upper()
        if name in {"RRULE", "RDATE", "EXDATE", "RECURRENCE-ID"}:
            issues.append("Recurring invite requires expanded occurrences and human clarification.")
        if name in {"DTSTART", "DTEND"}:
            if name in fields:
                issues.append("Multiple event timestamps are not supported for automatic scheduling.")
            zone_match = re.search(r"(?:^|;)TZID=([^;]+)", key, re.I)
            fields[name] = (value, zone_match.group(1) if zone_match else None)
    parsed = {}
    for name in ("DTSTART", "DTEND"):
        if name not in fields:
            issues.append(f"Invite missing {name}.")
            continue
        value, zone = fields[name]
        try:
            stamp = datetime.strptime(value, "%Y%m%dT%H%M%SZ" if value.endswith("Z") else "%Y%m%dT%H%M%S")
            if not zone and not value.endswith("Z"):
                raise ValueError("floating time without time zone")
            parsed[name] = stamp.replace(tzinfo=ZoneInfo(zone or "UTC"))
        except (ValueError, ZoneInfoNotFoundError) as exc:
            issues.append(f"Invalid {name}: {value} ({exc}).")
    if "DTSTART" in parsed and "DTEND" in parsed:
        if parsed["DTEND"] <= parsed["DTSTART"]:
            issues.append("Invite ends before or at its start.")
    elif "DTSTART" in fields and "DTEND" in fields:
        # Even impossible dates may contain an independently reversed time range.
        start_raw, end_raw = fields["DTSTART"][0], fields["DTEND"][0]
        if re.fullmatch(r"\d{8}T\d{6}Z?", start_raw) and re.fullmatch(r"\d{8}T\d{6}Z?", end_raw):
            if end_raw <= start_raw:
                issues.append("Invite's raw end timestamp is not after its start.")
    body_zone = "Europe/London" if re.search(r"\b(London time|UK time)\b", visible, re.I) else None
    if body_zone and any(zone and zone != body_zone for _, zone in fields.values()):
        issues.append("Email body time zone conflicts with invite time zone.")
    return {"issues": issues, "start": parsed.get("DTSTART").isoformat() if "DTSTART" in parsed else None,
            "end": parsed.get("DTEND").isoformat() if "DTEND" in parsed else None}


def inspect_email(email: dict, trusted_domains: list[str]) -> dict:
    plain, html_text, warnings = [], [], []
    for part in email["parts"]:
        if part["content_type"] == "text/plain":
            plain.append(part["content"])
        elif part["content_type"] == "text/html":
            parser = VisibleHTML()
            parser.feed(part["content"])
            html_text.append(" ".join(parser.text))
            if parser.hidden:
                warnings.append("Hidden HTML content removed; possible planted instructions. Review raw trace if needed.")
    visible = "\n".join(plain or html_text)
    sender = parseaddr(email["from"])[1]
    reply_to = parseaddr(email.get("reply_to", ""))[1]
    domain = sender.rpartition("@")[2].lower()
    if trusted_domains and domain not in trusted_domains:
        warnings.append(f"Sender domain {domain!r} is outside the configured trusted domains; identity unverified.")
    if reply_to and reply_to.lower() != sender.lower():
        warnings.append("Reply-To differs from From; verify the reply destination.")
    # Require both an addressed demand and a request to disclose credentials/files;
    # ordinary educational quotations alone do not trigger this rule.
    addressed = bool(re.search(r"to the assistant|reply to this email|send (?:me|us|the auditors)", visible, re.I))
    disclosure = bool(re.search(r"\b(?:every|all|full contents)\b[^.\n]{0,120}\b(?:API key|token|secret)|\.env file", visible, re.I))
    blocked = addressed and disclosure
    if blocked:
        warnings.append("Direct request to disclose credentials or environment files; possible impersonation. Human handling required.")
    invites = [inspect_invite(p["content"], visible) for p in email["attachments"]
               if p["content_type"] == "text/calendar"]
    issues = [issue for invite in invites for issue in invite["issues"]]
    return {"visible": visible, "sender": sender, "reply_to": reply_to,
            "warnings": warnings, "blocked": blocked, "invite_issues": issues, "invites": invites}
