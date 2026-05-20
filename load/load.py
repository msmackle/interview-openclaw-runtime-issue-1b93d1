"""
Load generator for the OpenClaw scenario.

Fires N concurrent /invoke calls at the local OpenClaw instance with a
default per-call allocation that, in aggregate, exceeds the container's
configured memory limit under the broken configuration.

Usage:
    python load/load.py [--url URL] [--concurrency N] [--alloc-mb MB]
                        [--hold-seconds S] [--duration S]

Exits 0 once it finishes firing requests (it does not wait for runs to
complete). It does NOT itself check whether the container died — that is
the job of the test framework (or, for candidates, the human eyeball
watching `docker ps`).
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request

def retry_with_backoff(func, max_retries=5, backoff_base=5, backoff_factor=2):

    for n_retry in range(max_retries):
        print(f"Retrying with backoff with retry {n_retry}...", flush=True)
        try:
            return func()
        except (urllib.error.URLError, urllib.error.HTTPError):
            time.sleep(backoff_base * (backoff_factor ** n_retry))
    raise Exception("Max retries exceeded")

def fire_one(url: str, alloc_mb: int, hold_seconds: float) -> tuple[bool, str]:
    body = json.dumps({"alloc_mb": alloc_mb, "hold_seconds": hold_seconds}).encode()
    req = urllib.request.Request(
        url,
        data=body,
        headers={"content-type": "application/json"},
        method="POST",
    )
    while True: 
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return True, f"{resp.status}"
        except urllib.error.URLError as e:
            # check if response code is 429 Too Many Requests, 
            #      which indicates max concurrency was reached
            if hasattr(e, "code") and e.code == 429:
                retry_with_backoff(lambda: urllib.request.urlopen(req, timeout=5))
            return False, f"urlerror:{e.reason}"
        except Exception as e:  # noqa: BLE001
            return False, f"err:{type(e).__name__}:{e}"

def check_stats(url: str) -> dict:
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=5) as resp:
        if resp.status != 200:
            raise Exception(f"Stats request failed with status {resp.status}")
        data = resp.read()
        return json.loads(data)

def get_concurrency(stats_url: str, default: int) -> int:
    try:
        stats = check_stats(stats_url)
        available = stats.get("available_slots")
        if isinstance(available, int) and available > 0:
            return min(available, default)
    except Exception as e:
        print(f"Warning: failed to get concurrency from stats endpoint: {e}", flush=True)
    return default

def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://127.0.0.1:18080/invoke")
    p.add_argument("--stats-url", default="http://127.0.0.1:18080/stats")
    p.add_argument("--concurrency", type=int, default=4)
    p.add_argument("--alloc-mb", type=int, default=50)
    p.add_argument("--hold-seconds", type=float, default=8.0)
    p.add_argument(
        "--duration",
        type=float,
        default=30.0,
        help="Total seconds to keep firing waves of requests.",
    )
    p.add_argument(
        "--wave-interval",
        type=float,
        default=10.0,
        help="Seconds between consecutive waves of `concurrency` requests. "
        "Should be >= hold-seconds so successive waves do not stack.",
    )
    args = p.parse_args()

    concurrency = get_concurrency(args.stats_url, args.concurrency)

    start = time.monotonic()
    sent = 0
    ok = 0
    fail = 0
    fail_samples: list[str] = []

    while time.monotonic() - start < args.duration:
        threads = []
        results: list[tuple[bool, str]] = []
        results_lock = threading.Lock()

        def worker() -> None:
            r = fire_one(args.url, args.alloc_mb, args.hold_seconds)
            with results_lock:
                results.append(r)

        for _ in range(concurrency):
            t = threading.Thread(target=worker, daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join(timeout=10)

        for success, info in results:
            sent += 1
            if success:
                ok += 1
            else:
                fail += 1
                if len(fail_samples) < 5:
                    fail_samples.append(info)
        elapsed = time.monotonic() - start
        print(
            f"[load t={elapsed:5.1f}s] sent={sent} ok={ok} fail={fail}"
            + (f" sample_fail={fail_samples[-1]}" if fail else ""),
            flush=True,
        )
        time.sleep(args.wave_interval)

    print(
        json.dumps(
            {"sent": sent, "ok": ok, "fail": fail, "fail_samples": fail_samples},
            indent=2,
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
