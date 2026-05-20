"""
OpenClaw — minimal stand-in for the Apex agentic runtime.

Accepts agent-task invocations over HTTP. Each invocation simulates an
in-flight agent run by allocating memory proportional to the task's
declared context size and holding it until the run "completes."

This is intentionally simple. It is not a faithful model of the real
runtime; it just exhibits the same memory-residency shape (context +
tool-call traces held in RAM for the lifetime of a run).
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = logging.getLogger("openclaw")

DEFAULT_HOLD_SECONDS = float(os.environ.get("OPENCLAW_HOLD_SECONDS", "30"))
DEFAULT_ALLOC_MB = int(os.environ.get("OPENCLAW_DEFAULT_ALLOC_MB", "40"))
MAX_CONCURRENT_SLOTS = int(os.environ.get("OPENCLAW_MAX_CONCURRENT_SLOTS", "8"))
MAX_MEMORY_MB = int(os.environ.get("OPENCLAW_MAX_MEMORY_MB", str(MAX_CONCURRENT_SLOTS * 1024)))
MEMORY_BUFFER_SIZE = 16 # extra buffer to prevent OOM due to memory accounting imprecision
PORT = int(os.environ.get("PORT", "8000"))

_active_runs: dict[str, dict] = {}
_active_lock = threading.Lock()
_semaphore = threading.Semaphore(MAX_CONCURRENT_SLOTS)


def _allocate(mb: int) -> bytearray:
    # bytearray() zero-fills, which forces real page commits — important for
    # the cgroup memory accountant to actually see this as RSS.
    return bytearray(mb * 1024 * 1024)


def _run_task(run_id: str, alloc_mb: int, hold_seconds: float) -> None:
    buf = _allocate(alloc_mb)
    with _active_lock:
        _active_runs[run_id] = {
            "alloc_mb": alloc_mb,
            "started_at": time.time(),
            "_buf": buf,
        }
    _emit("run.allocated", run_id=run_id, alloc_mb=alloc_mb, active=len(_active_runs))
    try:
        time.sleep(hold_seconds)
    finally:
        with _active_lock:
            _active_runs.pop(run_id, None)
        _semaphore.release()
        _emit("run.released", run_id=run_id, active=len(_active_runs))


def _emit(event: str, **fields) -> None:
    payload = {"ts": time.time(), "event": event, **fields}
    print(json.dumps(payload), flush=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:  # quiet default access log
        return

    def _json(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/healthz":
            self._json(200, {"status": "ok", "active_runs": len(_active_runs)})
            return
        if self.path == "/stats":
            with _active_lock:
                total_mb = sum(r["alloc_mb"] for r in _active_runs.values())
                active = len(_active_runs)

            self._json(200, {"active_runs": active, "approx_alloc_mb": total_mb, 
                             "available_slots": max(0, MAX_CONCURRENT_SLOTS - active)})
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if self.path != "/invoke":
            self._json(404, {"error": "not found"})
            return
        length = int(self.headers.get("content-length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid json"})
            return

        alloc_mb = int(payload.get("alloc_mb", DEFAULT_ALLOC_MB))
        hold_seconds = float(payload.get("hold_seconds", DEFAULT_HOLD_SECONDS))
        run_id = payload.get("run_id") or str(uuid.uuid4())

        _emit("run.accepted", run_id=run_id, alloc_mb=alloc_mb, hold_seconds=hold_seconds)
        
        if alloc_mb > MAX_MEMORY_MB-MEMORY_BUFFER_SIZE:  # sanity check to prevent OOM
            _emit("run.rejected", run_id=run_id, reason="alloc_mb exceeds max capacity")
            self._json(400, {"error": f"alloc_mb exceeds max capacity of {MAX_MEMORY_MB-MEMORY_BUFFER_SIZE} MB"})
            return
        if not _semaphore.acquire(blocking=False):
            _emit("run.rejected", run_id=run_id, reason="max concurrency reached")
            self._json(429, {"error": "max concurrency reached"})
            return
        thread = threading.Thread(
            target=_run_task,
            args=(run_id, alloc_mb, hold_seconds),
            daemon=True,
            name=f"run-{run_id[:8]}",
        )
        thread.start()
        self._json(202, {"run_id": run_id, "alloc_mb": alloc_mb, "hold_seconds": hold_seconds})


def main() -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    _emit("server.start", port=PORT, default_alloc_mb=DEFAULT_ALLOC_MB, default_hold_seconds=DEFAULT_HOLD_SECONDS)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        _emit("server.stop", reason="interrupt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
