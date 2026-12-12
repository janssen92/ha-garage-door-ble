#!/bin/sh
# mypy --strict over everything, in two runs (see [tool.mypy] in pyproject.toml).
set -e
mypy "$@"
MYPYPATH=custom_components/garage_door_ble:cli mypy --config-file "" --strict "$@" cli/garage_door_ble_cli tests/cli
