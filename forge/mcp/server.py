from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from typing import Any

from forge import __version__
from forge.config import get_settings
from forge.db.bootstrap import ensure_db_ready
from forge.db.session import async_session_factory, dispose_engine
from forge.mcp.tools import TOOL_DEFS, dispatch_tool

SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)
DEFAULT_PROTOCOL_VERSION = "2024-11-05"


class McpStdioServer:
    """MCP JSON-RPC 2.0 stdio server for Forge.

    Supports both newline-delimited JSON (MCP stdio standard) and
    Content-Length framed JSON-RPC messages.
    """

    def __init__(self, project_id: str | None = None):
        self.project_id = project_id

    async def handle(self, message: Any) -> dict[str, Any] | None:
        if not isinstance(message, dict):
            return _jsonrpc_error(None, -32600, "Invalid Request: expected JSON object")

        has_id = "id" in message
        mid = message.get("id")
        method = message.get("method")
        params = message.get("params")

        if not isinstance(method, str) or not method:
            if not has_id:
                return None
            return _jsonrpc_error(mid, -32600, "Invalid Request: missing method")

        # JSON-RPC 2.0 notifications have no id and MUST NOT receive a response.
        if not has_id:
            return None

        if params is None:
            params = {}
        elif not isinstance(params, dict):
            return _jsonrpc_error(mid, -32602, "Invalid params: expected JSON object")

        if method == "initialize":
            requested = params.get("protocolVersion")
            version = (
                requested
                if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS
                else DEFAULT_PROTOCOL_VERSION
            )
            return {
                "jsonrpc": "2.0",
                "id": mid,
                "result": {
                    "protocolVersion": version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "forge", "version": __version__},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": mid, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": mid,
                "result": {"tools": TOOL_DEFS},
            }

        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments")
            if not isinstance(name, str) or not name.strip():
                return _jsonrpc_error(mid, -32602, "Invalid params: tool 'name' is required")
            if arguments is None:
                arguments = {}
            elif not isinstance(arguments, dict):
                return _jsonrpc_error(mid, -32602, "Invalid params: 'arguments' must be an object")

            try:
                await ensure_db_ready()
                async with async_session_factory()() as session:
                    result = await dispatch_tool(
                        session,
                        name,
                        arguments,
                        default_project=self.project_id,
                        actor="mcp",
                    )
                return {
                    "jsonrpc": "2.0",
                    "id": mid,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(result, indent=2, default=str),
                            }
                        ]
                    },
                }
            except KeyError as e:
                missing = e.args[0] if e.args else str(e)
                return _tool_error(mid, f"Missing required argument: {missing}")
            except Exception as e:
                return _tool_error(mid, str(e))

        return _jsonrpc_error(mid, -32601, f"Method not found: {method}")

    async def run(self) -> None:
        # Keep stdout strictly reserved for JSON-RPC frames.
        logging.basicConfig(stream=sys.stderr, level=logging.WARNING, force=True)
        get_settings().ensure_dirs()
        await ensure_db_ready()

        in_fd = sys.stdin.fileno()
        out_stream = sys.stdout.buffer
        buffer = b""
        try:
            while True:
                chunk = await asyncio.to_thread(os.read, in_fd, 65536)
                if not chunk:
                    break
                buffer += chunk
                while True:
                    status, message, framing, buffer = _try_extract_message(buffer)
                    if status == "incomplete":
                        break
                    if status == "empty":
                        continue
                    if status == "parse_error":
                        response: dict[str, Any] | None = _jsonrpc_error(
                            None, -32700, f"Parse error: {message}"
                        )
                    else:
                        response = await self.handle(message)
                    if response is not None:
                        _write_frame(out_stream, response, framing)
        finally:
            await dispose_engine()


def _jsonrpc_error(mid: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": mid,
        "error": {"code": code, "message": message},
    }


def _tool_error(mid: Any, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": mid,
        "result": {
            "isError": True,
            "content": [{"type": "text", "text": message}],
        },
    }


def _write_frame(stream, response: dict[str, Any], framing: str) -> None:
    body = json.dumps(response, separators=(",", ":")).encode("utf-8")
    if framing == "content-length":
        frame = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
    else:
        frame = body + b"\n"
    stream.write(frame)
    stream.flush()


def _try_extract_message(buffer: bytes) -> tuple[str, Any, str, bytes]:
    """Extract one JSON-RPC message from buffer.

    Returns (status, payload_or_error, framing, remaining_buffer).
    status is one of: 'ok', 'incomplete', 'empty', 'parse_error'.
    """
    stripped = buffer.lstrip(b"\r\n")
    if not stripped:
        return "incomplete", None, "jsonl", b""

    # Content-Length framing (LSP / legacy MCP style)
    if stripped[:15].lower() == b"content-length:":
        header_end = stripped.find(b"\r\n\r\n")
        if header_end < 0:
            return "incomplete", None, "content-length", stripped
        header = stripped[:header_end].decode("utf-8", errors="replace")
        length: int | None = None
        for line in header.split("\r\n"):
            if line.lower().startswith("content-length:"):
                try:
                    length = int(line.split(":", 1)[1].strip())
                except ValueError:
                    return "parse_error", "Invalid Content-Length header", "content-length", stripped[header_end + 4 :]
        if length is None or length < 0:
            return "parse_error", "Missing Content-Length header", "content-length", stripped[header_end + 4 :]
        start = header_end + 4
        if len(stripped) < start + length:
            return "incomplete", None, "content-length", stripped
        body = stripped[start : start + length]
        rest = stripped[start + length :]
        try:
            return "ok", json.loads(body.decode("utf-8")), "content-length", rest
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            return "parse_error", str(e), "content-length", rest

    # Newline-delimited JSON (MCP stdio standard)
    nl = buffer.find(b"\n")
    if nl < 0:
        return "incomplete", None, "jsonl", buffer
    raw_line = buffer[:nl]
    rest = buffer[nl + 1 :]
    line = raw_line.decode("utf-8", errors="replace").strip()
    if not line:
        return "empty", None, "jsonl", rest
    try:
        return "ok", json.loads(line), "jsonl", rest
    except json.JSONDecodeError as e:
        return "parse_error", str(e), "jsonl", rest


async def serve_mcp(project_id: str | None = None) -> None:
    server = McpStdioServer(project_id)
    await server.run()
