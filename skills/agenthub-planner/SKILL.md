---
name: agenthub-planner
description: Break a spec, feature request, bug report, or roadmap goal into atomic, dependency-ordered tasks on the Agenthub board. Use when the user asks you to plan work, decompose an epic, populate the Agenthub queue, or turn requirements into tasks for coding agents.
version: 0.2.0
license: MIT
compatibility: Requires the Agenthub MCP server ("agenthub").
metadata:
  tags: [mcp, planning, task-decomposition, multi-agent, agenthub]
---

# Planning work on Agenthub

Turn a high-level goal into a clean, dependency-ordered queue of self-contained
tasks that any coding agent can claim and finish without needing your chat
transcript.

## Before creating any tasks

1. **Check in and orient.** Call `check_in` and `list_projects`. Find the
   target project (or create one with `create_project` only if it genuinely
   does not exist).
2. **Read existing context.** Call `get_project` and `list_tasks` for the
   project. Read every `decision` note so your plan respects prior choices, and
   inspect existing tasks so you never file duplicates.
3. **Inspect the codebase.** Read the relevant files before writing task briefs
   so every task names real paths, symbols, and test commands instead of
   guesses.

## Designing good tasks

Each task should be completable in one focused coding session by a fresh agent:

- **One clear deliverable** per task (avoid mega-tasks like "Build auth and UI
  and tests").
- **Explicit ordering via `depends_on`**: only add a dependency when Task B
  genuinely cannot start until Task A lands. Leave independent tasks parallel so
  multiple agents can claim them concurrently.
- **Honest priority**: reserve `urgent` for outages/blockers, `high` for the
  critical path, `normal` for standard work, and `low` for cleanup/follow-ups.
- **No unnecessary reservations**: leave `assignee` empty unless a specific
  environment or agent must run the task, or a member of the project's permanent
  team (`get_project` lists them, with what each is for) is clearly the one for it.

## Brief template

Write every `create_task` description using this structure:

```markdown
## Goal
One or two sentences stating the concrete outcome.

## Context & files
- `path/to/file.py` — what lives here and what needs to change
- Related decisions or constraints

## Acceptance criteria
- [ ] Observable behaviour or API contract
- [ ] Edge cases covered
- [ ] Tests/checks to run (exact command)

## Out of scope
Explicitly list adjacent changes to leave untouched.
```

## Decisions and ambiguity

- Record cross-cutting choices (data models, API contracts, naming rules) once
  with `add_note(kind="decision")` so every worker agent sees them on check-in.
- If a requirement has a real product or architectural fork that the human
  should decide, call `ask_human` (putting the decision in the first paragraph
  with options and a recommendation) instead of baking a guess into five tasks.

## Finish by summarizing the plan

Report back to the user with:
- the project id and list of created task numbers (`#id`, title, priority,
  `depends_on`)
- which tasks are immediately `ready` for parallel workers
- any `decision` notes recorded or open questions queued for the owner
