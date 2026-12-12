from pathlib import Path
from typing import Any

import pytest

from custom_components.garage_door_ble.drive_lib.protocol import QrFormatError
from custom_components.garage_door_ble.drive_lib.qr_store import (
    default_qr_store_path,
    known_qr_serial_map,
    load_known_qrs,
    save_qr,
)

from .qr_texts import PREFIX_V2, PREFIX_V3, SERIAL_V2, SERIAL_V3, fake_der, qr_text


def test_default_qr_store_path(tmp_path: Path) -> None:
    assert default_qr_store_path(config_dir=tmp_path) == tmp_path / "qr_codes.txt"


def test_load_known_qrs_empty_when_missing(tmp_path: Path) -> None:
    assert load_known_qrs(config_dir=tmp_path) == []


def test_save_qr_rejects_malformed_content(tmp_path: Path) -> None:
    with pytest.raises(QrFormatError):
        save_qr("not valid base64 or digits!!!", config_dir=tmp_path)


def test_save_and_load_qr_roundtrip(tmp_path: Path) -> None:
    content = qr_text(PREFIX_V2)
    path = save_qr(content, config_dir=tmp_path)

    assert path.exists()
    assert (path.stat().st_mode & 0o777) == 0o600
    assert load_known_qrs(config_dir=tmp_path) == [content]


def test_save_qr_appends_distinct_serials(tmp_path: Path) -> None:
    save_qr(qr_text(PREFIX_V2), config_dir=tmp_path)
    save_qr(qr_text(PREFIX_V3), config_dir=tmp_path)
    assert len(load_known_qrs(config_dir=tmp_path)) == 2


def test_save_qr_replaces_same_serial(tmp_path: Path) -> None:
    save_qr(qr_text(PREFIX_V2, fake_der(b"old")), config_dir=tmp_path)
    new_content = qr_text(PREFIX_V2, fake_der(b"new"))
    save_qr(new_content, config_dir=tmp_path)

    entries = load_known_qrs(config_dir=tmp_path)
    assert entries == [new_content]


def test_known_qr_serial_map(tmp_path: Path) -> None:
    save_qr(qr_text(PREFIX_V2), config_dir=tmp_path)
    save_qr(qr_text(PREFIX_V3), config_dir=tmp_path)

    serial_map = known_qr_serial_map(config_dir=tmp_path)
    assert set(serial_map) == {SERIAL_V2, SERIAL_V3}
    assert serial_map[SERIAL_V2] == qr_text(PREFIX_V2)


def test_known_qr_serial_map_skips_unparseable_lines(tmp_path: Path) -> None:
    store_path = default_qr_store_path(config_dir=tmp_path)
    store_path.parent.mkdir(parents=True, exist_ok=True)
    store_path.write_text("not-a-valid-qr-line\n" + qr_text(PREFIX_V2) + "\n")

    serial_map = known_qr_serial_map(config_dir=tmp_path)
    assert serial_map == {SERIAL_V2: qr_text(PREFIX_V2)}


def test_save_qr_creates_the_file_readable_only_by_the_owner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    modes = []
    write_text = Path.write_text

    def _spy(self: Path, *args: Any, **kwargs: Any) -> int:
        modes.append(self.stat().st_mode & 0o777)
        return write_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", _spy)
    save_qr(qr_text(PREFIX_V2), config_dir=tmp_path)
    assert modes == [0o600]
