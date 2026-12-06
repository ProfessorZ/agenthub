"""Outgoing webhook notifications for board events.

Deliveries happen off the request path so a slow or unreachable receiver never
stalls an agent tool call or web-board write. Payloads carry structured fields
alongside ``text`` (Slack) and ``content`` (Discord) so common webhook targets
work without glue code.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import threading
import urllib.request
from collections.abc import Callable, Sequence
from datetime import datetime
from urllib.parse import urlparse

from agenthub import db
from agenthub.config import DEFAULT_WEBHOOK_EVENTS, Settings
from agenthub.models import Question, QuestionKind, Task

logger = logging.getLogger("agenthub.webhooks")

SUPPORTED_EVENTS = frozenset(
    {"question.asked", "question.answered", "task.completed", "lease.expired"}
)
_PREVIEW_LIMIT = 140

WebhookSender = Callable[[str, bytes, dict[str, str], float], None]


def _preview(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= _PREVIEW_LIMIT else f"{flat[: _PREVIEW_LIMIT - 1]}…"


def validate_webhook_url(url: str) -> str:
    """Verify that a configured webhook destination uses http or https.

    Args:
        url: Candidate destination URL.

    Returns:
        The trimmed URL.

    Raises:
        ValueError: If the URL is missing a host or uses an unsupported scheme.
    """
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Webhook URL must be a valid http:// or https:// address.")
    return cleaned


def _http_post(url: str, body: bytes, headers: dict[str, str], timeout: float) -> None:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        response.read()


def sign_payload(body: bytes, secret: str) -> str:
    """Compute the ``X-Agenthub-Signature`` header value for a webhook body.

    Args:
        body: Raw JSON payload bytes.
        secret: Shared HMAC secret.

    Returns:
        Header value formatted as ``sha256=<hex>``.
    """
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class Notifier:
    """Dispatches board notifications to an optional HTTP(S) webhook."""

    def __init__(
        self,
        url: str | None = None,
        events: Sequence[str] = DEFAULT_WEBHOOK_EVENTS,
        *,
        secret: str | None = None,
        timeout: float = 5.0,
        sender: WebhookSender | None = None,
        background: bool = True,
    ) -> None:
        self._url = validate_webhook_url(url) if url else None
        self._events = frozenset(events)
        self._secret = secret
        self._timeout = timeout
        self._sender = sender or _http_post
        self._background = background

    @classmethod
    def from_settings(cls, settings: Settings) -> Notifier:
        """Create a notifier from runtime settings.

        Args:
            settings: Loaded application settings.

        Returns:
            A configured notifier (no-op when ``webhook_url`` is unset).
        """
        return cls(
            url=settings.webhook_url,
            events=settings.webhook_events,
            secret=settings.webhook_secret,
        )

    @property
    def enabled(self) -> bool:
        """Whether an outgoing webhook URL is configured."""
        return self._url is not None

    def subscribed(self, event: str) -> bool:
        """Return whether this notifier delivers ``event``."""
        if self._url is None:
            return False
        return "*" in self._events or event in self._events

    def emit(
        self,
        event: str,
        *,
        summary: str,
        actor: str,
        project_id: str | None = None,
        task_id: int | None = None,
        data: dict[str, object] | None = None,
        now: datetime | None = None,
    ) -> bool:
        """Queue or deliver a webhook event if subscribed.

        Args:
            event: Dotted event name (e.g. ``question.asked``).
            summary: Human-readable summary line.
            actor: Participant that caused the event.
            project_id: Related project id, if any.
            task_id: Related task number, if any.
            data: Structured event details.
            now: Event timestamp; defaults to current UTC time.

        Returns:
            True if a delivery was scheduled/sent, False if ignored.
        """
        if self._url is None or not self.subscribed(event):
            return False
        stamp = db.to_iso(now or db.utc_now())
        message = f"[Agenthub] {summary}"
        payload: dict[str, object] = {
            "event": event,
            "timestamp": stamp,
            "actor": actor,
            "project_id": project_id,
            "task_id": task_id,
            "summary": summary,
            "text": message,
            "content": message,
            "data": data or {},
        }
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "agenthub-webhook/0.2",
            "X-Agenthub-Event": event,
        }
        if self._secret:
            headers["X-Agenthub-Signature"] = sign_payload(body, self._secret)

        url = self._url
        if not self._background:
            self._deliver(url, body, headers, event)
            return True

        thread = threading.Thread(
            target=self._deliver,
            args=(url, body, headers, event),
            name=f"agenthub-webhook-{event}",
            daemon=True,
        )
        thread.start()
        return True

    def _deliver(self, url: str, body: bytes, headers: dict[str, str], event: str) -> None:
        try:
            self._sender(url, body, headers, self._timeout)
        except Exception:
            logger.warning("Failed to deliver webhook for %s", event, exc_info=True)

    def question_asked(self, question: Question) -> bool:
        """Notify that an agent asked a question or requested approval."""
        verb = "requested approval" if question.kind is QuestionKind.APPROVAL else "asked"
        task_ref = f" on #{question.task_id}" if question.task_id is not None else ""
        summary = (
            f"{question.asked_by} {verb}{task_ref} in {question.project_id}: "
            f"“{_preview(question.body)}”"
        )
        return self.emit(
            "question.asked",
            summary=summary,
            actor=question.asked_by,
            project_id=question.project_id,
            task_id=question.task_id,
            data={
                "question_id": question.id,
                "kind": str(question.kind),
                "blocking": question.blocking,
                "body": question.body,
            },
            now=question.created_at,
        )

    def question_answered(self, question: Question) -> bool:
        """Notify that the owner answered an open question."""
        actor = question.answered_by or "owner"
        answer = question.answer or ""
        summary = (
            f"{actor} answered {question.asked_by} in {question.project_id}: “{_preview(answer)}”"
        )
        return self.emit(
            "question.answered",
            summary=summary,
            actor=actor,
            project_id=question.project_id,
            task_id=question.task_id,
            data={
                "question_id": question.id,
                "asked_by": question.asked_by,
                "answer": answer,
            },
            now=question.answered_at,
        )

    def task_completed(self, task: Task, *, actor: str) -> bool:
        """Notify that a task was marked done."""
        summary = f"{actor} completed #{task.id} “{task.title}” in {task.project_id}."
        return self.emit(
            "task.completed",
            summary=summary,
            actor=actor,
            project_id=task.project_id,
            task_id=task.id,
            data={
                "title": task.title,
                "handoff": task.handoff,
                "branch": task.branch,
                "pr_url": task.pr_url,
                "commit_sha": task.commit_sha,
            },
            now=task.completed_at or task.updated_at,
        )

    def leases_expired(self, task_ids: Sequence[int]) -> bool:
        """Notify that one or more abandoned claims were returned to the queue."""
        if not task_ids:
            return False
        listed = ", ".join(f"#{task_id}" for task_id in task_ids)
        noun = "task" if len(task_ids) == 1 else "tasks"
        summary = f"Lease expired; requeued {noun} {listed}."
        return self.emit(
            "lease.expired",
            summary=summary,
            actor="system",
            task_id=task_ids[0] if len(task_ids) == 1 else None,
            data={"task_ids": list(task_ids)},
        )
