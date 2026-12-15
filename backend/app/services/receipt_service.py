"""Receipt codes and QR codes for verified delivery tracking (Feature 4, steps 1-3).

A receipt code is an opaque random token. It carries no personal data and cannot be guessed:
16 characters from a 32-character alphabet = 80 bits of randomness. The QR code contains only a
verification URL that holds this token.

Older receipt codes created by the database trigger ("RC-" + 8 hex characters) stay valid.
"""
from __future__ import annotations

import io
import re
import secrets

# No I, O, 0 or 1 so a code that is read aloud or typed by hand is not confused.
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
PREFIX = "RC-"
TOKEN_LENGTH = 16
_TOKEN_RE = re.compile(r"^[A-Z0-9]{8,16}$")  # 8 = legacy trigger codes, 16 = new codes


def generate_code() -> str:
    """A new unique receipt code such as RC-7KQ2M9XTAB4DWHNE (19 characters, fits VARCHAR(20))."""
    return PREFIX + "".join(secrets.choice(ALPHABET) for _ in range(TOKEN_LENGTH))


def normalize(raw: str | None) -> str | None:
    """Accept what a person types or a scanner returns and return the canonical code, or None.

    Handles lower case, spaces, grouping hyphens (RC-7KQ2-M9XT-AB4D-WHNE) and a full
    verification URL such as https://host/.../delivery-tracking.html?receipt=RC-7KQ2...
    """
    if not raw:
        return None
    text = str(raw).strip()
    match = re.search(r"[?&]receipt=([^&#\s]+)", text)
    if match:
        text = match.group(1)
    text = re.sub(r"[\s\-_]", "", text.upper())
    if not text.startswith("RC"):
        return None
    token = text[2:]
    if not _TOKEN_RE.match(token):
        return None
    return PREFIX + token


def display(code: str) -> str:
    """Group a code for reading aloud: RC-7KQ2-M9XT-AB4D-WHNE. Legacy 8-character codes stay as they are."""
    token = code[len(PREFIX):] if code.startswith(PREFIX) else code
    if len(token) == TOKEN_LENGTH:
        token = "-".join(token[i:i + 4] for i in range(0, TOKEN_LENGTH, 4))
    return PREFIX + token


def verification_url(code: str, base_url: str = "") -> str:
    """The URL stored in the QR code. It holds only the opaque token."""
    return f"{base_url.rstrip('/')}/frontend/pages/delivery-tracking.html?receipt={code}"


def qr_svg(code: str, base_url: str = "") -> bytes:
    """The QR code for a receipt as SVG bytes (no image library needed)."""
    import segno  # imported here so the rest of the module works without the package

    qr = segno.make(verification_url(code, base_url), error="m", micro=False)
    buffer = io.BytesIO()
    qr.save(buffer, kind="svg", scale=6, border=2, xmldecl=False, svgns=True, nl=False)
    return buffer.getvalue()
