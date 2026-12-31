import { useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";

import type { Agent, Memory, Question, Task } from "../api";
import { ErrorText, Modal, REFRESH_MS, useAction, useApi, useNow } from "../hooks";
import { previewLine, timeAgo } from "../lib/format";
import { describeAbsence, describeAgent, staffOffice } from "../lib/office";
import type { OfficeAgent } from "../lib/office";
import { Prose } from "./Prose";

/** The server refuses longer ones. */
const MAX_PURPOSE_LENGTH = 500;

const Purpose = ({ agent }: { agent: Agent }) => {
  const api = useApi();
  // "closed" is not "untouched": only a form that was open hands focus back.
  const [form, setForm] = useState<"untouched" | "open" | "closed">("untouched");
  const [draft, setDraft] = useState(agent.description);
  const save = useAction(
    () => api.updateAgent(agent.id, { description: draft.trim() }),
    () => setForm("closed"),
  );

  if (form === "open") {
    return (
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault();
          save.run(undefined);
        }}
      >
        <label>
          Purpose
          <textarea
            rows={3}
            maxLength={MAX_PURPOSE_LENGTH}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            autoFocus
          />
        </label>
        <div className="row">
          <button type="submit" disabled={save.pending}>
            Save purpose
          </button>
          <button type="button" className="secondary" onClick={() => setForm("closed")}>
            Discard
          </button>
        </div>
        <ErrorText message={save.error} />
      </form>
    );
  }
  return (
    <section>
      <h3>Purpose</h3>
      {agent.description.trim() ? (
        <Prose text={agent.description} collapsible="Show all of it" />
      ) : (
        <p className="empty">No purpose written yet.</p>
      )}
      <p>
        <button
          type="button"
          className="link"
          autoFocus={form === "closed"}
          onClick={() => {
            // Start from what is on the board now, not from when the dialog opened.
            setDraft(agent.description);
            setForm("open");
          }}
        >
          Edit purpose
        </button>
      </p>
    </section>
  );
};

interface WorkProps {
  agent: OfficeAgent;
  onOpenTask: (taskId: number) => void;
}

const Work = ({ agent, onOpenTask }: WorkProps) => {
  const now = useNow();
  const { state, taskId, lastResult } = agent;
  // The desk leads with the last result; here that has a section of its own.
  const doing = state === "away" ? describeAbsence(agent, now) : describeAgent(agent, now);
  return (
    <>
      <section>
        <h3>Now</h3>
        <p>
          {doing.charAt(0).toUpperCase()}
          {doing.slice(1)}.{" "}
          {taskId !== null && (
            <button type="button" className="link" onClick={() => onOpenTask(taskId)}>
              Open #{taskId}
            </button>
          )}
        </p>
      </section>
      <section>
        <h3>Last result</h3>
        {lastResult === null ? (
          <p className="empty">Nothing finished yet.</p>
        ) : (
          <p>
            <button type="button" className="link" onClick={() => onOpenTask(lastResult.task_id)}>
              #{lastResult.task_id} {lastResult.title}
            </button>{" "}
            <span className="fine">{timeAgo(lastResult.finished_at, now)}</span>
          </p>
        )}
      </section>
    </>
  );
};

interface WaitingProps {
  memberId: string;
  tasks: Task[];
  onOpenTask: (taskId: number) => void;
}

const Waiting = ({ memberId, tasks, onOpenTask }: WaitingProps) => {
  const kept = tasks.filter((task) => task.assignee === memberId && task.status === "queued");
  if (kept.length === 0) return null;
  return (
    <section aria-labelledby="waiting-heading">
      <h3 id="waiting-heading">Waiting for it</h3>
      {/* Otherwise people wait for something that never happens by itself. */}
      <p className="fine">To get this going, ask your agent to start that subagent.</p>
      <ul className="plain">
        {kept.map((task) => (
          <li key={task.id}>
            <button type="button" className="link" onClick={() => onOpenTask(task.id)}>
              #{task.id} {task.title}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
};

interface NoteRowProps {
  note: Memory;
  onDeleted: () => void;
}

const NoteRow = ({ note, onDeleted }: NoteRowProps) => {
  const api = useApi();
  const now = useNow();
  const remove = useAction(() => api.deleteMemory(note.id), onDeleted);
  return (
    <li className="note">
      <Prose text={note.text} />
      <p className="fine">
        {timeAgo(note.created_at, now)}{" "}
        <button
          type="button"
          className="link"
          disabled={remove.pending}
          aria-label={`Delete note: ${previewLine(note.text, 60)}`}
          onClick={() => remove.run(undefined)}
        >
          Delete
        </button>
      </p>
      <ErrorText message={remove.error} />
    </li>
  );
};

const MemberNotes = ({ memberId }: { memberId: string }) => {
  const api = useApi();
  const heading = useRef<HTMLHeadingElement>(null);
  const notes = useQuery({
    queryKey: ["memories", memberId],
    queryFn: () => api.memories(memberId),
    refetchInterval: REFRESH_MS,
  });
  const loadError = notes.error instanceof Error ? notes.error.message : null;
  return (
    <section>
      <h3 ref={heading} tabIndex={-1}>
        Its notes
      </h3>
      <p className="fine">It writes these itself and reads them when it starts.</p>
      <ErrorText message={loadError} />
      {notes.isPending && <p className="empty">Loading its notes…</p>}
      {notes.data?.length === 0 && <p className="empty">No notes yet.</p>}
      <ul className="plain notes">
        {/* The pressed button goes with its note; without this, focus would leave the dialog. */}
        {notes.data?.map((note) => (
          <NoteRow key={note.id} note={note} onDeleted={() => heading.current?.focus()} />
        ))}
      </ul>
    </section>
  );
};

/** Why the server would refuse to remove a member now; null if it would not. */
const reasonToStay = ({ session, current_task_ids: [held] }: Agent): string | null => {
  if (session) return "It is working right now. You can remove it when it is done.";
  if (held === undefined) return null;
  return `It still holds #${held}. You can remove it once that is finished or taken back.`;
};

interface RemovalProps {
  agent: Agent;
  onRemoved: () => void;
}

const Removal = ({ agent, onRemoved }: RemovalProps) => {
  const api = useApi();
  // "declined" is not "untouched": only a declined question hands focus back.
  const [question, setQuestion] = useState<"untouched" | "asked" | "declined">("untouched");
  const remove = useAction(() => api.removeAgent(agent.id), onRemoved);
  const reason = reasonToStay(agent);

  if (question === "asked") {
    return (
      <div className="stack" role="group" aria-labelledby="removal-question">
        <p id="removal-question">
          Remove {agent.id} from the team? Its notes are deleted. Its tasks and handoffs stay, and it rejoins by
          itself if it works here again.
        </p>
        <div className="row">
          <button
            type="button"
            className="danger"
            disabled={remove.pending}
            onClick={() => remove.run(undefined)}
          >
            Remove and delete its notes
          </button>
          <button
            type="button"
            className="secondary"
            disabled={remove.pending}
            autoFocus
            onClick={() => setQuestion("declined")}
          >
            Keep on the team
          </button>
        </div>
        <ErrorText message={remove.error} />
      </div>
    );
  }
  return (
    <div className="stack">
      <div className="row">
        <button
          type="button"
          className="danger"
          disabled={reason !== null}
          aria-describedby={reason === null ? undefined : "removal-reason"}
          autoFocus={question === "declined"}
          onClick={() => setQuestion("asked")}
        >
          Remove from the team
        </button>
      </div>
      {reason !== null && (
        <p id="removal-reason" className="fine">
          {reason}
        </p>
      )}
    </div>
  );
};

interface TeamMemberDialogProps {
  memberId: string;
  /** Every agent on the board, so the dialog keeps up with the member. */
  agents: Agent[];
  /** Open tasks of the project on screen, or of every project. */
  tasks: Task[];
  /** Open questions across all projects. */
  questions: Question[];
  onClose: () => void;
  /** Called instead of `onClose` once the member is off the team, and its desk with it. */
  onRemoved: () => void;
  onOpenTask: (taskId: number) => void;
}

/** Dialog about one team member: what it is for, what it does and what it wrote down. */
export const TeamMemberDialog = ({
  memberId,
  agents,
  tasks,
  questions,
  onClose,
  onRemoved,
  onOpenTask,
}: TeamMemberDialogProps) => {
  const now = useNow();
  const agent = agents.find((candidate) => candidate.id === memberId && candidate.team);
  const [seated] = staffOffice({
    agents: agent === undefined ? [] : [agent],
    tasks,
    questions,
    project: null,
    now,
  });
  return (
    <Modal title={memberId} onClose={onClose}>
      {agent === undefined || seated === undefined ? (
        <p className="empty">Not on the team any more.</p>
      ) : (
        <div className="stack member">
          <Purpose agent={agent} />
          <Work agent={seated} onOpenTask={onOpenTask} />
          <Waiting memberId={agent.id} tasks={tasks} onOpenTask={onOpenTask} />
          <MemberNotes memberId={agent.id} />
          <Removal agent={agent} onRemoved={onRemoved} />
        </div>
      )}
    </Modal>
  );
};
