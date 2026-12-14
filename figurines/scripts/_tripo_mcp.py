"""Tripo through the Tripo MCP server - billed to the signed-in Tripo account.

No script in this folder calls Tripo, holds a Tripo key, or spends credits.
Every Tripo operation is a call to the Tripo MCP server (tripo-cli, registered
in the repo's .mcp.json as "tripo"), made by Claude in the session after the
user has confirmed the cost.  The hand-off protocol:

  1. A script that needs a Tripo result looks for the folder `tripo_download`
     writes for it (the model file + task.json).
  2. If the folder is missing, the script raises NeedsTripo.  main() turns
     that into: print the exact MCP calls, write them to <...>_TRIPO_TODO.json
     and .md, and exit 3 (EXIT_NEEDS_TRIPO).  Nothing else has happened.
  3. Claude runs the steps with the Tripo MCP tools:
        tripo_plan (show the cost, wait for "confirm")
        -> <tool>(args)  -> tripo_task_wait until success
        -> tripo_download(task_id, output_dir=<download_to>)
  4. Claude re-runs the same command; the script now finds the downloads and
     carries on.  A step whose <download_to>/task.json exists is done - it is
     never listed again, so a re-run never re-spends.

Placeholders in step args of the form "{<step id>.task_id}" mean "the task_id
returned by that earlier step of the same TODO".

tripo_download names files after the task's output fields (model_url ->
model.<ext>) and writes task.json = {task_id, type, status, input,
output_fields, normalize_scale, credits_consumed, files, ...}.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

EXIT_NEEDS_TRIPO = 3
# H3.5, Tripo's latest H-series model (list price 30-60 credits; up to 2M
# triangles, textures v3.5).  The MCP's own default is P2 (100-130 credits),
# so every generation step passes this explicitly.  v3.1-20260211 was the
# model the original workflow was measured on (--model-version to go back).
MODEL_VERSION = "v3.5-20261108"


# ---------------------------------------------------------------- downloads

def sniff(p: Path) -> str | None:
    """'glb', '3mf', 'zip' or None, from the file's bytes (not its name)."""
    try:
        with open(p, "rb") as f:
            head = f.read(4)
    except OSError:
        return None
    if head == b"glTF":
        return "glb"
    if head[:2] == b"PK" and zipfile.is_zipfile(p):
        try:
            with zipfile.ZipFile(p) as z:
                names = set(z.namelist())
        except zipfile.BadZipFile:
            return None
        return "3mf" if "3D/3dmodel.model" in names else "zip"
    return None


@dataclass
class Download:
    dir: Path
    task: dict
    model: Path

    @property
    def task_id(self) -> str:
        return str(self.task.get("task_id", ""))


def find_download(d: Path, kind: str) -> Download | None:
    """The tripo_download folder `d`, if it holds a successful task.json and a
    model file of `kind` ('glb' or '3mf', checked by content)."""
    tj = d / "task.json"
    if not tj.exists():
        return None
    task = json.loads(tj.read_text())
    status = str(task.get("status", "success")).lower()
    if status != "success":
        raise SystemExit(f"{tj}: task status is {status!r}, not success - delete {d} and redo that step")
    names = [n for n in task.get("files", []) if n not in ("task.json", "preview.png")]
    names += sorted(p.name for p in d.iterdir() if p.name not in names)
    for n in names:
        p = d / n
        if p.is_file() and sniff(p) == kind:
            return Download(d, task, p)
    raise SystemExit(f"{d}: task.json present but no {kind.upper()} model file in it "
                     f"(files: {', '.join(sorted(x.name for x in d.iterdir()))})")


def mentions(task: dict, task_id: str) -> bool | None:
    """Does this task's recorded input reference `task_id`?  (Same-parentage
    check.)  None = cannot tell: task.json recorded no input."""
    inp = task.get("input") or {}
    if not inp or not task_id:
        return None
    return task_id in json.dumps(inp)


# -------------------------------------------------------------------- steps

@dataclass
class Step:
    id: str
    tool: str
    args: dict
    download_to: Path
    note: str = ""

    def as_dict(self) -> dict:
        return {"id": self.id, "tool": self.tool, "args": self.args,
                "download_to": str(self.download_to.resolve()), "note": self.note}


@dataclass
class NeedsTripo(Exception):
    title: str
    steps: list[Step] = field(default_factory=list)

    def __str__(self):
        return f"{self.title}: {len(self.steps)} Tripo MCP step(s) needed"


def abspath(p: Path | str) -> str:
    return str(Path(p).resolve())


def rerun_command() -> str:
    argv = [sys.executable.rsplit("/", 1)[-1]] + [os.path.relpath(sys.argv[0])] + sys.argv[1:]
    return " ".join(shlex.quote(a) for a in argv)


def _md(title: str, steps: list[dict], rerun: str) -> str:
    out = [f"# Tripo MCP steps needed - {title}", "",
           "Run these with the Tripo MCP tools (server `tripo`), in order.",
           "First call `tripo_plan` with these steps, show the user the cost, and wait for",
           "their \"confirm\". Each step: call the tool, then `tripo_task_wait` until",
           "`success`, then `tripo_download` with that task_id and `output_dir` exactly as",
           "given. `{<id>.task_id}` means the task_id that step returned. Skip a step whose",
           "`output_dir/task.json` already exists.", ""]
    for i, s in enumerate(steps, 1):
        out += [f"{i}. **{s['id']}** - `{s['tool']}`", "", "   ```json",
                "   " + json.dumps(s["args"]), "   ```",
                f"   then `tripo_task_wait`, then `tripo_download` -> `{s['download_to']}`"]
        if s.get("note"):
            out.append(f"   ({s['note']})")
        out.append("")
    out += ["Then re-run:", "", "```", rerun, "```", ""]
    return "\n".join(out)


def handoff(needs: list[NeedsTripo], todo_base: Path) -> int:
    """Print + write the pending steps; return EXIT_NEEDS_TRIPO."""
    steps = [s.as_dict() for n in needs for s in n.steps]
    title = "; ".join(n.title for n in needs)
    rerun = rerun_command()
    todo_base.parent.mkdir(parents=True, exist_ok=True)
    js = todo_base.with_name(todo_base.name + "_TRIPO_TODO.json")
    md = todo_base.with_name(todo_base.name + "_TRIPO_TODO.md")
    js.write_text(json.dumps({"title": title, "rerun": rerun, "cwd": os.getcwd(), "steps": steps}, indent=2) + "\n")
    md.write_text(_md(title, steps, rerun))
    print()
    print("=" * 72)
    print(f"NEEDS TRIPO (exit {EXIT_NEEDS_TRIPO}): {title}")
    print("Nothing was spent.  Run these with the Tripo MCP tools - tripo_plan first,")
    print("user confirms, then each: tool -> tripo_task_wait -> tripo_download(output_dir):")
    for i, s in enumerate(steps, 1):
        print(f"  {i}. [{s['id']}] {s['tool']} {json.dumps(s['args'])}")
        print(f"       -> tripo_download output_dir={s['download_to']}")
        if s.get("note"):
            print(f"       ({s['note']})")
    print(f"then re-run:  {rerun}")
    print(f"(also written to {md})")
    print("=" * 72)
    return EXIT_NEEDS_TRIPO


def clear_todo(todo_base: Path):
    """Remove a TODO left by an earlier run once its steps are all downloaded."""
    for suf in ("_TRIPO_TODO.json", "_TRIPO_TODO.md"):
        f = todo_base.with_name(todo_base.name + suf)
        if f.exists():
            f.unlink()


def record(store: Path, key: str, dl: Download):
    """Keep <stem>_tasks.json as a history of which Tripo task made which file."""
    data = json.loads(store.read_text()) if store.exists() else {}
    entry = {"task_id": dl.task_id, "type": dl.task.get("type"),
             "credits_consumed": dl.task.get("credits_consumed"), "download": str(dl.dir)}
    if data.get(key) != entry:
        data[key] = entry
        tmp = store.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n")
        tmp.replace(store)
