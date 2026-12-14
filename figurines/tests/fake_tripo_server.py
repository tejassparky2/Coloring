#!/usr/bin/env python3
"""A local stand-in for the Tripo v3 API, so the REAL Tripo MCP server
(tripo-cli) can be exercised offline: tests/smoke_test.sh points tripo-cli at
it and tests/run_tripo_todo.py drives the MCP the way Claude does.

  python3 tests/fake_tripo_server.py --port 8765 --fixtures <dir with synth_textured.glb, synth_geometry.3mf>
  TRIPO_API_BASE_URL=http://127.0.0.1:8765 TRIPO_API_KEY=fake TRIPO_HOME=<tmp> npx -y tripo-cli@0.11 mcp --toolset full

Endpoints (shapes follow developers.tripo3d.ai):
  POST /v3/files                      multipart `file` -> {file_token}
  POST /v3/generation/image-to-model  -> task; output = fixtures/synth_textured.glb
  POST /v3/models/convert             -> task; output = fixtures/synth_geometry.3mf
  POST /v3/mesh/segment               -> task; splits the uploaded GLB into
                                         height bands (lossless partition,
                                         boundary vertices duplicated), parts
                                         renormalised into a unit box, nodes
                                         named tripo_part_N; returns
                                         normalize_scale/normalize_translation
                                         unless FAKE_TRIPO_NO_NORMALIZE=1
  POST /v3/mesh/complete              -> task; quick_cap = fan-fill every
                                         boundary loop of every part
  GET  /v3/tasks/{id}                 queued -> running -> success over polls
  GET  /dl/{file}                     downloads

NOT a model of Tripo's quality - only of its interface and data shapes.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import threading
import uuid
from email.parser import BytesParser
from email.policy import default as email_policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import trimesh

STATE = {"tasks": {}, "files": {}, "dir": None, "fixtures": None, "port": 0, "created": 0}
LOCK = threading.Lock()


def _scene_parts(glb: Path):
    sc = trimesh.load(str(glb), process=False)
    if isinstance(sc, trimesh.Trimesh):
        return [("part", sc)]
    out = []
    for node in sc.graph.nodes_geometry:
        T, g = sc.graph[node]
        m = sc.geometry[g].copy()
        m.apply_transform(T)
        out.append((str(node), m))
    return out


def segment(src: Path, dst: Path, granularity: str, with_norm: bool) -> dict:
    m = trimesh.load(str(src), force="mesh", process=False)
    V, F = np.asarray(m.vertices), np.asarray(m.faces)
    up = V[:, 1]  # uploaded as glTF Y-up
    cut = {"simple": [0.0, 0.62, 1.0], "balanced": [0.0, 0.33, 0.62, 1.0],
           "detailed": [0.0, 0.07, 0.33, 0.47, 0.62, 1.0]}[granularity]
    lo, hi = up.min(), up.max()
    cz = (up[F].mean(1) - lo) / (hi - lo)
    band = np.clip(np.searchsorted(cut, cz, side="right") - 1, 0, len(cut) - 2)
    # global normalisation into a unit box (like Tripo)
    s = 1.0 / (V.max(0) - V.min(0)).max()
    t = -(V.min(0) + V.max(0)) / 2 * s
    sc = trimesh.Scene()
    sizes = sorted(((int((band == b).sum()), b) for b in np.unique(band)), reverse=True)
    for i, (_, b) in enumerate(sizes):
        sel = F[band == b]
        used, inv = np.unique(sel, return_inverse=True)
        pv = V[used] * s + t
        sc.add_geometry(trimesh.Trimesh(pv, inv.reshape(-1, 3), process=False),
                        node_name=f"tripo_part_{i}", geom_name=f"tripo_part_{i}")
    sc.export(dst)
    return {"normalize_scale": s, "normalize_translation": t.tolist()} if with_norm else {}


def quick_cap(src: Path, dst: Path):
    sc = trimesh.Scene()
    for name, m in _scene_parts(src):
        V, F = np.asarray(m.vertices), np.asarray(m.faces)
        e = F[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
        key = np.sort(e, axis=1)
        _, inv, cnt = np.unique(key, axis=0, return_inverse=True, return_counts=True)
        bnd = e[cnt[inv.ravel()] == 1]  # directed boundary edges
        nxt = {int(a): int(b) for a, b in bnd}
        newV, newF = list(V), list(F)
        seen = set()
        for start in list(nxt):
            if start in seen:
                continue
            loop, v = [], start
            while v not in seen and v in nxt:
                seen.add(v)
                loop.append(v)
                v = nxt[v]
            if len(loop) < 3:
                continue
            c = len(newV)
            newV.append(V[loop].mean(0))
            for a, b in zip(loop, loop[1:] + loop[:1]):
                newF.append([b, a, c])  # reversed: caps face outward
        sc.add_geometry(trimesh.Trimesh(np.array(newV), np.array(newF), process=False),
                        node_name=name, geom_name=name)
    sc.export(dst)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, body):
        b = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _task(self, kind, out_file, extra=None, body=None):
        tid = str(uuid.uuid4())
        with LOCK:
            STATE["created"] += 1
            STATE["tasks"][tid] = {"type": kind, "polls": 0, "file": out_file, "extra": extra or {},
                                   "input": body or {}}
        self._json(200, {"code": 0, "data": {"task_id": tid}})

    def do_POST(self):
        if self.headers.get("Authorization", "") != "Bearer fake":
            return self._json(401, {"code": 1002, "message": "auth"})
        d = STATE["dir"]
        if self.path == "/v3/files":
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            msg = BytesParser(policy=email_policy).parsebytes(
                b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + raw)
            item = next(pt for pt in msg.iter_parts() if pt.get_param("name", header="content-disposition") == "file")
            tok = f"file_{uuid.uuid4()}"
            p = d / f"{tok}{Path(item.get_filename()).suffix}"
            p.write_bytes(item.get_payload(decode=True))
            STATE["files"][tok] = p
            return self._json(200, {"code": 0, "data": {"file_token": tok}})
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        fx = STATE["fixtures"]
        if self.path == "/v3/generation/image-to-model":
            if body.get("input") not in STATE["files"] or "model" not in body:
                return self._json(400, {"code": 1004, "message": "bad input/model"})
            out = d / f"{uuid.uuid4()}.glb"
            shutil.copy(fx / "synth_textured.glb", out)
            return self._task("image_to_model", out, body=body)
        if self.path == "/v3/models/convert":
            fmt = str(body.get("format", "")).upper()
            if fmt not in {"GLTF", "FBX", "USDZ", "OBJ", "STL", "3MF"}:
                return self._json(400, {"code": 1004, "message": f"bad format {fmt}"})
            if body.get("input") not in STATE["tasks"]:
                return self._json(400, {"code": 2006, "message": "bad input task"})
            out = d / f"{uuid.uuid4()}.3mf"
            shutil.copy(fx / "synth_geometry.3mf", out)
            return self._task("convert_model", out, body=body)
        if self.path == "/v3/mesh/segment":
            src = STATE["files"].get(body.get("input"))
            if src is None:
                return self._json(400, {"code": 1004, "message": "input must be a file_token here"})
            out = d / f"{uuid.uuid4()}_seg.glb"
            extra = segment(src, out, body.get("segmentation_granularity", "balanced"),
                            os.environ.get("FAKE_TRIPO_NO_NORMALIZE") != "1")
            return self._task("mesh_segmentation", out, extra, body)
        if self.path == "/v3/mesh/complete":
            t = STATE["tasks"].get(body.get("input"))
            if not t or t["type"] != "mesh_segmentation":
                return self._json(400, {"code": 1004, "message": "input must be a mesh/segment task_id"})
            if body.get("completion_mode") != "quick_cap":
                return self._json(400, {"code": 1004, "message": "this fake only does quick_cap"})
            out = d / f"{uuid.uuid4()}_cap.glb"
            quick_cap(t["file"], out)
            return self._task("mesh_completion", out, body=body)
        self._json(404, {"code": 1004, "message": f"no route {self.path}"})

    def do_GET(self):
        if self.path.startswith("/dl/"):
            p = STATE["dir"] / self.path[4:]
            b = p.read_bytes()
            self.send_response(200)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
            return
        if self.path.startswith("/v3/tasks/"):
            tid = self.path.split("?", 1)[0].rsplit("/", 1)[-1]
            t = STATE["tasks"].get(tid)
            if not t:
                return self._json(404, {"code": 1004, "message": "no task"})
            t["polls"] += 1
            st = ["queued", "running", "success"][min(t["polls"] - 1, 2)]
            data = {"task_id": tid, "type": t["type"], "status": st, "progress": 100 if st == "success" else 40,
                    "input": t["input"]}
            if st == "success":
                data["output"] = {"model_url": f"http://127.0.0.1:{STATE['port']}/dl/{t['file'].name}", **t["extra"]}
                data["credits_consumed"] = 0.0
                data["files_expired"] = False
            return self._json(200, {"code": 0, "data": data})
        self._json(404, {"code": 1004, "message": "no route"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--fixtures", required=True)
    ap.add_argument("--workdir", default=None)
    a = ap.parse_args()
    STATE["fixtures"] = Path(a.fixtures)
    STATE["dir"] = Path(a.workdir or Path(a.fixtures) / "fake_tripo_store")
    STATE["dir"].mkdir(parents=True, exist_ok=True)
    STATE["port"] = a.port
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    print(f"fake tripo on http://127.0.0.1:{a.port}/v3", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
