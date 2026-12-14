#!/usr/bin/env python3
"""TEST HARNESS: execute a <...>_TRIPO_TODO.json through a Tripo MCP server,
the way Claude does in a session (tool -> tripo_task_wait -> tripo_download).

Used by tests/smoke_test.sh against the REAL tripo-cli MCP server pointed at
tests/fake_tripo_server.py, so the step names and argument shapes the
scripts print are checked against the real tool schemas.

  TRIPO_API_BASE_URL=http://127.0.0.1:PORT TRIPO_API_KEY=fake \\
    python3 tests/run_tripo_todo.py models/me_TRIPO_TODO.json

It skips tripo_plan and the user's confirmation, so do NOT point it at the
real Tripo API: in real use Claude runs the steps after the user confirms.
Server command: $TRIPO_MCP_CMD (default: npx -y tripo-cli@0.11 mcp --toolset full).
"""

from __future__ import annotations

import json
import os
import re
import select
import shlex
import subprocess
import sys
import time
from pathlib import Path


class MCP:
    def __init__(self, cmd: list[str]):
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.n = 0
        r = self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "figurines-test", "version": "0"}})
        self.server = r.get("serverInfo", {})
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        self.p.stdin.flush()

    def request(self, method, params, timeout=120):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n")
        self.p.stdin.flush()
        t0 = time.time()
        while time.time() - t0 < timeout:
            if select.select([self.p.stdout], [], [], 1)[0]:
                line = self.p.stdout.readline()
                if not line:
                    raise SystemExit("MCP server exited")
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if msg.get("id") == self.n:
                    if "error" in msg:
                        raise SystemExit(f"{method}: {msg['error']}")
                    return msg["result"]
        raise SystemExit(f"{method}: timed out")

    def call(self, tool, args) -> dict:
        r = self.request("tools/call", {"name": tool, "arguments": args})
        text = "".join(c.get("text", "") for c in r.get("content", []) if c.get("type") == "text")
        if r.get("isError"):
            raise SystemExit(f"{tool} {json.dumps(args)} -> ERROR {text}")
        data = r.get("structuredContent")
        if data is None:
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                data = {"text": text}
        return data

    def close(self):
        self.p.kill()


def find(obj, key):
    if isinstance(obj, dict):
        if key in obj and isinstance(obj[key], (str, int)):
            return obj[key]
        for v in obj.values():
            r = find(v, key)
            if r is not None:
                return r
    if isinstance(obj, list):
        for v in obj:
            r = find(v, key)
            if r is not None:
                return r
    return None


def main():
    base = os.environ.get("TRIPO_API_BASE_URL", "")
    if not re.match(r"^http://(127\.0\.0\.1|localhost)(:\d+)?/?$", base):
        raise SystemExit("run_tripo_todo.py is a TEST harness: it skips tripo_plan and the user's confirmation, "
                         "so it only runs against a local fake (TRIPO_API_BASE_URL=http://127.0.0.1:PORT). "
                         "Real Tripo steps are run by Claude through the Tripo MCP.")
    todo = json.loads(Path(sys.argv[1]).read_text())
    cmd = shlex.split(os.environ.get("TRIPO_MCP_CMD", "npx -y tripo-cli@0.11 mcp --toolset full"))
    mcp = MCP(cmd)
    print(f"MCP server: {mcp.server}")
    done: dict[str, str] = {}
    for s in todo["steps"]:
        tj = Path(s["download_to"]) / "task.json"
        if tj.exists():
            done[s["id"]] = json.loads(tj.read_text())["task_id"]
            print(f"[{s['id']}] already downloaded - skip")
            continue
        args = json.loads(re.sub(r"\{([A-Za-z0-9_.-]+)\.task_id\}",
                                 lambda m: done[m.group(1)], json.dumps(s["args"])))
        r = mcp.call(s["tool"], args)
        tid = find(r, "task_id")
        if not tid:
            raise SystemExit(f"{s['tool']}: no task_id in {r}")
        print(f"[{s['id']}] {s['tool']} -> task {tid}")
        for _ in range(60):
            w = mcp.call("tripo_task_wait", {"task_id": tid, "timeout_seconds": 5})
            st = str(find(w, "status")).lower()
            if st == "success":
                break
            if st in ("failed", "banned", "cancelled", "expired"):
                raise SystemExit(f"[{s['id']}] task {tid} {st}: {w}")
        else:
            raise SystemExit(f"[{s['id']}] task {tid} never finished")
        d = mcp.call("tripo_download", {"task_id": tid, "output_dir": s["download_to"]})
        print(f"[{s['id']}] downloaded -> {s['download_to']}  {find(d, 'model') or ''}")
        done[s["id"]] = tid
    mcp.close()


if __name__ == "__main__":
    main()
