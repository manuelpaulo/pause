---
name: pause
description: Get one repair plan from a separate planner right before the first edit to an existing source file in a task. Use when fixing a bug, resolving an issue or changing behaviour in an existing codebase, once you have explored and are about to make your first source-code edit. Based on PAUSE (arXiv:2610.29870).
---

# pause

Coding agents do their best thinking after they have explored a codebase and
just before they start editing. PAUSE turns that moment into a checkpoint: a
separate planner reads what you found and writes one repair plan, and you
continue with it. In the paper this raised SWE-bench resolution by 14.7-16.8%
at a fraction of the cost of periodic supervision.

**In Claude Code with the `pause` plugin installed, do not follow these
steps.** Make your edit as usual: the hook holds it, writes the context for
you, and tells you which subagent to call. Everywhere else, follow the steps
below yourself.

## When

Once per task, right before your **first edit to a file that already existed
in the repository** with a source-code extension.

Not for: new files (reproduction scripts, scratch tests), docs and config,
one-line typo fixes the user dictated, or tasks with no code changes.

## Steps

1. **Stop before the edit.** Do not make it yet.
2. **Write the context** to `.pause/context.md` (create the folder and
   a `.gitignore` containing `*` inside `.pause/`):
   - the task, quoted exactly as the user gave it
   - what you did: files read, commands run, the key output (failing test,
     traceback, reproduction result)
   - your suspected root cause and the edit you were about to make
3. **Get the plan from a fresh planner.**
   - If you can start a subagent (Task tool, `codex exec`, a second session),
     give it `context.md`, the instructions in `planner.md` next to this
     file, and the output path `.pause/plan.md`. Prefer your strongest
     available model for the planner.
   - If you cannot, do it yourself as a separate pass: re-read only
     `context.md` and the relevant files as if you were a reviewer who has
     not seen your reasoning, check the root cause against the code, and
     write the plan in the format from `planner.md`.
4. **Continue with the plan** in the same session. Make the edit, run the
   verification commands from the plan. If the plan contradicts something you
   know for certain, say what and why, and use your judgment.

Do this once. Do not re-plan before later edits in the same task.
