"""CLI for the drive_lib library.

The library lives inside the Home Assistant integration (custom_components/garage_door_ble/drive_lib).
Importing it through the `custom_components.garage_door_ble` package would pull in Home Assistant, so only the
library package itself is loaded from its file and registered as the top-level `drive_lib`.
"""

import importlib.util
import sys
from pathlib import Path

_LIB_DIR = Path(__file__).resolve().parents[2] / "custom_components" / "garage_door_ble" / "drive_lib"

if "drive_lib" not in sys.modules:
    _spec = importlib.util.spec_from_file_location(
        "drive_lib", _LIB_DIR / "__init__.py", submodule_search_locations=[str(_LIB_DIR)]
    )
    assert _spec is not None and _spec.loader is not None, _LIB_DIR
    _module = importlib.util.module_from_spec(_spec)
    sys.modules["drive_lib"] = _module
    _spec.loader.exec_module(_module)
