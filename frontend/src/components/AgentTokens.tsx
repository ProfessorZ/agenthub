import { useQuery } from "@tanstack/react-query";
import { useId, useMemo, useRef, useState } from "react";

import type { Agent, AgentToken, IssuedToken } from "../api";
import { ErrorText, Modal, useAction, useApi, useNow } from "../hooks";
import { timeAgo } from "../lib/format";
import { buildClientSnippets } from "../lib/snippets";
import type { ClientId } from "../lib/snippets";

interface IssuedProps {
  issued: IssuedToken;
}

/** The one and only display of a new token, paired with copy-ready client setup snippets. */
const Issued = ({ issued }: IssuedProps) => {
  const baseId = useId();
  const [copiedToken, setCopiedToken] = useState(false);
  const [copiedSnippet, setCopiedSnippet] = useState<ClientId | null>(null);
  const [selectedClient, setSelectedClient] = useState<ClientId>("claude-code");
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const origin =
    typeof window !== "undefined" && window.location.origin && window.location.origin !== "null"
      ? window.location.origin
      : "http://127.0.0.1:8787";

  const snippets = useMemo(
    () => buildClientSnippets(origin, issued.agent, issued.token),
    [origin, issued.agent, issued.token],
  );

  const copyToken = async () => {
    try {
      await navigator.clipboard.writeText(issued.token);
      setCopiedToken(true);
    } catch {
      // Clipboard access can be denied; the token stays selectable by hand.
      setCopiedToken(false);
    }
  };

  const copySnippet = async (id: ClientId, code: string) => {
    try {
      await navigator.clipboard.writeText(code);
      setCopiedSnippet(id);
    } catch {
      setCopiedSnippet(null);
    }
  };

  const selectIndex = (index: number, { focus }: { focus: boolean }) => {
    const wrapped = (index + snippets.length) % snippets.length;
    const next = snippets[wrapped];
    if (next === undefined) return;
    setSelectedClient(next.id);
    const button = tabRefs.current[wrapped];
    if (focus) button?.focus();
    button?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  };

  return (
    <div className="issued" role="status">
      <p>
        Token for <strong>{issued.agent}</strong>. Copy it now: it is not stored and can't be shown again.
      </p>
      <div className="row">
        <code className="secret">{issued.token}</code>
        <button type="button" className="secondary" onClick={() => void copyToken()}>
          {copiedToken ? "Copied" : "Copy token"}
        </button>
      </div>
      <p className="fine">
        Give it to the agent as the bearer token for the MCP endpoint. It can then only act as {issued.agent}.
      </p>

      <div className="snippet-picker">
        <div
          role="tablist"
          aria-label="Client setup snippets"
          className="snippet-tabs"
          onKeyDown={(event) => {
            const current = snippets.findIndex((item) => item.id === selectedClient);
            if (current === -1) return;
            if (event.key === "ArrowRight") {
              event.preventDefault();
              selectIndex(current + 1, { focus: true });
            } else if (event.key === "ArrowLeft") {
              event.preventDefault();
              selectIndex(current - 1, { focus: true });
            } else if (event.key === "Home") {
              event.preventDefault();
              selectIndex(0, { focus: true });
            } else if (event.key === "End") {
              event.preventDefault();
              selectIndex(snippets.length - 1, { focus: true });
            }
          }}
        >
          {snippets.map((snippet, index) => {
            const isSelected = snippet.id === selectedClient;
            return (
              <button
                key={snippet.id}
                ref={(node) => {
                  tabRefs.current[index] = node;
                }}
                type="button"
                role="tab"
                id={`${baseId}-${snippet.id}`}
                aria-selected={isSelected}
                tabIndex={isSelected ? 0 : -1}
                onClick={() => selectIndex(index, { focus: false })}
              >
                {snippet.label}
              </button>
            );
          })}
        </div>

        {snippets.map((snippet) => {
          const isSelected = snippet.id === selectedClient;
          return (
            <div
              key={snippet.id}
              role="tabpanel"
              aria-labelledby={`${baseId}-${snippet.id}`}
              hidden={!isSelected}
            >
              <div className="snippet-box">
                <div className="snippet-head">
                  <span className="fine">{snippet.target}</span>
                  <button
                    type="button"
                    className="secondary snippet-copy"
                    aria-label={`Copy snippet for ${snippet.label}`}
                    onClick={() => void copySnippet(snippet.id, snippet.code)}
                  >
                    {copiedSnippet === snippet.id ? "Copied snippet" : "Copy snippet"}
                  </button>
                </div>
                <pre className="snippet-code">
                  <code>{snippet.code}</code>
                </pre>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};

interface RowProps {
  entry: AgentToken;
  onIssued: (issued: IssuedToken) => void;
}

const TokenRow = ({ entry, onIssued }: RowProps) => {
  const api = useApi();
  const now = useNow();
  const replace = useAction(async () => onIssued(await api.issueAgentToken(entry.agent)));
  const revoke = useAction(() => api.revokeAgentToken(entry.agent));
  const busy = replace.pending || revoke.pending;
  return (
    <li>
      <span>
        <strong>{entry.agent}</strong> <span className="fine">issued {timeAgo(entry.created_at, now)}</span>
      </span>
      <span className="row">
        <button
          type="button"
          className="link"
          disabled={busy}
          aria-label={`Replace token of ${entry.agent}`}
          onClick={() => replace.run(undefined)}
        >
          Replace
        </button>
        <button
          type="button"
          className="link"
          disabled={busy}
          aria-label={`Revoke token of ${entry.agent}`}
          onClick={() => revoke.run(undefined)}
        >
          Revoke
        </button>
      </span>
      <ErrorText message={replace.error ?? revoke.error} />
    </li>
  );
};

interface AgentTokensProps {
  /** Agents seen on the board, offered as suggestions for the name. */
  agents: Agent[];
  onClose: () => void;
}

/** Dialog where the owner hands out and withdraws personal agent tokens. */
export const AgentTokensDialog = ({ agents, onClose }: AgentTokensProps) => {
  const api = useApi();
  const [name, setName] = useState("");
  const [issued, setIssued] = useState<IssuedToken | null>(null);
  const tokens = useQuery({ queryKey: ["agent-tokens"], queryFn: api.agentTokens });
  const loadError = tokens.error instanceof Error ? tokens.error.message : null;
  const issue = useAction(
    async () => setIssued(await api.issueAgentToken(name.trim())),
    () => setName(""),
  );
  const held = new Set(tokens.data?.map((entry) => entry.agent));
  // A session connected by `agenthub setup` works without a token, and a token
  // for its name would lock it out. That goes for team members at any time.
  const suggestions = agents.filter(
    (agent) => agent.kind !== "human" && !agent.session && !agent.team && !held.has(agent.id),
  );

  return (
    <Modal title="Agent tokens" onClose={onClose}>
      <p>
        A personal token ties an agent to its name, so no other agent can read its inbox or act in its place.
      </p>
      <p className="fine">
        Claude Code, Codex, Antigravity, Grok Build and OpenCode on this machine don't need one: run{" "}
        <code>agenthub setup</code> instead.
      </p>
      {issued !== null && <Issued key={issued.token} issued={issued} />}
      <ErrorText message={loadError} />
      {tokens.data?.length === 0 && (
        <p className="empty">No agent has a personal token yet. Agents on the shared token can use any name.</p>
      )}
      <ul className="plain tokens">
        {tokens.data?.map((entry) => <TokenRow key={entry.agent} entry={entry} onIssued={setIssued} />)}
      </ul>
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault();
          if (name.trim()) issue.run(undefined);
        }}
      >
        <label>
          Agent name
          <input
            list="token-agent-names"
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="claude-code@laptop"
            required
          />
        </label>
        <datalist id="token-agent-names">
          {suggestions.map((agent) => (
            <option key={agent.id} value={agent.id} />
          ))}
        </datalist>
        <div className="row">
          <button type="submit" disabled={issue.pending || !name.trim()}>
            Issue token
          </button>
        </div>
        <ErrorText message={issue.error} />
      </form>
    </Modal>
  );
};
