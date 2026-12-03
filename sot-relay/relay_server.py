#!/usr/bin/env python3
"""
Self-contained WebSocket relay server for Sea of Tactics.
Supports 5-character/dash room codes (e.g. PIRAT-42, BRIGG-17) with up to 4 players (slots 0..3).

Protocol:
  Client -> Server:
    SYS|JOIN|<ROOM_CODE>|<PLAYER_NAME>
    SYS|PING
    SYS|START|<MATCH_SEED>|<MODE>|<ARCHIPELAGO>
    SYS|LEAVE
    APP|<JSON>

  Server -> Client:
    SYS|JOINED|<ROOM_CODE>|<SLOT>
    SYS|ROSTER|<JSON>
    SYS|PONG
    SYS|LEFT|<SLOT>
    SYS|ERROR|<CODE>|<MESSAGE>
    (relayed) SYS|START|...
    (relayed) APP|<JSON>
"""

import argparse
import asyncio
import json
import logging
import os
import signal
from dataclasses import dataclass, field
from typing import Dict, Optional

import websockets
from websockets.exceptions import ConnectionClosed

MAX_SLOTS = 4

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("SeaOfTacticsRelay")


@dataclass
class ClientInfo:
    websocket: object
    slot: int
    name: str
    room_code: str


@dataclass
class Room:
    code: str
    slots: Dict[int, ClientInfo] = field(default_factory=dict)
    started: bool = False

    def next_free_slot(self) -> Optional[int]:
        for s in range(MAX_SLOTS):
            if s not in self.slots:
                return s
        return None

    def roster_json(self) -> str:
        entries = []
        for s in range(MAX_SLOTS):
            client = self.slots.get(s)
            if client is not None:
                entries.append({
                    "slot": s,
                    "name": client.name,
                    "occupied": True,
                    "connected": True,
                })
            else:
                entries.append({
                    "slot": s,
                    "name": f"Капитан {s + 1}",
                    "occupied": False,
                    "connected": False,
                })
        return json.dumps({"room": self.code, "slots": entries}, ensure_ascii=False)


ROOMS: Dict[str, Room] = {}
CLIENT_BY_WS: Dict[object, ClientInfo] = {}


async def safe_send(ws, message: str) -> bool:
    try:
        await ws.send(message)
        return True
    except Exception:
        return False


async def broadcast_room(room: Room, message: str, exclude_ws=None) -> None:
    targets = [c.websocket for c in list(room.slots.values()) if c.websocket is not exclude_ws]
    if not targets:
        return
    await asyncio.gather(*(safe_send(ws, message) for ws in targets), return_exceptions=True)


def sanitize_name(raw_name: str, slot: int) -> str:
    cleaned = raw_name.replace("|", " ").strip()
    if not cleaned:
        return f"Капитан {slot + 1}"
    return cleaned[:32]


def normalize_room_code(raw_code: str) -> str:
    return raw_code.replace("|", "").strip().upper()


def is_valid_room_code(code: str) -> bool:
    return 5 <= len(code) <= 12


async def remove_client(ws, notify_room: bool = True) -> None:
    client = CLIENT_BY_WS.pop(ws, None)
    if client is None:
        return

    room = ROOMS.get(client.room_code)
    if room is None:
        return

    existing = room.slots.get(client.slot)
    if existing is not None and existing.websocket is ws:
        del room.slots[client.slot]
        log.info("Room %s: slot %d (%s) left", room.code, client.slot, client.name)

        if notify_room and room.slots:
            await broadcast_room(room, f"SYS|LEFT|{client.slot}")
            await broadcast_room(room, f"SYS|ROSTER|{room.roster_json()}")

    if not room.slots:
        ROOMS.pop(room.code, None)
        log.info("Room %s: closed (empty)", room.code)


async def handle_join(ws, room_code_raw: str, player_name_raw: str) -> None:
    room_code = normalize_room_code(room_code_raw)
    if not is_valid_room_code(room_code):
        await safe_send(ws, "SYS|ERROR|INVALID_CODE|Некорректный код комнаты (нужно 5–12 символов).")
        return

    # If already in another room (or re-joining), detach cleanly first
    prev = CLIENT_BY_WS.get(ws)
    if prev is not None:
        if prev.room_code == room_code:
            prev.name = sanitize_name(player_name_raw, prev.slot)
            room = ROOMS[room_code]
            await safe_send(ws, f"SYS|JOINED|{room.code}|{prev.slot}")
            await broadcast_room(room, f"SYS|ROSTER|{room.roster_json()}")
            return
        await remove_client(ws, notify_room=True)

    room = ROOMS.get(room_code)
    if room is None:
        room = Room(code=room_code)
        ROOMS[room_code] = room
        log.info("Room %s: created", room_code)

    slot = room.next_free_slot()
    if slot is None:
        await safe_send(ws, "SYS|ERROR|ROOM_FULL|Комната заполнена (максимум 4 игрока).")
        return

    name = sanitize_name(player_name_raw, slot)
    client = ClientInfo(websocket=ws, slot=slot, name=name, room_code=room.code)
    room.slots[slot] = client
    CLIENT_BY_WS[ws] = client

    log.info("Room %s: slot %d assigned to '%s'", room.code, slot, name)
    await safe_send(ws, f"SYS|JOINED|{room.code}|{slot}")
    await broadcast_room(room, f"SYS|ROSTER|{room.roster_json()}")


async def handle_client(ws) -> None:
    try:
        async for raw in ws:
            if not isinstance(raw, str) or not raw:
                continue

            if raw.startswith("APP|"):
                client = CLIENT_BY_WS.get(ws)
                if client is None:
                    continue
                room = ROOMS.get(client.room_code)
                if room is not None:
                    await broadcast_room(room, raw, exclude_ws=ws)
                continue

            if not raw.startswith("SYS|"):
                continue

            parts = raw.split("|", 4)
            kind = parts[1] if len(parts) > 1 else ""

            if kind == "PING":
                await safe_send(ws, "SYS|PONG")
            elif kind == "JOIN":
                if len(parts) < 3:
                    await safe_send(ws, "SYS|ERROR|BAD_JOIN|Формат: SYS|JOIN|<ROOM_CODE>|<PLAYER_NAME>")
                    continue
                room_code_raw = parts[2]
                player_name_raw = parts[3] if len(parts) > 3 else ""
                await handle_join(ws, room_code_raw, player_name_raw)
            elif kind == "START":
                client = CLIENT_BY_WS.get(ws)
                if client is None:
                    continue
                room = ROOMS.get(client.room_code)
                if room is not None:
                    room.started = True
                    await broadcast_room(room, raw, exclude_ws=ws)
                    log.info("Room %s: match started by slot %d (%s)", room.code, client.slot, raw)
            elif kind == "LEAVE":
                await remove_client(ws, notify_room=True)
    except ConnectionClosed:
        pass
    except Exception as exc:
        log.warning("Client handler error: %s", exc)
    finally:
        await remove_client(ws, notify_room=True)


async def run_server(host: str, port: int) -> None:
    stop_event = asyncio.Event()

    def _request_stop(*_args):
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            asyncio.get_running_loop().add_signal_handler(sig, _request_stop)
        except (NotImplementedError, RuntimeError):
            pass

    async with websockets.serve(handle_client, host, port, ping_interval=20, ping_timeout=20):
        log.info("Sea of Tactics WebSocket relay listening on ws://%s:%d", host, port)
        await stop_event.wait()


def main() -> None:
    parser = argparse.ArgumentParser(description="Sea of Tactics WebSocket Relay Server")
    parser.add_argument("--host", default=os.environ.get("RELAY_HOST", "0.0.0.0"), help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("RELAY_PORT", "8765")), help="Listen port (default: 8765)")
    args = parser.parse_args()

    try:
        asyncio.run(run_server(args.host, args.port))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
