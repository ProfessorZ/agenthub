"""Sample workspace data for ``agenthub demo``."""

import sqlite3
from datetime import datetime, timedelta

from agenthub.models import AgentKind, NoteKind, Priority, QuestionKind
from agenthub.store import agent_tokens, agents, comms, notes, projects, tasks


def seed_demo(
    conn: sqlite3.Connection,
    *,
    owner: str,
    now: datetime,
    lease: timedelta,
) -> None:
    """Populate an empty board with realistic projects, tasks, questions and notes.

    Args:
        conn: Migrated SQLite connection to a fresh demo database.
        owner: Human owner name from settings.
        now: Current UTC timestamp used to anchor relative times and leases.
        lease: Task claim lease duration.
    """
    def t(minutes_ago: int) -> datetime:
        return now - timedelta(minutes=minutes_ago)

    claude = "claude-code@laptop"
    codex = "codex@ci-runner"
    cursor = "cursor@macbook"

    # The web API marks the owner as human on every write; seeding bypasses it.
    agents.touch(conn, owner, t(240), kind=AgentKind.HUMAN)

    agent_tokens.issue(conn, claude, now=t(180))
    agent_tokens.issue(conn, codex, now=t(120))

    payments = projects.create_project(
        conn,
        name="Payments API",
        description="Checkout, webhook delivery and ledger service powering billing.",
        repo_url="https://github.com/acme/payments-api",
        actor=owner,
        now=t(240),
    )
    dashboard = projects.create_project(
        conn,
        name="Web Dashboard",
        description="Customer billing portal and invoice export UI.",
        repo_url="https://github.com/acme/web-dashboard",
        actor=owner,
        now=t(200),
    )

    notes.add_note(
        conn,
        project_id=payments.id,
        title="Idempotency keys are required on every write route",
        body=(
            "All `POST` and `PATCH` checkout endpoints must accept `Idempotency-Key` and "
            "store the response hash for 24h so retries never double-charge.\n\n"
            "Do not bypass this in webhook replay helpers."
        ),
        kind=NoteKind.DECISION,
        author=owner,
        now=t(220),
    )
    notes.add_note(
        conn,
        project_id=payments.id,
        title="Local test suite & fixture database",
        body=(
            "Run `uv run pytest -q` before finishing a task. "
            "Tests spin up an in-memory SQLite DB."
        ),
        kind=NoteKind.NOTE,
        author=claude,
        now=t(95),
    )
    notes.add_note(
        conn,
        project_id=dashboard.id,
        title="No runtime CSS-in-JS dependencies",
        body="Use plain CSS custom properties in `src/styles.css` to keep bundle size under 40 kB.",
        kind=NoteKind.DECISION,
        author=owner,
        now=t(190),
    )

    # Task #1: completed with a clean Markdown handoff and PR link.
    done_task = tasks.create_task(
        conn,
        project_id=payments.id,
        title="Verify Stripe webhook signatures with constant-time compare",
        description=(
            "Reject unsigned or stale (>5 min) Stripe webhook payloads before parsing JSON.\n\n"
            "- Files: `src/payments/webhooks.py`, `tests/test_webhooks.py`\n"
            "- Acceptance: unit tests cover missing header, bad signature, and replay timestamp."
        ),
        priority=Priority.HIGH,
        actor=owner,
        now=t(150),
    )
    tasks.claim_task(conn, agent=claude, now=t(140), lease=lease, task_id=done_task.id)
    tasks.complete_task(
        conn,
        task_id=done_task.id,
        actor=claude,
        handoff=(
            "Implemented HMAC-SHA256 verification with `hmac.compare_digest` and a 300s "
            "timestamp tolerance in `src/payments/webhooks.py`.\n\n"
            "- **Verified**: `uv run pytest tests/test_webhooks.py` (14 passed) and `mypy`.\n"
            "- **Not verified**: live Stripe CLI forwarding (no test secret in this environment)."
        ),
        branch="feat/stripe-webhook-sig",
        pr_url="https://github.com/acme/payments-api/pull/42",
        commit_sha="a84f2c91d0e3",
        now=t(65),
    )

    # Task #2: actively in progress with a live lease bar.
    running_task = tasks.create_task(
        conn,
        project_id=payments.id,
        title="Add exponential backoff to outbound webhook retries",
        description=(
            "Retry failed 5xx / timeout deliveries up to 5 times with jittered backoff.\n\n"
            "- Persist `next_attempt_at` and `attempt_count` on `deliveries`.\n"
            "- Stop retrying on 4xx responses other than 429."
        ),
        priority=Priority.HIGH,
        actor=owner,
        now=t(80),
    )
    tasks.claim_task(conn, agent=codex, now=t(9), lease=lease, task_id=running_task.id)

    # Task #3: parked waiting on an owner approval in "Needs you".
    blocked_task = tasks.create_task(
        conn,
        project_id=payments.id,
        title="Migrate invoice amounts from float dollars to integer cents",
        description=(
            "Replace `REAL` amount columns with `INTEGER` cents across invoices and line items "
            "to eliminate rounding drift in tax calculation."
        ),
        priority=Priority.URGENT,
        actor=owner,
        now=t(60),
    )
    tasks.claim_task(conn, agent=claude, now=t(40), lease=lease, task_id=blocked_task.id)
    comms.ask_question(
        conn,
        project_id=payments.id,
        task_id=blocked_task.id,
        asked_by=claude,
        kind=QuestionKind.APPROVAL,
        blocking=True,
        body=(
            "Approve an in-place SQLite table rebuild for `invoices` (keeps existing invoice IDs "
            "and takes ~2s write lock), or prefer a shadow column rollout?\n\n"
            "Options:\n"
            "- **Option A (Recommended)**: Single migration rebuilding `invoices` with "
            "`amount_cents INTEGER` and a pre-migration backup snapshot.\n"
            "- **Option B**: Dual-write `amount` + `amount_cents` across two releases.\n\n"
            "All 18 existing unit tests pass locally on Option A."
        ),
        now=t(14),
    )

    # Task #4: ready high-priority task in the queue.
    tasks.create_task(
        conn,
        project_id=payments.id,
        title="Add concurrent checkout test for duplicate Idempotency-Key",
        description=(
            "Fire 10 parallel requests with the same `Idempotency-Key` and assert exactly one "
            "charge row is created while every caller receives the same 201 payload."
        ),
        priority=Priority.HIGH,
        actor=claude,
        now=t(30),
    )

    # Task #5: held until task #2 completes.
    tasks.create_task(
        conn,
        project_id=payments.id,
        title="Expose webhook retry counters on /metrics",
        description=(
            "Export `webhook_deliveries_total{status}` and `webhook_retry_queue_depth` "
            "once the retry table lands."
        ),
        priority=Priority.NORMAL,
        depends_on=[running_task.id],
        actor=owner,
        now=t(25),
    )

    # Task #6: dashboard task reserved for cursor@macbook.
    export_task = tasks.create_task(
        conn,
        project_id=dashboard.id,
        title="Add CSV export to the billing ledger table",
        description=(
            "Download the currently filtered ledger rows as RFC 4180 CSV with UTF-8 BOM "
            "for Excel compatibility."
        ),
        priority=Priority.NORMAL,
        assignee=cursor,
        actor=owner,
        now=t(50),
    )
    comms.ask_question(
        conn,
        project_id=dashboard.id,
        task_id=export_task.id,
        asked_by=cursor,
        kind=QuestionKind.QUESTION,
        blocking=False,
        body=(
            "Should CSV invoice timestamps export in UTC ISO-8601 or the viewer's local "
            "timezone?\n\n"
            "Recommendation: UTC ISO-8601 (`2026-01-15T14:30:00Z`) so finance exports match "
            "Stripe settlements regardless of who downloads them."
        ),
        now=t(6),
    )

    # Agent coordination messages.
    comms.send_message(
        conn,
        sender=codex,
        recipient=claude,
        project_id=payments.id,
        task_id=running_task.id,
        body=(
            "Heads up: I am adding `deliveries.attempt_count` in migration 004. "
            "Hold off on editing `migrations.py` until #2 merges."
        ),
        now=t(7),
    )
    comms.send_message(
        conn,
        sender=claude,
        recipient=codex,
        project_id=payments.id,
        body="Got it — I am waiting on owner approval for #3 before touching migrations.",
        now=t(4),
    )

    # Refresh presence timestamps so online/offline states look realistic.
    agents.touch(
        conn,
        claude,
        t(1),
        kind=AgentKind.CLAUDE,
        description="payments-api checkout & migrations",
        project_id=payments.id,
    )
    agents.touch(
        conn,
        codex,
        t(2),
        kind=AgentKind.CODEX,
        description="outbound webhook retries",
        project_id=payments.id,
    )
    agents.touch(
        conn,
        cursor,
        t(18),
        kind=AgentKind.CURSOR,
        description="billing dashboard UI",
        project_id=dashboard.id,
    )
