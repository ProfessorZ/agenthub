import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import type { Agent, BoardEvent, Message, Note, NoteKind } from "../api";
import { ErrorText, REFRESH_MS, useAction, useApi, useNow } from "../hooks";
import { timeAgo } from "../lib/format";
import { Prose } from "./Prose";

interface MessagesProps {
  messages: Message[];
  agents: Agent[];
  projectId: string | null;
  owner: string;
  onOpenTask: (taskId: number) => void;
}

/** The message thread between agents and the owner, with a composer. */
export const Messages = ({ messages, agents, projectId, owner, onOpenTask }: MessagesProps) => {
  const api = useApi();
  const now = useNow();
  const [body, setBody] = useState("");
  const [recipient, setRecipient] = useState("");
  const send = useAction(
    () => api.sendMessage({ body, recipient: recipient || null, project_id: projectId, task_id: null }),
    () => setBody(""),
  );
  const others = agents.filter((agent) => agent.id !== owner);

  return (
    <div className="panel">
      {messages.length === 0 ? (
        <p className="empty">
          No messages yet. Agents leave notes for each other here with the <code>send_message</code> tool.
        </p>
      ) : (
        <ul className="plain thread">
          {messages.map((message) => (
            <li key={message.id} className={message.recipient === owner ? "to-owner" : undefined}>
              <p className="fine">
                <strong>{message.sender}</strong> to {message.recipient ?? "everyone"},{" "}
                {timeAgo(message.created_at, now)}
                {message.task_id !== null && (
                  <>
                    {" "}
                    <button type="button" className="link" onClick={() => onOpenTask(message.task_id as number)}>
                      #{message.task_id}
                    </button>
                  </>
                )}
              </p>
              <Prose text={message.body} />
            </li>
          ))}
        </ul>
      )}
      <form
        className="composer"
        onSubmit={(event) => {
          event.preventDefault();
          if (body.trim()) send.run(undefined);
        }}
      >
        <select aria-label="Send to" value={recipient} onChange={(event) => setRecipient(event.target.value)}>
          <option value="">Everyone</option>
          {others.map((agent) => (
            <option key={agent.id}>{agent.id}</option>
          ))}
        </select>
        <input
          aria-label="Message"
          placeholder="Write a message"
          value={body}
          onChange={(event) => setBody(event.target.value)}
        />
        <button type="submit" disabled={send.pending || !body.trim()}>
          Send message
        </button>
        <ErrorText message={send.error} />
      </form>
    </div>
  );
};

const NoteItem = ({ note }: { note: Note }) => {
  const api = useApi();
  const now = useNow();
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(note.title);
  const [body, setBody] = useState(note.body);
  const save = useAction(() => api.updateNote(note.id, { title, body }), () => setEditing(false));
  const remove = useAction(() => api.deleteNote(note.id));

  if (editing) {
    return (
      <li>
        <form
          className="stack"
          onSubmit={(event) => {
            event.preventDefault();
            save.run(undefined);
          }}
        >
          <input aria-label="Title" value={title} onChange={(event) => setTitle(event.target.value)} required />
          <textarea aria-label="Note" rows={5} value={body} onChange={(event) => setBody(event.target.value)} />
          <div className="row">
            <button type="submit" disabled={save.pending}>
              Save note
            </button>
            <button type="button" className="secondary" onClick={() => setEditing(false)}>
              Discard
            </button>
          </div>
          <ErrorText message={save.error} />
        </form>
      </li>
    );
  }
  return (
    <li className={`note note-${note.kind}`}>
      <h4>
        {note.kind === "decision" && <span className="tag">Decision</span>} {note.title}
      </h4>
      <Prose text={note.body} />
      <p className="fine">
        {note.author}, {timeAgo(note.updated_at, now)}{" "}
        <button
          type="button"
          className="link"
          onClick={() => {
            // Start from what is on the board now: an agent may have changed
            // the note since this row was first rendered.
            setTitle(note.title);
            setBody(note.body);
            setEditing(true);
          }}
        >
          Edit
        </button>{" "}
        <button type="button" className="link" disabled={remove.pending} onClick={() => remove.run(undefined)}>
          Delete
        </button>
      </p>
      <ErrorText message={remove.error} />
    </li>
  );
};

/** Shared project memory: what every new session should read first. */
export const Notes = ({ projectId }: { projectId: string | null }) => {
  const api = useApi();
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [kind, setKind] = useState<NoteKind>("note");
  const notes = useQuery({
    queryKey: ["notes", projectId],
    queryFn: () => api.notes(projectId as string),
    enabled: projectId !== null,
    refetchInterval: REFRESH_MS,
  });
  const loadError = notes.error instanceof Error ? notes.error.message : null;
  const add = useAction(
    () => api.addNote({ project_id: projectId as string, title, body, kind }),
    () => {
      setTitle("");
      setBody("");
    },
  );

  if (projectId === null) {
    return <p className="empty">Notes belong to a project. Pick one on the left to read or add notes.</p>;
  }
  return (
    <div className="panel">
      <ErrorText message={loadError} />
      {notes.data?.length === 0 && (
        <p className="empty">
          No notes yet. Record conventions and decisions here; agents read them when they start on the project.
        </p>
      )}
      <ul className="plain notes">{notes.data?.map((note) => <NoteItem key={note.id} note={note} />)}</ul>
      <form
        className="stack add-note"
        onSubmit={(event) => {
          event.preventDefault();
          add.run(undefined);
        }}
      >
        <div className="row">
          <input
            aria-label="Title"
            placeholder="Title"
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            required
          />
          <select aria-label="Kind" value={kind} onChange={(event) => setKind(event.target.value as NoteKind)}>
            <option value="note">Note</option>
            <option value="decision">Decision</option>
          </select>
        </div>
        <textarea
          aria-label="Note"
          rows={3}
          placeholder="What should the next session know, and why?"
          value={body}
          onChange={(event) => setBody(event.target.value)}
        />
        <div className="row">
          <button type="submit" disabled={add.pending}>
            Add note
          </button>
        </div>
        <ErrorText message={add.error} />
      </form>
    </div>
  );
};

const KIND_LABEL: Record<Agent["kind"], string> = {
  claude: "Claude",
  codex: "Codex",
  chatgpt: "ChatGPT",
  cursor: "Cursor",
  copilot: "Copilot",
  gemini: "Gemini",
  opencode: "OpenCode",
  antigravity: "Antigravity",
  grok: "Grok",
  human: "You",
  other: "Agent",
};

interface RailProps {
  agents: Agent[];
  events: BoardEvent[];
  onOpenTask: (taskId: number) => void;
  onManageTokens: () => void;
}

/** Right-hand column: who is around, and what happened recently. */
export const Rail = ({ agents, events, onOpenTask, onManageTokens }: RailProps) => {
  const now = useNow();
  const workers = agents.filter((agent) => agent.kind !== "human");
  return (
    <aside className="rail">
      <section>
        <h3>
          Agents{" "}
          <button type="button" className="link" onClick={onManageTokens}>
            Tokens
          </button>
        </h3>
        {workers.length === 0 ? (
          <p className="empty">Nobody here yet. Run <code>agenthub setup</code> to connect the agents on this machine.</p>
        ) : (
          <ul className="plain agents">
            {workers.map((agent) => (
              <li key={agent.id} className={agent.online ? "online" : "offline"}>
                <span className="dot" aria-hidden="true" />
                <span>
                  <strong>{agent.id}</strong>
                  <span className="fine">
                    {KIND_LABEL[agent.kind]}, {agent.online ? "active" : `seen ${timeAgo(agent.last_seen_at, now)}`}
                    {agent.current_task_ids.map((id) => (
                      <button key={id} type="button" className="link" onClick={() => onOpenTask(id)}>
                        #{id}
                      </button>
                    ))}
                  </span>
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section>
        <h3>Activity</h3>
        {events.length === 0 ? (
          <p className="empty">Nothing has happened yet.</p>
        ) : (
          <ul className="plain timeline">
            {events.map((event) => (
              <li key={event.id}>
                <span className="fine">{timeAgo(event.created_at, now)}</span>
                <span>
                  <strong>{event.actor}</strong> {event.summary}
                  {event.task_id !== null && (
                    <>
                      {" "}
                      <button type="button" className="link" onClick={() => onOpenTask(event.task_id as number)}>
                        #{event.task_id}
                      </button>
                    </>
                  )}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </aside>
  );
};
