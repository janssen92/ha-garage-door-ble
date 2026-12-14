#!/usr/bin/env python3
"""
Thin CLI wrapper around the drive library (package drive_lib).
All protocol/crypto logic lives entirely in the library - this script only
handles argument parsing and I/O.

Without --key-file, credentials are stored under <config-dir>/credentials/<address>.json
and loaded from there. config-dir is resolved in this order:
1. --config-dir  2. environment variable HOERMOLES_CONF_DIR  3. default ~/.hoermoles (see drive_lib/config.py).

Until there is an app with camera QR scanning, QR code contents can be
collected manually (e.g. photographed/typed off, one QR code per save-qr call).
'register' and 'scan' match them to the right device automatically via the
serial number shared between the QR code and the BLE advertisement:
  uv run python -m garage_door_ble_cli save-qr "<QR code content>"

Examples (Repo-Wurzel, nach `uv sync`; `uv run python -m garage_door_ble_cli`):
  uv run python -m garage_door_ble_cli scan
  GARAGE_PROXY_KEY=... uv run python -m garage_door_ble_cli --proxy <HOST> scan

  uv run python -m garage_door_ble_cli register --address AA:BB:CC:DD:EE:01

  uv run python -m garage_door_ble_cli exec --address AA:BB:CC:DD:EE:01 open

  uv run python -m garage_door_ble_cli menu-get --address AA:BB:CC:DD:EE:01 52
  uv run python -m garage_door_ble_cli menu-set --address AA:BB:CC:DD:EE:01 52=1

  uv run python -m garage_door_ble_cli view-log --address AA:BB:CC:DD:EE:01
"""

import argparse
import asyncio
import sys
import time
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

from bleak.exc import BleakError

from drive_lib import (
    GATE_ACTIONS,
    LOG_TAG_NAMES,
    SERVICE_TYPE_IS_TIMESTAMP,
    SERVICE_TYPE_NAMES,
    AdvertisementInfo,
    Credentials,
    DeviceInfo,
    DriveClient,
    DriveDisconnected,
    DriveError,
    DriveMenuTable,
    DriveUnreachable,
    NoAcknowledgement,
    QrFormatError,
    QrSerialMismatch,
    QrText,
    default_credentials_path,
    get_device_info,
    known_qr_serial_map,
    list_device_infos,
    log_timestamp_to_datetime,
    menu_setting_for_wire_group,
    menu_table_for_product,
    parse_log_fields,
    save_device_info,
    save_qr,
    scan_devices,
    wire_group_for_menu_number,
)
from drive_lib.advertisement import PRODUCT_TYPE_NAMES
from drive_lib.credentials import ensure_storable
from drive_lib.errors import HCI_CONNECTION_TIMEOUT

from .radio import ENV_VAR_PROXY_HOST, ENV_VAR_PROXY_KEY, ProxyError, Radio, open_radio


def log(msg: str) -> None:
    """Progress and diagnostics go to stderr, never stdout.

    Every command here keeps stdout for its actual result (scan findings, menu
    values, log entries), so it can be piped. Both streams still appear in a
    terminal.
    """
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr)


def _open_radio(args: argparse.Namespace) -> AbstractAsyncContextManager[Radio]:
    return open_radio(args.proxy, args.adapter, log)


@asynccontextmanager
async def _connected(radio: Radio, address: str) -> AsyncIterator[DriveClient]:
    """A connected client that already has the drive's challenge."""
    log(f"Connecting to {address}...")
    async with DriveClient(await radio.transport(address), on_log=log) as client:
        log("Connected, waiting for the initial notification (challenge)...")
        await client.wait_for_any_notification(timeout=10.0)
        yield client


async def cmd_scan(args: argparse.Namespace) -> None:
    known = known_qr_serial_map(config_dir=args.config_dir)

    log(f"Scanning for {args.timeout:.0f}s for BlueSecur drives...")
    async with _open_radio(args) as radio:
        devices = await scan_devices(
            timeout=args.timeout,
            adapter=args.adapter,
            config_dir=args.config_dir,
            scanner_factory=radio.scanner_factory,
        )
    if not devices:
        print("No devices found.")
        return
    for info in devices:
        print(f"\n{info.address}  (RSSI {info.rssi} dBm)")
        if info.product_class is not None and info.product_id is not None:
            device_info = DeviceInfo(
                info.address, info.product_class, info.product_id, info.product_name, info.serial_no
            )
            save_device_info(device_info, config_dir=args.config_dir)
        if info.product_name:
            print(f"  Product:                {info.product_name} (class={info.product_class}, id={info.product_id})")
        if info.serial_no is not None:
            qr_status = "yes" if info.serial_no in known else f"no (0 of {len(known)} known QR codes match)"
            print(f"  QR code known:          {qr_status}")
        if info.admin_teached is not None:
            print(f"  Admin taught:           {info.admin_teached}")
            print(f"  Status bit 6 (unclear): {info.status_bit6}")
            print(f"  Protection active:      {info.protection_active}")
            print(f"  Clock set:              {info.clock_time_set}")
            print(f"  In motion:              {info.in_action}")
            print(f"  Warning time running:   {info.warning_time}")
            print(f"  Emergency mode (batt.): {info.emergency_mode}")
            print(f"  Battery low:            {info.low_battery}")
            print(f"  Vacation mode:          {info.vacation_mode}")
            if info.relais1_open is not None:
                print(f"  Relay 1 open:           {info.relais1_open}")
                print(f"  Relay 2 open:           {info.relais2_open}")
        # Position/maintenance come from the long packet, independently of the
        # short packet's status flags - so print them even on a partial parse
        # (idle drive, long packet only; see AdvertisementInfo.from_scan).
        if info.opening_progress_percent is not None:
            print(f"  Opening progress:       {info.opening_progress_percent:.0f}%")
            print(f"  Maintenance due:        {info.maintenance_required}")
        if info.parse_error:
            print(f"  (incompletely parsed: {info.parse_error})")
        print(f"  Raw data (Manufacturer Data 1972): {info.raw_manufacturer_data}")


async def cmd_save_qr(args: argparse.Namespace) -> None:
    saved_path = save_qr(args.content, config_dir=args.config_dir)
    log(f"QR code saved to {saved_path}")


async def _find_drive(args: argparse.Namespace, radio: Radio) -> AdvertisementInfo:
    log(f"Looking for {args.address} (scanning for {args.timeout:.0f}s)...")
    devices = await scan_devices(
        timeout=args.timeout, adapter=args.adapter, config_dir=args.config_dir, scanner_factory=radio.scanner_factory
    )
    for info in devices:
        if info.address.upper() == args.address.upper():
            return info
    raise DriveUnreachable(f"{args.address} not found - out of range?")


def _qr_for_drive(args: argparse.Namespace, drive: AdvertisementInfo) -> str:
    """The QR text to register with, checked against the drive's serial number."""
    if args.qr_file:
        qr_text = Path(args.qr_file).read_text()
        qr = QrText.parse(qr_text)
        if drive.serial_no is None:
            log("WARNING: the drive's serial number wasn't seen, can't check whether the QR text belongs to it.")
        else:
            qr.ensure_matches(drive.serial_no)
        return qr_text
    known = known_qr_serial_map(config_dir=args.config_dir)
    saved = known.get(drive.serial_no) if drive.serial_no is not None else None
    if saved is None:
        raise SystemExit(f"No saved QR code matches {args.address} - run 'save-qr' first or pass --qr-file.")
    return saved


def _prepare_key_path(args: argparse.Namespace) -> Path:
    """Everything that could keep us from storing the key must fail before the
    registration: the drive hands the key out only once."""
    path = Path(args.key_file) if args.key_file else default_credentials_path(args.address, args.config_dir)
    if path.exists() and not args.force:
        raise SystemExit(f"There already is a key for this drive: {path} (--force replaces it).")
    try:
        ensure_storable(path)
    except OSError as exc:
        raise SystemExit(f"Can't store a key at {path}: {exc}") from exc
    return path


async def cmd_register(args: argparse.Namespace) -> None:
    key_path = _prepare_key_path(args)

    async with _open_radio(args) as radio:
        drive = await _find_drive(args, radio)
        qr_text = _qr_for_drive(args, drive)

        async with _connected(radio, args.address) as client:
            log("Sending registration...")
            try:
                credentials = await client.register(qr_text, args.address)
            except (DriveDisconnected, NoAcknowledgement) as exc:
                if exc.outcome_unknown:
                    log("The drive may be registered without us having its key. Check 'scan' before trying again.")
                elif drive.admin_teached:
                    log(
                        "The drive already has an admin. It probably takes a new registration only after a "
                        "Bluetooth reset (menu 19, parameter 02), even though it advertises otherwise."
                    )
                raise
            # Before disconnecting - whatever happens there, the key is safe.
            saved_path = credentials.save(key_path)
            log(f"Registered, key saved to {saved_path}")

    qr = QrText.parse(qr_text)
    product_name = PRODUCT_TYPE_NAMES.get((qr.product_class, qr.product_id)) or PRODUCT_TYPE_NAMES.get(
        (qr.product_class, None)
    )
    devices_path = save_device_info(
        DeviceInfo(args.address, qr.product_class, qr.product_id, product_name, qr.serial_no),
        config_dir=args.config_dir,
    )
    log(
        f"Product type: {product_name or 'unknown'} (class={qr.product_class}, id={qr.product_id}), "
        f"saved to {devices_path}"
    )


def _load_credentials(args: argparse.Namespace) -> Credentials:
    if args.key_file:
        return Credentials.load(args.key_file)
    if args.address:
        return Credentials.load_for_device(args.address, config_dir=args.config_dir)
    try:
        credentials = Credentials.load_first(config_dir=args.config_dir)
    except FileNotFoundError as exc:
        raise SystemExit(str(exc)) from exc
    log(f"No --address given, using the only/first saved credentials: {credentials.device_address}")
    return credentials


async def cmd_exec(args: argparse.Namespace) -> None:
    credentials = _load_credentials(args)
    address = args.address or credentials.device_address
    channel = GATE_ACTIONS[args.action]

    async with _open_radio(args) as radio, _connected(radio, address) as client:
        log(f"Sending '{args.action}' (channel {channel})...")
        if not await client.open_channel(credentials, channel=channel):
            # Live: the drive then most likely did not take the command (the door stood).
            raise SystemExit("The drive did not acknowledge the command - most likely not carried out, try again.")
        # It answers with its gate state and closes the link itself.
        by_drive = await client.wait_for_disconnect(timeout=2.0)
        if client.disconnect_reason == HCI_CONNECTION_TIMEOUT:
            raise DriveDisconnected("receiving the command", HCI_CONNECTION_TIMEOUT, outcome_unknown=True)
        log("Acknowledged, the drive closed the connection." if by_drive else "Acknowledged.")

    log("Done.")


def _menu_group_or_exit(table: DriveMenuTable, menu_number: int) -> int:
    group = wire_group_for_menu_number(table.settings, menu_number)
    if group is None:
        raise SystemExit(f"Menu {menu_number} isn't in the {table.product_name} menu table (drive_lib.menu_settings).")
    return group


def _resolve_menu_table(args: argparse.Namespace, credentials: Credentials) -> DriveMenuTable:
    """Figures out which drive_lib.menu_settings.DriveMenuTable applies to this drive
    from the device registry (see 'scan'/'register'/list-devices - a plain 'scan' near the
    drive is enough, no credentials/pairing needed for that part)."""
    device_info = get_device_info(credentials.device_address, config_dir=args.config_dir)
    if device_info is None:
        raise SystemExit(
            f"No stored product type for {credentials.device_address} - run 'scan' near the "
            "drive first (that's all it takes, no re-registration needed), then retry."
        )
    table = menu_table_for_product(device_info.product_class, device_info.product_id)
    if table is None:
        raise SystemExit(
            f"No menu table known for {device_info.product_name or 'this product'} "
            f"(class={device_info.product_class}, id={device_info.product_id})."
        )
    return table


async def cmd_menu_get(args: argparse.Namespace) -> None:
    credentials = _load_credentials(args)
    address = args.address or credentials.device_address
    table = _resolve_menu_table(args, credentials)
    menu_numbers = [int(n) for n in args.menu_numbers] or None
    menu_groups = [_menu_group_or_exit(table, n) for n in menu_numbers] if menu_numbers else None

    async with _open_radio(args) as radio, _connected(radio, address) as client:
        log(f"Reading properties from {table.product_name} (this can take a while for the full table)...")
        values = await client.read_properties(credentials, menu_groups=menu_groups, timeout=20.0)

    for menu_group, value in sorted(values.items()):
        setting = menu_setting_for_wire_group(table.settings, menu_group)
        if setting is None:
            print(f"[wire group {menu_group}, not in the {table.product_name} table] = {value}")
            continue
        parameter = next((p for p in setting.parameters if p.value == value), None)
        text = f" ({parameter.text})" if parameter else ""
        label = setting.label_en or setting.label
        print(f"menu {setting.menu_number:>3} {label}: {value}{text}")


async def cmd_menu_set(args: argparse.Namespace) -> None:
    credentials = _load_credentials(args)
    address = args.address or credentials.device_address
    table = _resolve_menu_table(args, credentials)

    settings = {}
    for item in args.settings:
        menu_str, sep, value_str = item.partition("=")
        if not sep:
            raise SystemExit(f"Expected <menu_number>=<value>, got '{item}'")
        settings[_menu_group_or_exit(table, int(menu_str))] = int(value_str)

    async with _open_radio(args) as radio, _connected(radio, address) as client:
        log(f"Writing {len(settings)} setting(s) to {table.product_name}...")
        await client.write_properties(credentials, settings, timeout=20.0)

    log("Done.")


async def cmd_list_devices(args: argparse.Namespace) -> None:
    """Lists every drive we know the product type of (from 'scan' and/or 'register') -
    'registered' below means we also hold credentials for it (see 'register'), not just
    that we've seen its advertisement."""
    infos = list_device_infos(config_dir=args.config_dir)
    if not infos:
        print("No known drives yet - run 'scan' near a drive first.")
        return
    for info in infos:
        serial = f"  serial={info.serial_no}" if info.serial_no is not None else ""
        registered = (
            "registered"
            if default_credentials_path(info.device_address, args.config_dir).exists()
            else "not registered (no credentials)"
        )
        print(
            f"{info.device_address}  {info.product_name or '?'} "
            f"(class={info.product_class}, id={info.product_id}){serial}  [{registered}]"
        )


async def cmd_view_log(args: argparse.Namespace) -> None:
    credentials = _load_credentials(args)
    address = args.address or credentials.device_address

    async with _open_radio(args) as radio, _connected(radio, address) as client:
        log("Reading service/diagnostics counters...")
        service_data = await client.read_service_data(credentials, timeout=20.0)

        log("Reading audit log...")
        log_entries = await client.read_log(credentials, timeout=20.0)

    print("\n=== Service/diagnostics counters ===")
    if not service_data:
        print("(none)")
    for service_type, value in sorted(service_data.items()):
        name = SERVICE_TYPE_NAMES.get(service_type, f"unknown service type {service_type}")
        if value == 0xFFFFFFFF:
            print(f"{name}: undefined")
        elif service_type in SERVICE_TYPE_IS_TIMESTAMP:
            print(f"{name}: raw={value} (proprietary drive timestamp encoding, not decoded)")
        else:
            print(f"{name}: {value}")

    print("\n=== Audit log ===")
    if not log_entries:
        print("(none)")
    for log_tag, timestamp_raw, data in log_entries:
        tag_name = LOG_TAG_NAMES.get(log_tag, f"unknown log tag {log_tag}")
        timestamp = log_timestamp_to_datetime(timestamp_raw)
        fields = parse_log_fields(log_tag, data)
        fields_str = ", ".join(f"{key}={value}" for key, value in fields.items())
        suffix = f"  ({fields_str})" if fields_str else ""
        print(f"{timestamp:%Y-%m-%d %H:%M:%S}  {tag_name}{suffix}")


class _HelpFormatter(argparse.RawDescriptionHelpFormatter):
    """Wider than argparse's default so the example invocations in the
    subcommand list (see `help=` below) don't get truncated."""

    def __init__(self, prog: str) -> None:
        super().__init__(prog, max_help_position=52, width=100)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=_HelpFormatter)
    ap.add_argument("--adapter", default=None, help="BlueZ adapter, e.g. hci1. Default: system default.")
    ap.add_argument(
        "--proxy",
        metavar="HOST",
        default=None,
        help=f"Use an ESPHome BT proxy instead of a local adapter. Default: ${ENV_VAR_PROXY_HOST}. "
        f"Its API key is only read from ${ENV_VAR_PROXY_KEY}",
    )
    ap.add_argument(
        "--config-dir",
        default=None,
        help="Base directory for credentials. Priority: --config-dir > $HOERMOLES_CONF_DIR > ~/.hoermoles",
    )
    sub = ap.add_subparsers(dest="command", required=True, metavar="command")

    p_scan = sub.add_parser(
        "scan",
        formatter_class=_HelpFormatter,
        help="uv run python -m garage_door_ble_cli scan",
        description="Scan for BlueSecur drives (no key needed).",
    )
    p_scan.add_argument("--timeout", type=float, default=8.0, help="Scan duration in seconds (default: 8)")
    p_scan.set_defaults(func=cmd_scan)

    p_qr = sub.add_parser(
        "save-qr",
        formatter_class=_HelpFormatter,
        help='uv run python -m garage_door_ble_cli save-qr "<QR code content>"',
        description="Remember a QR code's content (for 'register'/'scan' without --qr-file).",
    )
    p_qr.add_argument("content", help="Full QR code content as text")
    p_qr.set_defaults(func=cmd_save_qr)

    p_reg = sub.add_parser(
        "register",
        formatter_class=_HelpFormatter,
        help="uv run python -m garage_door_ble_cli register --address <MAC>",
        description="Perform the one-time QR code registration.",
    )
    p_reg.add_argument("--address", required=True, help="BLE MAC address of the drive")
    p_reg.add_argument(
        "--qr-file",
        default=None,
        help="Text file containing the QR code content. Default: the saved QR code "
        "matching the drive's serial number (see save-qr)",
    )
    p_reg.add_argument(
        "--timeout",
        type=float,
        default=8.0,
        help="Scan duration in seconds to find the drive and check it against the QR code (default: 8)",
    )
    p_reg.add_argument(
        "--key-file",
        default=None,
        help="Target file for the credentials (JSON). Default: ~/.hoermoles/credentials/<address>.json",
    )
    p_reg.add_argument("--force", action="store_true", help="Replace an already saved key for this drive")
    p_reg.set_defaults(func=cmd_register)

    p_exec = sub.add_parser(
        "exec",
        formatter_class=_HelpFormatter,
        help="uv run python -m garage_door_ble_cli exec --address <MAC> open|close|impulse|light|partial|ventilation",
        description="Trigger a named gate action (open, close, impulse, light, partial, ventilation).",
    )
    p_exec.add_argument(
        "--address",
        default=None,
        help="BLE MAC address (also used to find the credentials file). Default: the only/first saved credentials",
    )
    p_exec.add_argument(
        "--key-file",
        default=None,
        help="File with saved credentials (JSON). Default: ~/.hoermoles/credentials/<address>.json",
    )
    p_exec.add_argument(
        "action",
        choices=list(GATE_ACTIONS),
        metavar="action",
        help="One of: " + ", ".join(GATE_ACTIONS) + ". 'impulse' is the "
        "factory-default toggle (open/stop/close); 'open'/'close' are direct "
        "direction commands; 'light', 'partial' and 'ventilation' depend on "
        "the device's configuration.",
    )
    p_exec.set_defaults(func=cmd_exec)

    p_menu_get = sub.add_parser(
        "menu-get",
        formatter_class=_HelpFormatter,
        help="uv run python -m garage_door_ble_cli menu-get --address <MAC> [menu_number ...]",
        description="Read operator menu/parameter settings - see drive_lib.menu_settings for the "
        "known products (Supramatic E4 read-verified against real hardware; others are "
        "structurally derived, not yet verified). Without menu numbers, reads the entire "
        "table. Needs the product type in the device registry - run 'scan' near the drive "
        "first if 'list-devices' doesn't show it yet.",
    )
    p_menu_get.add_argument(
        "--address",
        default=None,
        help="BLE MAC address (also used to find the credentials file). Default: the only/first saved credentials",
    )
    p_menu_get.add_argument(
        "--key-file",
        default=None,
        help="File with saved credentials (JSON). Default: ~/.hoermoles/credentials/<address>.json",
    )
    p_menu_get.add_argument(
        "menu_numbers",
        nargs="*",
        metavar="menu_number",
        help="Menu number(s) to read (e.g. 25 52). Default: all known menus.",
    )
    p_menu_get.set_defaults(func=cmd_menu_get)

    p_menu_set = sub.add_parser(
        "menu-set",
        formatter_class=_HelpFormatter,
        help="uv run python -m garage_door_ble_cli menu-set --address <MAC> 25=1 52=0",
        description="Write operator menu/parameter settings - see drive_lib.menu_settings for the "
        "known products. Needs the product type in the device registry - run 'scan' near "
        "the drive first if 'list-devices' doesn't show it yet. NOT YET VERIFIED against "
        "real hardware for any product - read the current value first and double check "
        "against the printed manual.",
    )
    p_menu_set.add_argument(
        "--address",
        default=None,
        help="BLE MAC address (also used to find the credentials file). Default: the only/first saved credentials",
    )
    p_menu_set.add_argument(
        "--key-file",
        default=None,
        help="File with saved credentials (JSON). Default: ~/.hoermoles/credentials/<address>.json",
    )
    p_menu_set.add_argument(
        "settings",
        nargs="+",
        metavar="menu_number=value",
        help="One or more <menu_number>=<value> pairs, e.g. 25=1 52=0",
    )
    p_menu_set.set_defaults(func=cmd_menu_set)

    p_list_devices = sub.add_parser(
        "list-devices",
        formatter_class=_HelpFormatter,
        help="uv run python -m garage_door_ble_cli list-devices",
        description="List every drive whose product type we know (from 'scan' and/or 'register') "
        "and whether we also hold credentials for it ('registered').",
    )
    p_list_devices.set_defaults(func=cmd_list_devices)

    p_view_log = sub.add_parser(
        "view-log",
        formatter_class=_HelpFormatter,
        help="uv run python -m garage_door_ble_cli view-log --address <MAC>",
        description="Read the drive's security/access audit log (admin/user actions, "
        "blocked attempts, clock changes) and service/diagnostics counters "
        "(operating hours, door cycles, ...) - see drive_lib.device_log. "
        "Live-verified against a real Supramatic E4.",
    )
    p_view_log.add_argument(
        "--address",
        default=None,
        help="BLE MAC address (also used to find the credentials file). Default: the only/first saved credentials",
    )
    p_view_log.add_argument(
        "--key-file",
        default=None,
        help="File with saved credentials (JSON). Default: ~/.hoermoles/credentials/<address>.json",
    )
    p_view_log.set_defaults(func=cmd_view_log)

    args = ap.parse_args()
    try:
        asyncio.run(args.func(args))
    except (DriveError, QrFormatError, QrSerialMismatch, ProxyError, BleakError) as exc:
        log(f"ERROR: {exc}")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
