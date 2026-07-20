from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from forge.config import get_settings
from forge.db.session import async_session_factory, dispose_engine
from forge.mcp.tools import TOOL_DEFS, dispatch_tool


class McpStdioServer:
    """Minimal MCP-style JSON-RPC stdio server for Forge tools.

    Speaks a practical subset:
    - initialize
    - tools/list
    - tools/call
    - ping
    """

    def __init__(self, project_id: str):
        self.project_id = project_id
        self._id = 0

    async def handle(self, message: dict[str, Any]) -> dict[str, Any] | None:
        mid = message.get("id")
        method = message.get("method")
        params = message.get("params") or {}

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": mid,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "forge", "version": "0.1.0"},
                },
            }
        if method == "notifications/initialized":
            return None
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
            arguments = params.get("arguments") or {}
            try:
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
            except Exception as e:
                return {
                    "jsonrpc": "2.0",
                    "id": mid,
                    "result": {
                        "isError": True,
                        "content": [{"type": "text", "text": str(e)}],
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": mid,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    async def run(self) -> None:
        get_settings().ensure_dirs()
        loop = asyncio.get_event_loop()
        reader = asyncio.StreamReader()
        protocol = asyncio.StreamReaderProtocol(reader)
        await loop.connect_read_pipe(lambda: protocol, sys.stdin)
        writer_transport, writer_protocol = await loop.connect_write_pipe(
            asyncio.streams.FlowControlMixin, sys.stdout
        )
        writer = asyncio.StreamWriter(writer_transport, writer_protocol, reader, loop)

        # Line-delimited JSON-RPC (simple transport for local agents/tests).
        # Also accept Content-Length framed messages.
        buffer = b""
        try:
            while True:
                chunk = await reader.read(4096)
                if not chunk:
                    break
                buffer += chunk
                while True:
                    message, buffer = _try_extract_message(buffer)
                    if message is None:
                        break
                    response = await self.handle(message)
                    if response is not None:
                        data = (json.dumps(response) + "\n").encode("utf-8")
                        writer.write(data)
                        await writer.drain()
        finally:
            await dispose_engine()


def _try_extract_message(buffer: bytes) -> tuple[dict | None, bytes]:
    # Content-Length framing
    if buffer.startswith(b"Content-Length:"):
        header_end = buffer.find(b"\r\n\r\n")
        if header_end < 0:
            return None, buffer
        header = buffer[:header_end].decode("utf-8", errors="replace")
        length = None
        for line in header.split("\r\n"):
            if line.lower().startswith("content-length:"):
                length = int(line.split(":", 1)[1].strip())
        if length is None:
            return None, buffer[header_end + 4 :]
        start = header_end + 4
        if len(buffer) < start + length:
            return None, buffer
        body = buffer[start : start + length]
        rest = buffer[start + length :]
        return json.loads(body.decode("utf-8")), rest

    # Newline-delimited JSON
    nl = buffer.find(b"\n")
    if nl < 0:
        return None, buffer
    line = buffer[:nl].decode("utf-8").strip()
    rest = buffer[nl + 1 :]
    if not line:
        return None, rest
    return json.loads(line), rest


async def serve_mcp(project_id: str) -> None:
    server = McpStdioServer(project_id)
    await server.run()
