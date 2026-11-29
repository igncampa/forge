from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def _spawn_mcp(tmp_path: Path, extra_args: list[str] | None = None) -> subprocess.Popen[bytes]:
    env = os.environ.copy()
    env["FORGE_DATA_DIR"] = str(tmp_path / "data")
    # Set empty FORGE_DATABASE_URL (overriding any local .env) to prove SQLite auto-derivation works.
    env["FORGE_DATABASE_URL"] = ""
    env["FORGE_REDIS_URL"] = ""
    cmd = [sys.executable, "-m", "forge", "mcp", "serve", *(extra_args or [])]
    return subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )


def _send_jsonl(proc: subprocess.Popen[bytes], payload: dict | str) -> None:
    assert proc.stdin is not None
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    proc.stdin.write((raw + "\n").encode("utf-8"))
    proc.stdin.flush()


def _recv_jsonl(proc: subprocess.Popen[bytes]) -> dict:
    assert proc.stdout is not None
    line = proc.stdout.readline()
    assert line, f"EOF waiting for MCP response. stderr={proc.stderr.read().decode() if proc.stderr else ''}"
    return json.loads(line.decode("utf-8"))


def _call_tool(proc: subprocess.Popen[bytes], req_id: int, name: str, arguments: dict) -> tuple[dict, dict]:
    _send_jsonl(
        proc,
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    resp = _recv_jsonl(proc)
    assert resp["id"] == req_id
    assert "result" in resp, f"Unexpected error response: {resp}"
    result = resp["result"]
    text = result["content"][0]["text"]
    parsed = json.loads(text) if not result.get("isError") else {"error_text": text}
    return result, parsed


def test_mcp_stdio_handshake_and_ffcrm_lifecycle(tmp_path: Path):
    # Create a sample spec folder mimicking /home/desktop/Documents/ffcrm
    spec_dir = tmp_path / "ffcrm-spec"
    (spec_dir / "docs").mkdir(parents=True)
    (spec_dir / ".git").mkdir()
    (spec_dir / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (spec_dir / "AGENTS.md").write_text("# Agent instructions\n", encoding="utf-8")
    (spec_dir / "README.md").write_text(
        "# FFCRM Master Technical Implementation Sheet\n\nFreight, 3PL, and customs platform.\n",
        encoding="utf-8",
    )
    (spec_dir / "docs" / "01-event-storming.md").write_text(
        "# Event Storming\n\nICS2 customs filing and shipment booking events.\n",
        encoding="utf-8",
    )

    proc = _spawn_mcp(tmp_path)
    try:
        # 1. initialize handshake
        _send_jsonl(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest-mcp-client", "version": "1.0.0"},
                },
            },
        )
        init_resp = _recv_jsonl(proc)
        assert init_resp["jsonrpc"] == "2.0"
        assert init_resp["id"] == 1
        assert init_resp["result"]["protocolVersion"] == "2025-03-26"
        assert init_resp["result"]["serverInfo"]["name"] == "forge"
        assert "tools" in init_resp["result"]["capabilities"]

        # 2. notifications (must produce zero responses)
        _send_jsonl(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        _send_jsonl(proc, {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 99}})

        # 3. ping (proves notifications produced no stray output ahead of ping response)
        _send_jsonl(proc, {"jsonrpc": "2.0", "id": 2, "method": "ping"})
        ping_resp = _recv_jsonl(proc)
        assert ping_resp == {"jsonrpc": "2.0", "id": 2, "result": {}}

        # 4. tools/list
        _send_jsonl(proc, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        tools_resp = _recv_jsonl(proc)
        tools = tools_resp["result"]["tools"]
        names = {t["name"] for t in tools}
        expected = {
            "forge_list_projects",
            "forge_create_project",
            "forge_get_project_status",
            "forge_ingest_spec",
            "forge_list_entities",
            "forge_get_entity",
            "forge_write_doc",
            "forge_create_work_order",
            "forge_list_work_orders",
            "forge_get_work_order",
            "forge_get_next_work_order",
            "forge_update_work_order_status",
            "forge_append_execution_log",
            "forge_search_context",
            "forge_lint_and_reindex",
            "forge_report_assumption",
        }
        assert expected.issubset(names)
        for tool in tools:
            assert tool["description"]
            assert tool["inputSchema"]["type"] == "object"

        # 5. End-to-end tools/call flow for ffcrm
        res, created = _call_tool(
            proc,
            10,
            "forge_create_project",
            {"project_id": "ffcrm", "name": "FFCRM Platform"},
        )
        assert not res.get("isError")
        assert created["id"] == "ffcrm"

        _, projects = _call_tool(proc, 11, "forge_list_projects", {})
        assert any(p["id"] == "ffcrm" for p in projects)

        _, ingested = _call_tool(
            proc,
            12,
            "forge_ingest_spec",
            {"project_id": "ffcrm", "source_path": str(spec_dir)},
        )
        assert set(ingested["files_copied"]) == {
            "artifacts/spec/README.md",
            "artifacts/spec/docs/01-event-storming.md",
        }

        _, artifacts = _call_tool(
            proc,
            13,
            "forge_list_entities",
            {"project_id": "ffcrm", "type": "artifact"},
        )
        art_keys = {a["external_key"] for a in artifacts}
        assert "ART-spec-README" in art_keys
        assert "ART-spec-docs-01-event-storming" in art_keys

        _, art_doc = _call_tool(
            proc,
            14,
            "forge_get_entity",
            {"project_id": "ffcrm", "key": "ART-spec-docs-01-event-storming"},
        )
        assert "ICS2 customs filing" in art_doc["content"]

        frd_md = """---
id: FRD-poc
title: Minimal Carrier and Customs PoC
prefix: POC
---

# Minimal Carrier and Customs PoC

## Overview

End-to-end booking and ICS2 customs filing proof of concept.

## Terminology

- **Consignment**: Cargo moving under one transport contract.

## Requirements

### REQ-POC-001: Create shipment booking

**User Story:** As a forwarder, I want to create a booking so that cargo space is reserved.

**Acceptance Criteria:**

- AC-POC-001.1: When valid booking data is submitted, the system shall persist a booking and emit BookingRequested.
"""
        _, written_doc = _call_tool(
            proc,
            15,
            "forge_write_doc",
            {"project_id": "ffcrm", "path": "requirements/poc/FRD.md", "content": frd_md},
        )
        assert written_doc["ok"] is True
        assert written_doc["lint_issues"] == []

        _, wo = _call_tool(
            proc,
            16,
            "forge_create_work_order",
            {
                "project_id": "ffcrm",
                "title": "Booking domain model and repository",
                "status": "ready",
                "phase": 1,
                "traces_to": ["REQ-POC-001", "ART-spec-docs-01-event-storming"],
                "summary": "Implement Booking aggregate and repository.",
                "in_scope": ["Booking aggregate", "Unit tests"],
                "out_of_scope": ["Live carrier EDI"],
                "implementation_plan": ["Define Booking model", "Add tests"],
            },
        )
        assert wo["id"] == "WO-0001"
        assert wo["status"] == "ready"

        _, status = _call_tool(proc, 17, "forge_get_project_status", {"project_id": "ffcrm"})
        assert status["work_orders_by_status"] == {"ready": 1}
        assert status["next_ready"]["id"] == "WO-0001"
        assert status["lint_errors"] == 0

        _, claimed = _call_tool(
            proc,
            18,
            "forge_get_next_work_order",
            {"project_id": "ffcrm", "claim": True},
        )
        assert claimed["id"] == "WO-0001"
        assert claimed["status"] == "in_progress"
        assert "REQ-POC-001" in claimed["context"]
        assert "ICS2 customs filing" in claimed["context"]

        _, log_res = _call_tool(
            proc,
            19,
            "forge_append_execution_log",
            {"project_id": "ffcrm", "wo_id": "WO-0001", "message": "Implemented Booking aggregate; pytest passed."},
        )
        assert log_res["ok"] is True

        _, wo_detail = _call_tool(
            proc,
            20,
            "forge_get_work_order",
            {"project_id": "ffcrm", "wo_id": "WO-0001"},
        )
        assert "Implemented Booking aggregate" in (wo_detail["execution_log"] or "")

        _, done_wo = _call_tool(
            proc,
            21,
            "forge_update_work_order_status",
            {"project_id": "ffcrm", "wo_id": "WO-0001", "status": "done"},
        )
        assert done_wo["status"] == "done"

        _, search_hits = _call_tool(
            proc,
            22,
            "forge_search_context",
            {"project_id": "ffcrm", "query": "ICS2"},
        )
        assert any(h["external_key"] == "ART-spec-docs-01-event-storming" for h in search_hits)

        _, assumption = _call_tool(
            proc,
            23,
            "forge_report_assumption",
            {"project_id": "ffcrm", "wo_id": "WO-0001", "message": "Use PostgreSQL for PoC persistence"},
        )
        assert assumption["ok"] is True

        _, lint_res = _call_tool(proc, 24, "forge_lint_and_reindex", {"project_id": "ffcrm"})
        assert lint_res["orphans"] == []
        assert not [i for i in lint_res["lint_issues"] if i["severity"] == "error"]
    finally:
        assert proc.stdin is not None
        proc.stdin.close()
        rc = proc.wait(timeout=10)
        stderr_out = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        assert rc == 0, f"MCP server exited with {rc}: {stderr_out}"


def test_mcp_stdio_content_length_and_error_handling(tmp_path: Path):
    proc = _spawn_mcp(tmp_path, extra_args=["--project", "demo"])
    try:
        assert proc.stdin is not None and proc.stdout is not None

        # Content-Length framed initialize
        payload = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05"},
            }
        ).encode("utf-8")
        proc.stdin.write(f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii") + payload)
        proc.stdin.flush()

        # Expect Content-Length framed response
        header_line = proc.stdout.readline().decode("ascii")
        assert header_line.lower().startswith("content-length:")
        length = int(header_line.split(":", 1)[1].strip())
        blank = proc.stdout.readline()
        assert blank == b"\r\n"
        body = json.loads(proc.stdout.read(length).decode("utf-8"))
        assert body["id"] == 1
        assert body["result"]["protocolVersion"] == "2024-11-05"

        # Malformed JSON must return -32700 and NOT crash the server
        _send_jsonl(proc, "{not valid json")
        parse_err = _recv_jsonl(proc)
        assert parse_err["error"]["code"] == -32700

        # Unknown method returns -32601
        _send_jsonl(proc, {"jsonrpc": "2.0", "id": 2, "method": "does/not/exist"})
        not_found = _recv_jsonl(proc)
        assert not_found["error"]["code"] == -32601

        # Missing required argument returns isError: True with clean message
        res, err_info = _call_tool(proc, 3, "forge_get_work_order", {})
        assert res["isError"] is True
        assert "Missing required argument: wo_id" in err_info["error_text"]

        # Server still alive for ping
        _send_jsonl(proc, {"jsonrpc": "2.0", "id": 4, "method": "ping"})
        assert _recv_jsonl(proc) == {"jsonrpc": "2.0", "id": 4, "result": {}}
    finally:
        assert proc.stdin is not None
        proc.stdin.close()
        assert proc.wait(timeout=10) == 0
