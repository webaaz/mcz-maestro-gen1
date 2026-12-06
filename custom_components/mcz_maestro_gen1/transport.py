"""Transports vers le poêle.

`MaestroTransport` est l'interface ; `CloudTransport` parle au cloud MCZ
(socket.io sur app.mcz.it:9000). Un `LocalTransport` (websocket sur le point
d'accès du poêle, 192.168.120.1:81) pourra l'implémenter plus tard : il
renvoie les mêmes trames.
"""

from __future__ import annotations

import abc
import asyncio
import logging

import aiohttp

from .const import DEFAULT_CLOUD_URL, REQUEST_TIMEOUT, WRITE_ACK_WAIT
from .protocol import (
    FRAME_INFO,
    REQUEST_INFO,
    MaestroInfo,
    MaestroProtocolError,
    build_event,
    decode_info,
    join_payload,
    parse_event,
    request_payload,
    write_request,
)

_LOGGER = logging.getLogger(__name__)


class MaestroError(Exception):
    """Erreur de base."""


class MaestroConnectionError(MaestroError):
    """Serveur injoignable ou connexion coupée."""


class MaestroNoResponseError(MaestroError):
    """Connecté, mais le poêle n'a pas répondu (hors ligne ou identifiants faux)."""


class MaestroTransport(abc.ABC):
    """Interface commune aux transports."""

    @abc.abstractmethod
    async def async_request(self, request: str, frame_type: str | None) -> str | None:
        """Envoie une requête ; renvoie la trame du type attendu (None pour une commande)."""

    async def async_write(self, param: int, value: int) -> None:
        """Envoie une commande validée (voir protocol.write_request)."""
        await self.async_request(write_request(param, value), None)

    async def async_get_info(self) -> MaestroInfo:
        frame = await self.async_request(REQUEST_INFO, FRAME_INFO)
        if frame is None:
            raise MaestroNoResponseError("aucune trame d'info reçue")
        try:
            return decode_info(frame)
        except MaestroProtocolError as err:
            raise MaestroError(f"trame illisible : {err}") from err


class CloudTransport(MaestroTransport):
    """Client socket.io (Engine.IO v3) minimal, une connexion courte par requête."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        serial: str,
        mac: str,
        url: str = DEFAULT_CLOUD_URL,
        timeout: float = REQUEST_TIMEOUT,
    ) -> None:
        self._session = session
        self._serial = serial
        self._mac = mac
        self._url = f"{url}/socket.io/?EIO=3&transport=websocket"
        self._timeout = timeout

    async def async_request(self, request: str, frame_type: str | None) -> str | None:
        """Lecture (frame_type = type de trame attendu) ou commande (frame_type None).

        Pour une commande, on attend au plus WRITE_ACK_WAIT s une réponse
        quelconque puis on rend la main : le cloud n'accuse pas toujours
        réception, l'effet est vérifié par la relecture qui suit.
        """
        # Lève MaestroProtocolError avant toute connexion si la requête n'est
        # pas autorisée (lecture, ou écriture dans les plages validées).
        chiedo = request_payload(self._serial, self._mac, request)
        is_write = frame_type is None
        connected = False
        sent = False
        loop = asyncio.get_running_loop()
        _LOGGER.debug("Connexion au cloud MCZ pour : %s", request)
        try:
            async with asyncio.timeout(self._timeout) as deadline:
                async with self._session.ws_connect(self._url, heartbeat=None) as ws:
                    async for msg in ws:
                        if msg.type is not aiohttp.WSMsgType.TEXT:
                            if msg.type in (
                                aiohttp.WSMsgType.CLOSE,
                                aiohttp.WSMsgType.CLOSED,
                                aiohttp.WSMsgType.ERROR,
                            ):
                                break
                            continue
                        data: str = msg.data
                        if data.startswith("40") and not connected:
                            # Namespace confirmé : on peut s'identifier et demander.
                            connected = True
                            await ws.send_str(
                                build_event("join", join_payload(self._serial, self._mac))
                            )
                            await ws.send_str(build_event("chiedo", chiedo))
                            sent = True
                            if is_write:
                                _LOGGER.debug("Commande envoyée au poêle : %s", request)
                                deadline.reschedule(loop.time() + WRITE_ACK_WAIT)
                            else:
                                _LOGGER.debug("Requête envoyée : %s", request)
                            continue
                        if data == "2":  # ping serveur
                            await ws.send_str("3")
                            continue
                        event = parse_event(data)
                        if event is None:
                            continue
                        name, payload = event
                        if name != "rispondo" or not isinstance(payload, dict):
                            continue
                        # Seule la trame est journalisée : le reste de la
                        # réponse contient le numéro de série et la MAC.
                        frame = payload.get("stringaRicevuta")
                        if is_write:
                            _LOGGER.debug("Accusé de réception du poêle : %s", frame)
                            return None
                        if isinstance(frame, str) and frame.startswith(frame_type + "|"):
                            _LOGGER.debug("Trame reçue : %s", frame)
                            return frame
                        _LOGGER.debug("Trame ignorée : %s", frame)
        except TimeoutError as err:
            if is_write and sent:
                _LOGGER.debug(
                    "Commande sans accusé après %s s : considérée comme envoyée, "
                    "la relecture dira si elle a pris",
                    WRITE_ACK_WAIT,
                )
                return None
            if connected:
                raise MaestroNoResponseError("le poêle n'a pas répondu") from err
            raise MaestroConnectionError("délai dépassé pour joindre le cloud MCZ") from err
        except (aiohttp.ClientError, OSError) as err:
            raise MaestroConnectionError(f"cloud MCZ injoignable : {err}") from err
        except MaestroProtocolError as err:
            raise MaestroError(str(err)) from err

        if is_write and sent:
            return None
        if connected:
            raise MaestroNoResponseError("connexion fermée sans réponse du poêle")
        raise MaestroConnectionError("connexion fermée par le cloud MCZ")
