"""Tripo3D API client (v3) with on-disk task-id persistence.

Tripo's v2 OpenAPI (https://api.tripo3d.ai/v2/openapi, `POST /task` with a
`type` field) was scheduled to shut down on 2026-10-31.  This client speaks v3:

  base      https://openapi.tripo3d.ai/v3      (override: TRIPO_API_BASE)
  auth      Authorization: Bearer $TRIPO_API_KEY
  upload    POST /files (multipart `file`)         -> data.file_token
            POST /files/presign {format} + PUT     (large files)
  create    POST /generation/image-to-model, /models/convert,
                 /mesh/segment, /mesh/complete    -> data.task_id
            inputs go in one string field `input` (task_id | file_token | URL)
  query     GET  /tasks/{task_id}  -> data.status, progress, output.model_url,
                                      credits_consumed, files_expired

THE rule (WORKFLOW.md 4.2): every task id is written to disk BEFORE polling
starts and is reused on a re-run.  Tripo cannot list tasks, so an id that never
reached disk is a paid-for orphan.  A killed terminal costs nothing: re-run the
same command and it resumes polling the task you already paid for.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import requests

DEFAULT_BASE = "https://openapi.tripo3d.ai/v3"
MODEL_VERSION = "v3.1-20260211"

SUCCESS = {"success"}
# v3 reports internal banned/expired as `failed`; keep the v2 names terminal too.
# `expired` is easy to miss: it reports progress=100 with empty output.
TERMINAL_FAIL = {"failed", "failure", "cancelled", "banned", "expired"}
UNKNOWN_GRACE_S = 600  # `unknown`: keep polling this long, then give up


class TripoError(RuntimeError):
    pass


def log(*a):
    print(*a, flush=True)


class Tripo:
    def __init__(self, api_key: str | None = None, base: str | None = None, timeout: int = 120):
        self.key = api_key or os.environ["TRIPO_API_KEY"]  # KeyError if unset, by design
        self.base = (base or os.environ.get("TRIPO_API_BASE") or DEFAULT_BASE).rstrip("/")
        self.timeout = timeout
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {self.key}"

    # ---------------------------------------------------------------- http
    def _call(self, method: str, path: str, idempotent: bool = True, **kw) -> dict:
        """idempotent=False (task creation): never retry once the request may
        have reached the server - a retry could pay for a second task."""
        url = f"{self.base}{path}"
        for attempt in range(8):
            try:
                r = self.s.request(method, url, timeout=self.timeout, **kw)
            except requests.ConnectionError as e:
                # only a failed CONNECT is provably unsent; an aborted
                # connection may have delivered the create already
                if not idempotent and not isinstance(e, requests.ConnectTimeout):
                    raise TripoError(
                        f"{method} {path}: {e}. The task MAY have been created and charged - "
                        "check the Tripo console before re-running."
                    ) from e
                if attempt == 7:
                    raise TripoError(f"{method} {path}: {e}") from e
                time.sleep(min(60, 2**attempt))
                continue
            except requests.RequestException as e:
                if not idempotent:
                    raise TripoError(
                        f"{method} {path}: {e}. The task MAY have been created and charged - "
                        "check the Tripo console before re-running."
                    ) from e
                if attempt == 7:
                    raise TripoError(f"{method} {path}: {e}") from e
                time.sleep(min(60, 2**attempt))
                continue
            if r.status_code >= 500 and not idempotent:
                raise TripoError(
                    f"{method} {path}: HTTP {r.status_code}. The task MAY have been created - "
                    "check the Tripo console before re-running."
                )
            if r.status_code == 429 or r.status_code >= 500:
                wait = float(r.headers.get("Retry-After") or min(60, 2**attempt))
                log(f"  tripo {method} {path}: HTTP {r.status_code}, retrying in {wait:.0f}s")
                time.sleep(wait)
                continue
            try:
                body = r.json()
            except ValueError:
                raise TripoError(f"{method} {path}: HTTP {r.status_code}: {r.text[:300]}")
            if r.status_code >= 400 or body.get("code", 0) != 0:
                raise TripoError(
                    f"{method} {path}: HTTP {r.status_code} code={body.get('code')} "
                    f"{body.get('message', '')} {body.get('suggestion', '')}".strip()
                )
            return body.get("data", {})
        raise TripoError(f"{method} {path}: gave up after retries")

    # -------------------------------------------------------------- upload
    def upload(self, path) -> str:
        path = Path(path)
        size = path.stat().st_size
        if size > 60 * 1024 * 1024:
            fmt = path.suffix.lstrip(".").lower()
            d = self._call("POST", "/files/presign", json={"format": fmt})
            put_url = d.get("presigned_url") or d.get("upload_url")
            with open(path, "rb") as f:
                r = requests.put(put_url, data=f, timeout=600)
            if r.status_code >= 400:
                raise TripoError(f"presigned PUT failed: HTTP {r.status_code} {r.text[:200]}")
            return d["file_token"]
        with open(path, "rb") as f:
            d = self._call("POST", "/files", files={"file": (path.name, f)})
        return d["file_token"]

    # --------------------------------------------------------------- tasks
    def create(self, endpoint: str, body: dict) -> str:
        d = self._call("POST", endpoint, idempotent=False, json=body)
        return d["task_id"]

    def get(self, task_id: str) -> dict:
        return self._call("GET", f"/tasks/{task_id}")

    def wait(self, task_id: str, label: str = "", timeout: float = 3600, poll: float = 5.0) -> dict:
        """Poll until success; raise on a terminal failure.  Task timeout is an
        hour: a two-figure sculpture legitimately runs past 15 minutes."""
        t0 = time.time()
        last = None
        unknown_since = None
        while True:
            d = self.get(task_id)
            st = str(d.get("status", "")).lower()
            prog = d.get("progress")
            if (st, prog) != last:
                log(f"  {label or task_id}: {st} {prog if prog is not None else ''}")
                last = (st, prog)
            if st in SUCCESS:
                if d.get("files_expired"):
                    raise TripoError(
                        f"task {task_id} succeeded but its files have expired (7-day retention). "
                        "Remove its id from the *_tasks.json to re-run it (this spends credits again)."
                    )
                if not model_url(d):
                    raise TripoError(f"task {task_id}: status success but no output model (treat as expired)")
                return d
            if st in TERMINAL_FAIL:
                raise TripoError(
                    f"task {task_id} ended '{st}' (error_code={d.get('error_code')} "
                    f"{d.get('error_message', '')}). Remove its id from the *_tasks.json to retry."
                )
            if st == "unknown":
                unknown_since = unknown_since or time.time()
                if time.time() - unknown_since > UNKNOWN_GRACE_S:
                    raise TripoError(f"task {task_id} stuck in 'unknown' for {UNKNOWN_GRACE_S}s")
            else:
                unknown_since = None
            if time.time() - t0 > timeout:
                raise TripoError(f"task {task_id} still '{st}' after {timeout:.0f}s; re-run to resume polling")
            time.sleep(poll)

    def download(self, url: str, dest) -> Path:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        with requests.get(url, stream=True, timeout=600) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
        tmp.replace(dest)
        return dest


def model_url(task: dict) -> str | None:
    out = task.get("output") or {}
    # v3: model_url; v2 legacy names kept for safety
    return out.get("model_url") or out.get("pbr_model") or out.get("model") or out.get("base_model")


class TaskStore:
    """<dir>/<stem>_tasks.json - task ids, written atomically, before polling."""

    def __init__(self, path):
        self.path = Path(path)
        self.data = json.loads(self.path.read_text()) if self.path.exists() else {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value):
        self.data[key] = value
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2))
        os.replace(tmp, self.path)


def run_task(tripo: Tripo, store: TaskStore, key: str, endpoint: str, body: dict, label: str = "") -> dict:
    """Create (or resume) a task and wait for it.  The id hits disk first."""
    tid = store.get(key)
    if tid:
        log(f"  {label or key}: resuming task {tid} from {store.path.name}")
    else:
        tid = tripo.create(endpoint, body)
        store.set(key, tid)  # BEFORE polling - see module docstring
        log(f"  {label or key}: created task {tid} (saved to {store.path.name})")
    d = tripo.wait(tid, label=label or key)
    cost = d.get("credits_consumed", d.get("consumed_credit"))
    if cost is not None:
        log(f"  {label or key}: credits consumed {cost}")
    return d


def fetch_output(tripo: Tripo, task: dict, dest) -> Path:
    url = model_url(task)
    if not url:
        raise TripoError(f"task {task.get('task_id')}: no output model url")
    return tripo.download(url, dest)


def image_format(path) -> str:
    return Path(path).suffix.lstrip(".").lower().replace("jpeg", "jpg")


if __name__ == "__main__":  # tiny smoke check: python3 scripts/_tripo.py <task_id>
    t = Tripo()
    print(json.dumps(t.get(sys.argv[1]), indent=2))
