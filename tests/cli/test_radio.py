"""Choice of the radio. The BT proxy itself is only tested live (needs the ESP32)."""

import pytest

import garage_door_ble_cli  # noqa: F401  (puts the library on sys.path)
from garage_door_ble_cli.radio import ENV_VAR_PROXY_HOST, ENV_VAR_PROXY_KEY, LocalRadio, ProxyError, open_radio


@pytest.fixture(autouse=True)
def no_proxy_env(monkeypatch):
    monkeypatch.delenv(ENV_VAR_PROXY_HOST, raising=False)
    monkeypatch.delenv(ENV_VAR_PROXY_KEY, raising=False)


async def test_local_adapter_by_default():
    async with open_radio(None, None, print) as radio:
        assert isinstance(radio, LocalRadio)


async def test_adapter_argument_wins_over_proxy_environment(monkeypatch):
    monkeypatch.setenv(ENV_VAR_PROXY_HOST, "192.0.2.1")
    async with open_radio(None, "hci1", print) as radio:
        assert isinstance(radio, LocalRadio)


async def test_proxy_needs_a_key():
    with pytest.raises(ProxyError, match=ENV_VAR_PROXY_KEY):
        async with open_radio("192.0.2.1", None, print):
            pass
