---
name: agenthub-reviewer
description: Review completed Agenthub tasks, handoffs, branches, and PRs against acceptance criteria, queue concrete follow-up tasks for defects or unverified gaps, and produce a concise owner standup digest. Use when asked to review finished agent work, triage the Agenthub board, or prepare a standup summary.
version: 0.2.0
license: MIT
compatibility: Requires the Agenthub MCP server ("agenthub").
metadata:
  tags: [mcp, code-review, qa, standup, triage, agenthub]
---

# Reviewing work & triaging Agenthub

Verify that finished agent work actually satisfies its brief, surface hidden
gaps early, and give the human owner a clear view of board health.

## Reviewing finished tasks

1. **Check in & gather candidates.** Call `check_in`, then `list_tasks` with
   `status=["done"]` (filtered to `project_id` if given).
2. **Inspect each task in full.** Call `get_task` and compare:
   - The original brief & acceptance criteria
   - Any owner answers in the task's `questions`
   - The worker's `handoff` (pay special attention to anything marked *not
     verified*)
   - Linked `branch`, `commit_sha`, or `pr_url`
3. **Verify locally when code is available.** Inspect the diff and run the
   project's test, lint, and typecheck suite rather than trusting the handoff
   prose alone.
4. **Act on findings.**
   - **Defect or missing requirement**: file a focused follow-up with
     `create_task` referencing the original `#task_id`, exact reproduction or
     missing criterion, and relevant file paths.
   - **Recurring pattern or pitfall**: capture it once with `add_note` so
     future workers avoid the same mistake.
   - **Clarification needed from the owner**: call `ask_human(blocking=False)`
     with the concrete question and options.
   - **Verified clean**: leave a brief confirmation comment with `send_message`
     on the task (`task_id=...`).

## Preparing an owner standup / triage digest

When asked for a board summary or standup:

1. Call `list_projects`, `list_tasks`, and `get_activity` (plus `get_project`
   for active projects).
2. Present four short, actionable sections:
   - **Needs your decision**: open questions and approval requests (with task
     numbers and how long they have waited).
   - **In progress**: claimed tasks, which agent holds them, and any lease
     getting close to expiry.
   - **Completed recently**: concise highlights from recent handoffs and PR
     links, flagging anything marked unverified.
   - **Queue & blockers**: top ready tasks and any dependency chains waiting on
     one bottleneck task.
