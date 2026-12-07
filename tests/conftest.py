"""Fixtures communes. Identifiants FICTIFS uniquement (jamais les vrais)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from custom_components.mcz_maestro_gen1.const import CONF_MAC, CONF_SERIAL, DOMAIN
from custom_components.mcz_maestro_gen1.protocol import decode_info

FIXTURES = Path(__file__).parent / "fixtures"

FAKE_SERIAL = "1234567890123"
FAKE_MAC = "AABBCCDDEEFF"
ENTRY_DATA = {CONF_SERIAL: FAKE_SERIAL, CONF_MAC: FAKE_MAC}


def load_frame(name: str) -> str:
    return (FIXTURES / name).read_text().strip()


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def no_real_cloud():
    """Jamais de vrai réseau : une commande non simulée échoue tout de suite,
    au lieu d'une résolution DNS qui dépend de la machine (CI)."""
    import aiohttp

    def _refuse(*args, **kwargs):
        raise aiohttp.ClientConnectionError("réseau interdit dans les tests")

    with patch("aiohttp.ClientSession.ws_connect", side_effect=_refuse):
        yield


def with_dynamic_mode(frame: str, dynamic: bool = True) -> str:
    """Profil du poêle : dynamique (h18 = h22 = 1) ou manuel (0)."""
    parts = frame.split("|")
    parts[18] = parts[22] = "01" if dynamic else "00"
    return "|".join(parts)


@pytest.fixture
def info_frame() -> str:
    """Trame réelle (puissance 5), poêle en mode dynamique : la configuration
    que l'intégration impose quand elle pilote. La trame brute, capturée en
    mode manuel, sert aux tests de décodage."""
    return with_dynamic_mode(load_frame("frame_info_power5.txt"))


@pytest.fixture
def mock_get_info(info_frame):
    """Remplace l'appel cloud par la trame enregistrée."""
    with patch(
        "custom_components.mcz_maestro_gen1.transport.CloudTransport.async_get_info",
        autospec=True,
        return_value=decode_info(info_frame),
    ) as mock:
        yield mock


@pytest.fixture
def domain() -> str:
    return DOMAIN
