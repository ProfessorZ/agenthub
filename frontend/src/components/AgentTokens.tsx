import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import type { Agent, AgentToken, IssuedToken } from "../api";
import { ErrorText, Modal, useAction, useApi, useNow } from "../hooks";
import { timeAgo } from "../lib/format";

interface IssuedProps {
  issued: IssuedToken;
}

/** The one and only display of a new token; the server keeps just a hash. */
const Issued = ({ issued }: IssuedProps) => {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(issued.token);
      setCopied(true);
    } catch {
      // Clipboard access can be denied; the token stays selectable by hand.
      setCopied(false);
    }
  };
  return (
    <div className="issued" role="status">
      <p>
        Token for <strong>{issued.agent}</strong>. Copy it now: it is not stored and can't be shown again.
      </p>
      <div className="row">
        <code className="secret">{issued.token}</code>
        <button type="button" className="secondary" onClick={() => void copy()}>
          {copied ? "Copied" : "Copy token"}
        </button>
      </div>
      <p className="fine">
        Give it to the agent as the bearer token for the MCP endpoint. It can then only act as {issued.agent}.
      </p>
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
  const suggestions = agents.filter((agent) => agent.kind !== "human" && !held.has(agent.id));

  return (
    <Modal title="Agent tokens" onClose={onClose}>
      <p>
        A personal token ties an agent to its name, so no other agent can read its inbox or act in its place.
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
