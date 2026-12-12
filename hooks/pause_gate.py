#!/usr/bin/env python3
"""pause: one plan before the first source-code edit.

A Claude Code PreToolUse hook implementing the PAUSE intervention
(Patel, Tan, Xue, Sun, arXiv:2610.29870). The first time the agent asks to
edit an existing source file in a session, the edit is held back. The hook
writes a condensed copy of the session so far, and asks the agent to hand it
to a separate planner subagent (`pause-planner`). The planner writes one
repair plan. The agent then continues in the same session, with its context
intact, and the edit goes through.

Only one intervention per session. No dependencies. Fails open: if anything
goes wrong, the edit is allowed.

Environment:
  PAUSE_DISABLE=1          turn it off
  PAUSE_MAX_BLOCKS=2       how many times to hold the edit while no plan exists
  PAUSE_EXTENSIONS=.py,.ts only these extensions count as source
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

CODE_EXT = set("""
.py .pyi .js .jsx .mjs .cjs .ts .tsx .go .rs .java .kt .kts .scala .c .h .cc .cpp
.cxx .hpp .hh .m .mm .cs .fs .rb .php .swift .dart .lua .r .jl .ex .exs .erl .hs
.ml .clj .sh .bash .zsh .ps1 .sql .vue .svelte .zig .nim .sol .tf .groovy .pl .pm
""".split())
EDIT_TOOLS = {"Edit", "MultiEdit", "Write", "NotebookEdit"}
STATE_DIR = ".pause"  # not under .claude/: Claude Code protects that folder, so the planner could not write there
CONTEXT_CHARS = 60000
# Harness notes injected into user turns: noise for the planner, and they may hold personal data.
REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)


def _extensions() -> set:
    raw = os.environ.get("PAUSE_EXTENSIONS", "").strip()
    if not raw:
        return CODE_EXT | {".ipynb"}
    return {e if e.startswith(".") else "." + e for e in raw.replace(" ", "").split(",") if e}


def _git_root(cwd: str) -> str | None:
    try:
        out = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None if out.returncode == 0 else None
    except Exception:
        return None


def _tracked(root: str, path: str) -> bool:
    try:
        out = subprocess.run(["git", "-C", root, "ls-files", "--error-unmatch", path],
                             capture_output=True, text=True, timeout=5)
        return out.returncode == 0
    except Exception:
        return False


def is_source_edit(tool: str, tool_input: dict, cwd: str) -> bool:
    """True when this request edits a file that belongs to the source set.

    The source set is fixed before the run: files git already tracks (or, outside
    a git repo, files that already exist), with a source-code extension. New files,
    such as reproduction scripts or scratch tests, never trigger the pause.
    """
    if tool not in EDIT_TOOLS:
        return False
    path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    if not path:
        return False
    if not os.path.isabs(path):
        path = os.path.join(cwd, path)
    path = os.path.realpath(path)
    if os.path.splitext(path)[1].lower() not in _extensions():
        return False
    if (os.sep + ".claude" + os.sep) in path or (os.sep + STATE_DIR + os.sep) in path:
        return False
    root = _git_root(cwd)
    if root:
        if not path.startswith(os.path.realpath(root) + os.sep):
            return False
        return _tracked(root, path)
    return os.path.isfile(path)


# ------------------------------------------------------------ transcript


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    parts = []
    if isinstance(content, list):
        for c in content:
            if not isinstance(c, dict):
                continue
            t = c.get("type")
            if t == "text":
                parts.append(c.get("text", ""))
            elif t == "tool_use":
                inp = json.dumps(c.get("input", {}), ensure_ascii=False)
                parts.append("[tool %s] %s" % (c.get("name", "?"), inp[:1500]))
            elif t == "tool_result":
                parts.append("[result] " + _text_of(c.get("content", ""))[:2500])
    return "\n".join(p for p in parts if p)


def condense(transcript_path: str, limit: int = CONTEXT_CHARS) -> str:
    """Turn a Claude Code JSONL transcript into readable Markdown.

    Keeps the first user message (the task) whole, then as much of the most
    recent history as fits in `limit` characters.
    """
    turns = []
    try:
        with open(transcript_path, encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                msg = rec.get("message") if isinstance(rec.get("message"), dict) else rec
                role = msg.get("role") or rec.get("type")
                if role not in ("user", "assistant"):
                    continue
                text = REMINDER.sub("", _text_of(msg.get("content", ""))).strip()
                if text:
                    turns.append((role, text))
    except OSError:
        return "(transcript not available)"
    if not turns:
        return "(transcript is empty)"
    first = next((t for r, t in turns if r == "user" and not t.startswith("[result]")), turns[0][1])
    head = "## Task (first user message)\n\n" + first.strip() + "\n\n## Work so far\n\n"
    budget = max(2000, limit - len(head))
    body, used = [], 0
    for role, text in reversed(turns[1:]):
        chunk = "**%s:** %s\n\n" % (role, text)
        if used + len(chunk) > budget:
            body.append("_(earlier history omitted)_\n\n")
            break
        body.append(chunk)
        used += len(chunk)
    return head + "".join(reversed(body))


# ------------------------------------------------------------ state


def _state_path(cwd: str, session: str) -> str:
    return os.path.join(cwd, STATE_DIR, session, "state.json")


def _load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    gi = os.path.join(os.path.dirname(os.path.dirname(path)), ".gitignore")
    if not os.path.exists(gi):
        with open(gi, "w") as f:
            f.write("*\n")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


def _deny(reason: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def decide(event: dict) -> dict | None:
    """Return the hook output, or None to let the tool call through."""
    if os.environ.get("PAUSE_DISABLE") == "1":
        return None
    cwd = event.get("cwd") or os.getcwd()
    session = "".join(ch for ch in str(event.get("session_id") or "default") if ch.isalnum() or ch in "-_")[:80]
    tool = event.get("tool_name", "")
    tool_input = event.get("tool_input") or {}
    if not is_source_edit(tool, tool_input, cwd):
        return None

    sp = _state_path(cwd, session)
    st = _load(sp)
    base = os.path.dirname(sp)
    plan = os.path.join(base, "plan.md")
    ctx = os.path.join(base, "context.md")
    rel = lambda p: os.path.relpath(p, cwd)  # noqa: E731

    if st.get("done"):
        return None
    if os.path.isfile(plan) and os.path.getsize(plan) > 40:
        st.update(done=True, planned_at=time.time())
        _save(sp, st)
        return None

    blocks = int(st.get("blocks", 0))
    max_blocks = int(os.environ.get("PAUSE_MAX_BLOCKS", "2"))
    if blocks >= max_blocks:
        st.update(done=True, skipped=True)
        _save(sp, st)
        return None

    if blocks == 0:
        os.makedirs(base, exist_ok=True)
        with open(ctx, "w", encoding="utf-8") as f:
            f.write(condense(event.get("transcript_path", "")))
    st.update(blocks=blocks + 1, first_edit=tool_input.get("file_path") or tool_input.get("notebook_path"))
    _save(sp, st)

    target = rel(os.path.join(cwd, st["first_edit"])) if st.get("first_edit") else "a source file"
    reason = (
        "PAUSE (one-time checkpoint before your first source-code edit). "
        "This edit to %s has not run yet. Before editing, get a repair plan from a "
        "separate planner:\n"
        "1. Launch the `pause:pause-planner` subagent now (Task/Agent tool). The context file is "
        "already written: do not write it yourself. Give the planner these paths: context=%s, plan=%s, "
        "and add, in at most 10 lines, what you found: the root cause you suspect, the files "
        "involved, how you reproduced the problem.\n"
        "2. Read the plan it writes to %s.\n"
        "3. Continue in this session following that plan, then retry the edit. "
        "If the plan disagrees with what you know, say why and use your judgment.\n"
        "This happens once per session."
        % (target, rel(ctx), rel(plan), rel(plan))
    )
    if blocks >= 1:
        reason = ("PAUSE: still no plan at %s. Launch the `pause:pause-planner` subagent "
                  "first (context=%s, plan=%s). The next edit attempt will go through "
                  "without a plan." % (rel(plan), rel(ctx), rel(plan)))
    return _deny(reason)


def main() -> int:
    try:
        event = json.load(sys.stdin)
        out = decide(event)
    except Exception as e:  # never block work because the hook broke
        print("pause: hook error, allowing edit (%s)" % e, file=sys.stderr)
        return 0
    if out:
        print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
