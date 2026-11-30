"""Header-only filing for large, clearly promotional bulk mail."""

import re
from email import policy
from email.errors import MessageError
from email.parser import BytesHeaderParser
from email.utils import parseaddr
from pathlib import Path

from src.email_safety import INSPECTION_INPUT_LIMIT

PROMOTION = re.compile(r"\b(?:sale|discount|promo(?:tion)?|coupon|clearance|special offer|exclusive deal)\b|\bsave \d+%", re.I)
PERSONAL = re.compile(r"^\s*(?:re|fw|fwd)\s*:|\b(?:meeting|invite|appointment|invoice|receipt|payment|order|security|password)\b", re.I)


def large_promotion(path: Path) -> dict | None:
    """Return filing evidence only when size, list headers, and subject agree."""
    try:
        size = path.stat().st_size
        if size <= INSPECTION_INPUT_LIMIT:
            return None
        with path.open("rb") as stream:
            prefix = stream.read(32_768)
    except OSError:
        return None
    separator = re.search(rb"\r?\n\r?\n", prefix)
    if not separator:
        return None
    try:
        headers = BytesHeaderParser(policy=policy.default).parsebytes(prefix[:separator.end()])
        subject = str(headers.get("Subject", ""))
        unsubscribe = bool(headers.get("List-Unsubscribe"))
        bulk = bool(headers.get("List-Id")) or str(headers.get("Precedence", "")).strip().lower() in {"bulk", "list"}
        sender = parseaddr(str(headers.get("From", "")))[1].casefold()
        if (unsubscribe and bulk and sender and PROMOTION.search(subject) and not PERSONAL.search(subject)
                and not (headers.get("In-Reply-To") or headers.get("References"))):
            return {"size_bytes": size, "sender": sender, "reason": "Bulk list headers and promotional subject"}
    except (MessageError, ValueError):
        return None
    return None
