"""The daemon's control socket: one JSON line in, one JSON line out.

Same protocol shape as bring-back-personal's bbpd: requests are
{"version", "id", "command", "arguments", "actor"} and replies
{"version", "id", "ok", "result" | "error"}. The socket is user-only, and a
live socket at the path means another daemon is already running.
"""

from __future__ import annotations

import json
import os
import socket
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

PROTOCOL_VERSION = 1
MAX_LINE = 64 * 1024

Dispatch = Callable[[str, dict[str, Any]], Any]


class ControlError(RuntimeError):
    pass


def bind(path: Path) -> socket.socket:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.exists():
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            probe.connect(str(path))
        except OSError:
            path.unlink()
        else:
            raise ControlError(f"another tiki-toki daemon is serving {path}")
        finally:
            probe.close()
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    os.chmod(path, 0o600)
    server.listen(8)
    server.setblocking(False)
    return server


def handle(line: bytes, dispatch: Dispatch) -> bytes:
    request_id: Any = None
    try:
        request = json.loads(line)
        if not isinstance(request, dict):
            raise ValueError("request must be an object")
        request_id = request.get("id")
        if request.get("version") != PROTOCOL_VERSION:
            raise ValueError("unsupported protocol version")
        arguments = request.get("arguments", {})
        if not isinstance(arguments, dict):
            raise ValueError("arguments must be an object")
        result = dispatch(str(request["command"]), arguments)
        response: dict[str, Any] = {"ok": True, "result": result}
    except (ValueError, KeyError, TypeError) as error:
        response = {"ok": False, "error": {"type": type(error).__name__, "message": str(error)}}
    except Exception:  # never let one request take the daemon down
        response = {"ok": False, "error": {"type": "InternalError", "message": "daemon error"}}
    response.update(version=PROTOCOL_VERSION, id=request_id)
    return json.dumps(response, separators=(",", ":")).encode() + b"\n"


def serve_one(connection: socket.socket, dispatch: Dispatch) -> None:
    """Answer one request on an accepted connection, then close it."""
    try:
        connection.settimeout(2)
        buffer = bytearray()
        while not buffer.endswith(b"\n") and len(buffer) < MAX_LINE:
            chunk = connection.recv(4096)
            if not chunk:
                break
            buffer.extend(chunk)
        if buffer:
            connection.sendall(handle(bytes(buffer), dispatch))
    except OSError:
        pass
    finally:
        connection.close()


class Client:
    def __init__(self, path: Path, actor: str = "you") -> None:
        self.path = path
        self.actor = actor

    def call(
        self, command: str, arguments: dict[str, Any] | None = None, timeout: float = 2
    ) -> Any:
        request_id = uuid.uuid4().hex
        request = {
            "version": PROTOCOL_VERSION,
            "id": request_id,
            "command": command,
            "arguments": arguments or {},
            "actor": self.actor,
        }
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(timeout)
                connection.connect(str(self.path))
                connection.sendall(json.dumps(request).encode() + b"\n")
                buffer = bytearray()
                while not buffer.endswith(b"\n"):
                    chunk = connection.recv(65536)
                    if not chunk:
                        break
                    buffer.extend(chunk)
        except OSError as error:
            raise ControlError(f"the daemon is not reachable at {self.path}") from error
        if not buffer:
            raise ControlError("the daemon closed the connection without answering")
        response = json.loads(buffer)
        if response.get("id") != request_id:
            raise ControlError("the daemon answered a different request")
        if not response.get("ok"):
            raise ControlError(response.get("error", {}).get("message", "request failed"))
        return response.get("result")
