"""Batch 32: the language server also speaks TCP and can keep a log."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _start(tmp_path: Path) -> tuple[subprocess.Popen, int, Path]:
    log = tmp_path / "lsp.log"
    process = subprocess.Popen(
        [sys.executable, "-m", "api.cli", "lsp", "--port", "0", "--log", str(log)],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    line = process.stderr.readline().strip()
    assert "listening on 127.0.0.1:" in line, line
    return process, int(line.rsplit(":", 1)[1]), log


def test_tcp_initialize_and_log(tmp_path: Path) -> None:
    process, port, log = _start(tmp_path)
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
            reader = connection.makefile("rwb")

            def send(payload: dict) -> None:
                data = json.dumps(payload).encode()
                reader.write(b"Content-Length: %d\r\n\r\n" % len(data) + data)
                reader.flush()

            def read() -> dict:
                header = reader.readline()
                length = int(header.split(b":")[1])
                reader.readline()
                return json.loads(reader.read(length))

            send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            assert "capabilities" in read()["result"]
            send({"jsonrpc": "2.0", "id": 2, "method": "shutdown", "params": None})
            read()
            send({"jsonrpc": "2.0", "method": "exit", "params": None})
        process.wait(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()
    assert process.returncode == 0
    text = log.read_text(encoding="utf-8")
    assert "request initialize id=1" in text
