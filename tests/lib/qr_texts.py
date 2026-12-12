"""Artificial QR texts in the layout of real ones (no real serial numbers or keys)."""

import base64

SERIAL_V2 = 300000000000000017
SERIAL_V3 = 300000000000000042
PREFIX_V2 = f"020201000{SERIAL_V2:020d}"
PREFIX_V3 = f"030202000{SERIAL_V3:020d}00"


def fake_der(body: bytes = b"not a real key") -> bytes:
    """Just enough DER for the QR parser: SEQUENCE header with a 2-byte length."""
    return b"\x30\x82" + len(body).to_bytes(2) + body


def qr_text(prefix: str, der: bytes | None = None) -> str:
    return prefix + base64.b64encode(fake_der() if der is None else der).decode()
