import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import type { Priority, Question, Task, TaskDetail, TaskEdit } from "../api";
import { ErrorText, Modal, REFRESH_MS, useAction, useApi, useNow } from "../hooks";
import { STATUS_LABEL, isWebUrl, minutesLeft, timeAgo } from "../lib/format";
import { Prose } from "./Prose";

const PRIORITIES: Priority[] = ["low", "normal", "high", "urgent"];

interface TaskDrawerProps {
  taskId: number;
  /** Open tasks on the board, used when editing prerequisite links. */
  availableTasks?: Task[];
  onClose: () => void;
  onOpenTask: (taskId: number) => void;
}

const statusLine = (task: Task, now: Date): string => {
  if (task.status === "in_progress") {
    return `${task.claimed_by} is working on it; claim lapses in ${minutesLeft(task.lease_expires_at, now)} min without a check-in.`;
  }
  if (task.status === "blocked") return "Parked until you answer the open question.";
  if (task.status === "queued" && !task.ready) {
    return `Held until ${task.blocked_by.map((id) => `#${id}`).join(", ")} ${task.blocked_by.length === 1 ? "is" : "are"} done.`;
  }
  if (task.status === "queued" && task.assignee !== null) {
    const left = minutesLeft(task.reserved_until, now);
    return task.reserved_until !== null && left > 0
      ? `Reserved for ${task.assignee} for another ${left} min, then open to any agent.`
      : task.reserved_until !== null
        ? `Was reserved for ${task.assignee}; any agent can claim it now.`
        : `Reserved for ${task.assignee}.`;
  }
  if (task.status === "queued") return "Any agent can claim it.";
  if (task.status === "done") return `Finished by ${task.claimed_by ?? "the owner"}.`;
  return "Taken off the board.";
};

const sameIds = (left: number[], right: number[]): boolean => {
  if (left.length !== right.length) return false;
  const a = [...left].sort((x, y) => x - y);
  const b = [...right].sort((x, y) => x - y);
  return a.every((value, index) => value === b[index]);
};

const EditForm = ({
  task,
  availableTasks,
  onDone,
}: {
  task: Task;
  availableTasks: Task[];
  onDone: () => void;
}) => {
  const api = useApi();
  const [title, setTitle] = useState(task.title);
  const [description, setDescription] = useState(task.description);
  const [priority, setPriority] = useState<Priority>(task.priority);
  const [assignee, setAssignee] = useState(task.assignee ?? "");
  const [dependsOn, setDependsOn] = useState<number[]>(task.depends_on);
  const candidates = availableTasks.filter(
    (candidate) => candidate.project_id === task.project_id && candidate.id !== task.id,
  );
  const save = useAction(() => {
    // Send only what was changed here. The task keeps moving while the form
    // is open, and resending untouched fields would undo, for example, a
    // reservation the board made in the meantime.
    const edit: TaskEdit = {};
    if (title !== task.title) edit.title = title;
    if (description !== task.description) edit.description = description;
    if (priority !== task.priority) edit.priority = priority;
    if (assignee.trim() !== (task.assignee ?? "")) edit.assignee = assignee.trim();
    if (!sameIds(dependsOn, task.depends_on)) edit.depends_on = dependsOn;
    return Object.keys(edit).length === 0 ? Promise.resolve() : api.updateTask(task.id, edit);
  }, onDone);
  return (
    <form
      className="stack"
      onSubmit={(event) => {
        event.preventDefault();
        save.run(undefined);
      }}
    >
      <label>
        Title
        <input value={title} onChange={(event) => setTitle(event.target.value)} required />
      </label>
      <label>
        Brief
        <textarea rows={8} value={description} onChange={(event) => setDescription(event.target.value)} />
      </label>
      <div className="row">
        <label>
          Priority
          <select value={priority} onChange={(event) => setPriority(event.target.value as Priority)}>
            {PRIORITIES.map((option) => (
              <option key={option}>{option}</option>
            ))}
          </select>
        </label>
        <label>
          Reserved for
          <input
            value={assignee}
            placeholder="Anyone"
            onChange={(event) => setAssignee(event.target.value)}
          />
        </label>
      </div>
      {candidates.length > 0 && (
        <label>
          Start only after
          <select
            multiple
            size={Math.min(4, candidates.length)}
            value={dependsOn.map(String)}
            onChange={(event) =>
              setDependsOn([...event.target.selectedOptions].map((option) => Number(option.value)))
            }
          >
            {candidates.map((candidate) => (
              <option key={candidate.id} value={candidate.id}>
                #{candidate.id} {candidate.title}
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="row">
        <button type="submit" disabled={save.pending}>
          Save changes
        </button>
        <button type="button" className="secondary" onClick={onDone}>
          Discard
        </button>
      </div>
      <ErrorText message={save.error} />
    </form>
  );
};

const Actions = ({ task, onEdit }: { task: Task; onEdit: () => void }) => {
  const api = useApi();
  const cancel = useAction(() => api.cancelTask(task.id));
  const requeue = useAction(() => api.requeueTask(task.id));
  const takeBack = useAction(() =>
    api.releaseTask(task.id, task.handoff ?? "Taken back by the owner before it was finished."),
  );
  const finish = useAction(() => api.completeTask(task.id, "Closed by the owner."));
  const busy = cancel.pending || requeue.pending || takeBack.pending || finish.pending;
  const open = task.status === "queued" || task.status === "in_progress" || task.status === "blocked";
  return (
    <div className="actions">
      <div className="row">
        <button type="button" className="secondary" onClick={onEdit}>
          Edit
        </button>
        {task.status === "in_progress" && (
          <button type="button" className="secondary" disabled={busy} onClick={() => takeBack.run(undefined)}>
            Take back from {task.claimed_by}
          </button>
        )}
        {open && (
          <button type="button" className="secondary" disabled={busy} onClick={() => finish.run(undefined)}>
            Mark done
          </button>
        )}
        {open && (
          <button type="button" className="danger" disabled={busy} onClick={() => cancel.run(undefined)}>
            Cancel task
          </button>
        )}
        {!open && (
          <button type="button" className="secondary" disabled={busy} onClick={() => requeue.run(undefined)}>
            Reopen
          </button>
        )}
        {task.status === "blocked" && (
          <button type="button" className="secondary" disabled={busy} onClick={() => requeue.run(undefined)}>
            Requeue without answering
          </button>
        )}
      </div>
      <ErrorText message={cancel.error ?? requeue.error ?? takeBack.error ?? finish.error} />
    </div>
  );
};

const Composer = ({ task }: { task: Task }) => {
  const api = useApi();
  const [body, setBody] = useState("");
  // A comment goes to whoever works on the task. Broadcasting it would put
  // every comment on every task into every agent's inbox.
  const recipient = task.claimed_by ?? task.assignee;
  const send = useAction(
    () => api.sendMessage({ body, recipient, project_id: task.project_id, task_id: task.id }),
    () => setBody(""),
  );
  return (
    <form
      className="composer"
      onSubmit={(event) => {
        event.preventDefault();
        if (body.trim()) send.run(undefined);
      }}
    >
      <input
        aria-label="Comment on this task"
        placeholder={recipient === null ? "Leave a comment for whoever picks this up" : `Comment to ${recipient}`}
        value={body}
        onChange={(event) => setBody(event.target.value)}
      />
      <button type="submit" disabled={send.pending || !body.trim()}>
        Post comment
      </button>
      <ErrorText message={send.error} />
    </form>
  );
};

const InlineAnswerForm = ({ question }: { question: Question }) => {
  const api = useApi();
  const [answer, setAnswer] = useState("");
  const send = useAction(
    (text: string) => api.answerQuestion(question.id, text),
    () => setAnswer(""),
  );
  const isApproval = question.kind === "approval";
  const verdict = (word: string) => send.run(answer.trim() ? `${word}. ${answer.trim()}` : `${word}.`);

  return (
    <form
      className="qa-form"
      onSubmit={(event) => {
        event.preventDefault();
        if (answer.trim()) send.run(answer.trim());
      }}
    >
      <p className="fine">Not answered yet.</p>
      <textarea
        aria-label={`Answer question #${question.id} from ${question.asked_by}`}
        placeholder={isApproval ? "Add a note (optional)" : "Type your answer"}
        rows={2}
        value={answer}
        onChange={(event) => setAnswer(event.target.value)}
      />
      <div className="row">
        {isApproval ? (
          <>
            <button type="button" disabled={send.pending} onClick={() => verdict("Approved")}>
              Approve
            </button>
            <button
              type="button"
              className="secondary"
              disabled={send.pending}
              onClick={() => verdict("Declined")}
            >
              Decline
            </button>
          </>
        ) : (
          <button type="submit" disabled={send.pending || !answer.trim()}>
            Send answer
          </button>
        )}
      </div>
      <ErrorText message={send.error} />
    </form>
  );
};

const Detail = ({
  detail,
  availableTasks,
  onOpenTask,
}: {
  detail: TaskDetail;
  availableTasks: Task[];
  onOpenTask: (id: number) => void;
}) => {
  const now = useNow();
  const [editing, setEditing] = useState(false);
  const { task, questions, messages, events } = detail;
  if (editing) return <EditForm task={task} availableTasks={availableTasks} onDone={() => setEditing(false)} />;
  return (
    <div className="stack">
      <p className={`status status-${task.status}`}>
        <strong>{STATUS_LABEL[task.status]}.</strong> {statusLine(task, now)}
      </p>
      <Actions task={task} onEdit={() => setEditing(true)} />

      <section>
        <h3>Brief</h3>
        {task.description ? <Prose text={task.description} /> : <p className="empty">No brief written.</p>}
        <p className="fine">
          Queued by {task.created_by} {timeAgo(task.created_at, now)}, {task.priority} priority.
        </p>
        {task.depends_on.length > 0 && (
          <p className="fine">
            Depends on{" "}
            {task.depends_on.map((id) => (
              <button key={id} type="button" className="link" onClick={() => onOpenTask(id)}>
                #{id}
              </button>
            ))}
          </p>
        )}
      </section>

      {task.handoff !== null && (
        <section>
          <h3>Handoff</h3>
          <Prose text={task.handoff} />
          {(task.branch ?? task.pr_url ?? task.commit_sha) !== null && (
            <p className="fine git">
              {task.branch !== null && <code>{task.branch}</code>}
              {task.commit_sha !== null && <code>{task.commit_sha.slice(0, 10)}</code>}
              {isWebUrl(task.pr_url) && (
                <a href={task.pr_url} target="_blank" rel="noopener noreferrer">
                  Pull request
                </a>
              )}
            </p>
          )}
        </section>
      )}

      {questions.length > 0 && (
        <section>
          <h3>Questions</h3>
          <ul className="plain">
            {questions.map((question) => (
              <li key={question.id} className="qa">
                <p>
                  <strong>{question.asked_by}:</strong> {question.body}
                </p>
                {question.answer !== null ? (
                  <p>
                    <strong>{question.answered_by}:</strong> {question.answer}
                  </p>
                ) : question.status === "withdrawn" ? (
                  <p className="fine">Withdrawn: the task was cancelled, closed or requeued first.</p>
                ) : (
                  <InlineAnswerForm question={question} />
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section>
        <h3>Comments</h3>
        {messages.length > 0 && (
          <ul className="plain thread">
            {messages.map((message) => (
              <li key={message.id}>
                <p className="fine">
                  <strong>{message.sender}</strong>
                  {message.recipient !== null && ` to ${message.recipient}`}, {timeAgo(message.created_at, now)}
                </p>
                <Prose text={message.body} />
              </li>
            ))}
          </ul>
        )}
        <Composer task={task} />
      </section>

      <section>
        <h3>History</h3>
        <ul className="plain timeline">
          {events.map((event) => (
            <li key={event.id}>
              <span className="fine">{timeAgo(event.created_at, now)}</span>
              <span>
                <strong>{event.actor}</strong> {event.summary}
              </span>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
};

/** Side panel with everything about one task and the owner's controls over it. */
export const TaskDrawer = ({ taskId, availableTasks = [], onClose, onOpenTask }: TaskDrawerProps) => {
  const api = useApi();
  const detail = useQuery({
    queryKey: ["task", taskId],
    queryFn: () => api.task(taskId),
    refetchInterval: REFRESH_MS,
  });
  const title = detail.data === undefined ? `Task #${taskId}` : `#${taskId} ${detail.data.task.title}`;
  return (
    <Modal title={title} onClose={onClose} variant="drawer">
      {detail.isError && <ErrorText message={detail.error.message} />}
      {detail.data !== undefined && (
        <Detail detail={detail.data} availableTasks={availableTasks} onOpenTask={onOpenTask} />
      )}
    </Modal>
  );
};
