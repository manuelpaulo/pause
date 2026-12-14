# pause

[![ci](https://github.com/manuelpaulo/pause/actions/workflows/ci.yml/badge.svg)](https://github.com/manuelpaulo/pause/actions/workflows/ci.yml)
![zero dependencies](https://img.shields.io/badge/dependencies-0-brightgreen)
![paper](https://img.shields.io/badge/arXiv-2610.29870-b31b1b)
![license](https://img.shields.io/badge/license-MIT-lightgrey)

**One plan before your coding agent's first source-code edit.**

## In plain words

**The problem.** When an AI coding assistant fixes a bug, it first looks
around, then forms a theory and starts changing code. Once it starts, it
tends to stick with that first theory, even when it is wrong.

**Why it matters.** A wrong first theory leads to a fix in the wrong place,
or a change that hides the problem instead of solving it.

**What this repo does.** At the exact moment the assistant is about to make
its first change to the code, it pauses once. A second assistant, with a
fresh mind, reads what was found so far, checks the diagnosis against the
code, and writes one short repair plan. Then the first assistant carries on
with that plan. In the paper, this single pause solved about 17% more tasks.

**What we saw.** In a small test with Claude Haiku as both assistants, the
pause happened, the planner confirmed the diagnosis, named the one line to
change and warned not to touch the test. It cost about one cent. This shows
it working; it is not a measurement of the gain.

**Who it is for.** People who ask Claude Code (or Codex, Cursor and others)
to fix bugs. It adds one extra step per task and nothing more.

## For developers

A Claude Code plugin (and a portable skill for Codex, Cursor, Gemini CLI and
OpenCode) that implements **PAUSE**, from the paper
[*PAUSE: Search-Free Steering of Coding Agents Before Their First Source-Code Edit*](https://arxiv.org/abs/2610.29870)
(Patel, Tan, Xue, Sun, 2026). In the paper, this one intervention raised
SWE-bench Verified resolution by 16.8%.

```
/plugin marketplace add manuelpaulo/pause
/plugin install pause@pause
```

<p align="center"><img src="docs/how-it-works.svg" alt="Timeline: explore, reproduce, then the first edit is held back; a planner subagent writes one plan; the agent continues in the same session" width="760"></p>

## The idea

A coding agent spends the first part of a task exploring: reading files,
running the failing test, forming a theory. Then it starts editing, and from
there it tends to commit to whatever theory it had.

PAUSE puts a single checkpoint at that exact moment. The first time the agent
asks to edit an existing source file, the edit is held back. A separate
planner, with a fresh context, reads the task and everything the agent did
so far, checks the diagnosis against the code, and writes **one** repair plan.
The agent then carries on in the same session, with all its context, and
follows the plan.

No periodic supervision, no restarts, no checkpoint search. One extra
planner call per task.

## What the paper measured

<p align="center"><img src="docs/results.svg" alt="Paper results: +16.8% resolution on SWE-bench Verified with OpenHands, +14.7% on SWE-bench Multilingual with SWE-agent, 35.4% of failed Verified tasks recovered offline" width="760"></p>

These are the authors' numbers, with Qwen3-coder as the Executor and GPT-5.6
Sol as the Planner. **This plugin has not been benchmarked.** Expect a smaller
gain when the Executor is already a frontier model, and the largest gain when
a cheaper Executor is paired with a stronger Planner, which is the setup this
plugin uses by default (the planner runs on Opus).

## How it works in Claude Code

1. A `PreToolUse` hook watches `Edit`, `MultiEdit`, `Write` and `NotebookEdit`.
2. On the first edit to a **source file that already exists** (tracked by git,
   with a code extension), it denies the edit once, writes a condensed copy of
   the session to `.pause/<session>/context.md`, and tells the agent
   to call the `pause-planner` subagent.
3. `pause-planner` (Opus, read-only tools plus one file write) reads the
   context and the code and writes `.pause/<session>/plan.md`.
4. The agent retries the edit, which now goes through, and follows the plan.

Everything else passes untouched: new files (reproduction scripts, scratch
tests), docs, config, and every edit after the first. If the agent ignores the
checkpoint, the edit goes through on the third try, so it can never get stuck.
If the hook itself fails, the edit is allowed. `.pause/` ignores itself
in git. (It is not under `.claude/` because Claude Code protects that
folder, and the planner could not write its plan there.)

## A real run

Claude Code 2.1.339 on 12 December 2026, with Haiku 5.5 as both the agent and
the planner (to keep the test cheap: about $0.01 in all). The task, in a tiny
repo: *"The test in tests/test_stats.py fails. Find the bug and fix it, then
run the test."* The bug: `average()` divides by `len(xs) - 1`.

The agent read the code, ran the test, and tried to edit `src/stats.py`. The
hook held the edit (shortened):

```
PAUSE (one-time checkpoint before your first source-code edit). This edit to
src/stats.py has not run yet. Before editing, get a repair plan from a separate
planner:
1. Launch the `pause:pause-planner` subagent now (Task/Agent tool). The context
   file is already written: do not write it yourself. Give the planner these
   paths: context=.pause/<session>/context.md, plan=.pause/<session>/plan.md ...
```

The agent called `pause:pause-planner`, which read the context and both files
and wrote the plan. Its first lines:

```
# Plan
## Root cause
`average()` in `src/stats.py` divides by `len(xs) - 1` instead of `len(xs)`, so
`average([2, 4, 6])` returns `12 / 2 = 6.0` instead of `4`. The Executor's
diagnosis is correct. I read both files and the traceback matches. Certainty: high.
## Change
1. `src/stats.py`, `average()`: change the return line from
   `return sum(xs) / (len(xs) - 1)` to `return sum(xs) / len(xs)`. ...
## Do not
- Do not edit `tests/test_stats.py`. Its assertion is correct.
```

The retried edit went through, the test printed `ok`, and `git status` showed
only `src/stats.py` changed. A one-line bug gains nothing from a plan; the run
shows the mechanics, not the benefit.

## Install

**Claude Code (hook + planner + skill):**

```
/plugin marketplace add manuelpaulo/pause
/plugin install pause@pause
```

**Codex, Cursor, Gemini CLI, OpenCode and other agents that read `SKILL.md`:**

```bash
npx skills add manuelpaulo/pause
```

Without hooks the agent follows the protocol from the skill itself: write the
context, hand it to a subagent or a fresh session if it can start one, plan,
continue. This relies on the agent following instructions, so it is less
strict than the hook.

## Settings

| Variable | Default | Effect |
|---|---|---|
| `PAUSE_DISABLE` | unset | `1` turns the hook off |
| `PAUSE_MAX_BLOCKS` | `2` | Times the edit is held while no plan exists |
| `PAUSE_EXTENSIONS` | common code extensions | Comma list, e.g. `.py,.ts`, to choose what counts as source |

To use a different planner model, change `model:` in `agents/pause-planner.md`
(`opus`, `sonnet`, `haiku` or `inherit`).

## Differences from the paper

- The paper's Planner reads the full transcript. Here it reads a condensed
  copy (the task in full, then as much recent history as fits in about 60k
  characters) plus the code itself.
- The paper fixes the source set before the run. Here it is the git-tracked
  files with a code extension, which is the closest equivalent a hook can
  check. Outside a git repo, any existing file with a code extension counts.
- The paper inserts the plan through its harness. Here the agent receives it
  as a file, after a denied tool call, and is told to follow it.

## When not to use it

Trivial edits, pure greenfield projects (there is no existing source to edit,
so it never triggers anyway), and sessions where you are steering every edit
yourself. Turn it off for a session with `PAUSE_DISABLE=1`.

## Tests

No dependencies, Python 3.8+:

```bash
python3 -m unittest discover -s tests -v
```

## Credit

The method is from Viral Patel, Boyin Tan, Jason Xue and Youcheng Sun,
[arXiv:2610.29870](https://arxiv.org/abs/2610.29870). This is an independent
implementation, not affiliated with the authors. If you use it in research,
cite their paper.

## License

MIT
