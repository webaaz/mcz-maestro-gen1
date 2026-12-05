"""Tests du config flow."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mcz_maestro_gen1.const import DOMAIN
from custom_components.mcz_maestro_gen1.transport import (
    MaestroConnectionError,
    MaestroNoResponseError,
)

from .conftest import ENTRY_DATA, FAKE_MAC, FAKE_SERIAL

USER_INPUT = {"serial": " 1234567890123", "mac": "aa:bb:cc:dd:ee:ff"}
GET_INFO = "custom_components.mcz_maestro_gen1.transport.CloudTransport.async_get_info"


async def _start(hass: HomeAssistant):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )


async def test_flow_success(hass: HomeAssistant, mock_get_info):
    result = await _start(hass)
    assert result["type"] is FlowResultType.FORM
    with patch(f"custom_components.{DOMAIN}.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"serial": FAKE_SERIAL, "mac": FAKE_MAC}
    assert result["result"].unique_id == FAKE_SERIAL


@pytest.mark.parametrize(
    ("exc", "error"),
    [(MaestroConnectionError, "cannot_connect"), (MaestroNoResponseError, "no_response")],
)
async def test_flow_errors_then_recover(hass: HomeAssistant, info_frame, exc, error):
    result = await _start(hass)
    with patch(GET_INFO, side_effect=exc("x")):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    from custom_components.mcz_maestro_gen1.protocol import decode_info

    with (
        patch(GET_INFO, return_value=decode_info(info_frame)),
        patch(f"custom_components.{DOMAIN}.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_flow_invalid_format(hass: HomeAssistant):
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"serial": "1234567890123", "mac": "nope"}
    )
    assert result["errors"] == {"base": "invalid_format"}


async def test_flow_already_configured(hass: HomeAssistant, mock_get_info):
    MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, unique_id=FAKE_SERIAL).add_to_hass(hass)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
