"""The coding agents that `agenthub setup` can connect, one module each."""

from collections.abc import Mapping

from agenthub.hosts.antigravity import ANTIGRAVITY
from agenthub.hosts.base import BoardLink, Host, Run, SetupError
from agenthub.hosts.grok import GROK
from agenthub.hosts.marketplace import CLAUDE_CODE, CODEX
from agenthub.hosts.opencode import OPENCODE

HOSTS: Mapping[str, Host] = {
    host.id: host for host in (CLAUDE_CODE, CODEX, ANTIGRAVITY, GROK, OPENCODE)
}

__all__ = ["HOSTS", "BoardLink", "Host", "Run", "SetupError"]
