"""Tests du transport cloud avec un faux websocket (aucun accès réseau)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import aiohttp
import pytest

from custom_components.mcz_maestro_gen1.protocol import MaestroProtocolError
from custom_components.mcz_maestro_gen1.transport import (
    CloudTransport,
    MaestroConnectionError,
    MaestroNoResponseError,
)

from .conftest import FAKE_MAC, FAKE_SERIAL


def _text(data: str):
    return SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=data)


class FakeWS:
    """Rejoue un script : messages initiaux, puis réponses déclenchées par les envois."""

    def __init__(self, initial, reply_to_chiedo=None, hang=False):
        self.queue: asyncio.Queue = asyncio.Queue()
        for m in initial:
            self.queue.put_nowait(m)
        self.reply = reply_to_chiedo or []
        self.hang = hang
        self.sent: list[str] = []

    async def send_str(self, data: str) -> None:
        self.sent.append(data)
        if '"chiedo"' in data:
            for m in self.reply:
                self.queue.put_nowait(m)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.queue.empty() and not self.hang:
            raise StopAsyncIteration
        return await self.queue.get()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    def __init__(self, ws=None, error: Exception | None = None):
        self.ws = ws
        self.error = error
        self.urls: list[str] = []

    def ws_connect(self, url, **kwargs):
        self.urls.append(url)
        if self.error:
            raise self.error
        return self.ws


def _rispondo(frame: str):
    return _text("42" + json.dumps(["rispondo", {"stringaRicevuta": frame}]))


OPEN = _text('0{"sid":"x","upgrades":[],"pingInterval":5000,"pingTimeout":25000}')


async def test_fetch_info_ok(info_frame):
    ws = FakeWS([OPEN, _text("40")], [_rispondo("00|0f00"), _rispondo(info_frame)])
    session = FakeSession(ws)
    info = await CloudTransport(session, FAKE_SERIAL, FAKE_MAC).async_get_info()
    assert info.ambient_temperature == 20.0
    assert session.urls == ["ws://app.mcz.it:9000/socket.io/?EIO=3&transport=websocket"]
    events = [json.loads(s[2:])[0] for s in ws.sent]
    assert events == ["join", "chiedo"]
    assert json.loads(ws.sent[1][2:])[1]["richiesta"] == "C|RecuperoInfo"
    assert all("WriteParametri" not in s for s in ws.sent)


async def test_does_not_send_before_namespace_ack(info_frame):
    ws = FakeWS([OPEN])  # jamais de "40"
    with pytest.raises(MaestroConnectionError):
        await CloudTransport(FakeSession(ws), FAKE_SERIAL, FAKE_MAC).async_get_info()
    assert ws.sent == []


async def test_answers_server_ping(info_frame):
    ws = FakeWS([OPEN, _text("40"), _text("2")], [_rispondo(info_frame)])
    await CloudTransport(FakeSession(ws), FAKE_SERIAL, FAKE_MAC).async_get_info()
    assert "3" in ws.sent


async def test_no_response_times_out():
    ws = FakeWS([OPEN, _text("40")], hang=True)
    transport = CloudTransport(FakeSession(ws), FAKE_SERIAL, FAKE_MAC, timeout=0.1)
    with pytest.raises(MaestroNoResponseError):
        await transport.async_get_info()


async def test_connection_error():
    session = FakeSession(error=aiohttp.ClientConnectionError("boom"))
    with pytest.raises(MaestroConnectionError):
        await CloudTransport(session, FAKE_SERIAL, FAKE_MAC).async_get_info()


async def test_write_request_refused_before_connecting():
    session = FakeSession(FakeWS([]))
    with pytest.raises(MaestroProtocolError):
        await CloudTransport(session, FAKE_SERIAL, FAKE_MAC).async_write(36, 9)
    assert session.urls == []


async def test_write_sends_join_then_command_and_returns_on_ack():
    ws = FakeWS([OPEN, _text("40")], [_rispondo("01|0f")])
    await CloudTransport(FakeSession(ws), FAKE_SERIAL, FAKE_MAC).async_write(42, 41)
    events = [json.loads(s[2:]) for s in ws.sent]
    assert [e[0] for e in events] == ["join", "chiedo"]
    assert events[1][1]["richiesta"] == "C|WriteParametri|42|41"
    assert events[1][1]["tipoChiamata"] == 1


async def test_write_without_ack_is_considered_sent(monkeypatch):
    monkeypatch.setattr(
        "custom_components.mcz_maestro_gen1.transport.WRITE_ACK_WAIT", 0.05
    )
    ws = FakeWS([OPEN, _text("40")], hang=True)
    await CloudTransport(FakeSession(ws), FAKE_SERIAL, FAKE_MAC).async_write(34, 40)
    assert any("WriteParametri|34|40" in s for s in ws.sent)


async def test_write_fails_if_never_connected():
    ws = FakeWS([OPEN], hang=True)
    transport = CloudTransport(FakeSession(ws), FAKE_SERIAL, FAKE_MAC, timeout=0.1)
    with pytest.raises(MaestroConnectionError):
        await transport.async_write(34, 1)
    assert ws.sent == []
