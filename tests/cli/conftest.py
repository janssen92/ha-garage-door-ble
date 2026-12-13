"""Registers drive_lib as a top-level package before the CLI tests import it."""

import importlib

importlib.import_module("garage_door_ble_cli")
