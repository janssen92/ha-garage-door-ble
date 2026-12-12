"""
Storage for known QR code contents: as long as a proper app doesn't yet offer
a camera scan, QR code text (e.g. photographed and typed off, or read with a
separate scanner app) can be collected here. `register()` can then
automatically look up the matching QR code by BLE address (see
discovery.find_qr_for_address), instead of passing --qr-file every time.

Format: qr_codes.txt, one QR code content per line. When saving, entries are
deduplicated by the embedded serial number (protocol.QrText) - saving the same
device again replaces the existing line instead of duplicating it.
"""

from __future__ import annotations

from pathlib import Path

from .config import resolve_config_dir
from .protocol import QrFormatError, QrText


def default_qr_store_path(config_dir: str | Path | None = None) -> Path:
    return resolve_config_dir(config_dir) / "qr_codes.txt"


def load_known_qrs(config_dir: str | Path | None = None) -> list[str]:
    """All saved QR code contents, one line per entry. Empty list if nothing
    has been saved yet."""
    target = default_qr_store_path(config_dir)
    if not target.exists():
        return []
    return [line.strip() for line in target.read_text().splitlines() if line.strip()]


def known_qr_serial_map(config_dir: str | Path | None = None) -> dict[int, str]:
    """Serial number -> QR code content. Lines that aren't valid QR texts are skipped."""
    result: dict[int, str] = {}
    for content in load_known_qrs(config_dir):
        try:
            result[QrText.parse(content).serial_no] = content
        except QrFormatError:
            continue
    return result


def save_qr(content: str, config_dir: str | Path | None = None) -> Path:
    """Validates the QR code content (raises QrFormatError) and adds it to the
    known QR codes, replacing an entry for the same serial number. Returns the
    path used."""
    content = content.strip()
    entries = known_qr_serial_map(config_dir)
    entries[QrText.parse(content).serial_no] = content

    target = default_qr_store_path(config_dir)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    target.touch(mode=0o600)
    target.chmod(0o600)
    target.write_text("\n".join(entries.values()) + "\n")
    return target
