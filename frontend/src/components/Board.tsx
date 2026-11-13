import { useState } from "react";
import type { ReactNode } from "react";

import type { Task } from "../api";
import { useNow } from "../hooks";
import { leaseFraction, minutesLeft, sortIntoLanes, timeAgo } from "../lib/format";

const FINISHED_PREVIEW = 8;

interface BoardProps {
  /** Open tasks plus the most recent finished ones. */
  tasks: Task[];
  /** How many finished tasks exist in total; more than were loaded, eventually. */
  finishedTotal: number;
  leaseMinutes: number;
  /** Shown on each row when the board spans every project. */
  projectName: ((projectId: string) => string) | null;
  onOpenTask: (taskId: number) => void;
  onNewTask: () => void;
}

interface RowProps {
  task: Task;
  onOpen: (taskId: number) => void;
  projectName: BoardProps["projectName"];
  children?: ReactNode;
}

const Row = ({ task, onOpen, projectName, children }: RowProps) => (
  <button type="button" className={`task task-${task.status}`} onClick={() => onOpen(task.id)}>
    <span className="task-title">
      <span className="task-id">#{task.id}</span> {task.title}
    </span>
    <span className="task-meta">
      {task.priority !== "normal" && <span className={`pri pri-${task.priority}`}>{task.priority}</span>}
      {projectName !== null && <span>{projectName(task.project_id)}</span>}
      {children}
    </span>
  </button>
);

interface LaneProps {
  title: string;
  count: number;
  hint: string;
  ordered?: boolean;
  children: ReactNode;
}

const Lane = ({ title, count, hint, ordered = false, children }: LaneProps) => {
  const List = ordered ? "ol" : "ul";
  return (
    <section className="lane">
      <h3>
        {title} <span className="count">{count}</span>
      </h3>
      {count === 0 ? <p className="empty">{hint}</p> : <List className="lane-list">{children}</List>}
    </section>
  );
};

/** The task lanes: what is next, what is running, what waits on the owner, what is finished. */
export const Board = ({
  tasks,
  finishedTotal,
  leaseMinutes,
  projectName,
  onOpenTask,
  onNewTask,
}: BoardProps) => {
  const now = useNow();
  const [showAllFinished, setShowAllFinished] = useState(false);
  const lanes = sortIntoLanes(tasks);
  const finished = showAllFinished ? lanes.finished : lanes.finished.slice(0, FINISHED_PREVIEW);

  if (tasks.length === 0) {
    return (
      <div className="blank">
        <h3>Nothing queued yet</h3>
        <p>
          Queue the first task, or let an agent do it with the <code>create_task</code> tool.
        </p>
        <button type="button" onClick={onNewTask}>
          Queue a task
        </button>
      </div>
    );
  }

  return (
    <div className="lanes">
      {/* Numbered because it is a real sequence: the order agents will be handed work. */}
      <Lane
        title="Up next"
        count={lanes.ready.length + lanes.waiting.length}
        hint="The queue is empty."
        ordered
      >
        {lanes.ready.map((task) => (
          <li key={task.id}>
            <Row task={task} onOpen={onOpenTask} projectName={projectName}>
              {task.assignee !== null && <span>for {task.assignee}</span>}
            </Row>
          </li>
        ))}
        {lanes.waiting.map((task) => (
          <li key={task.id} className="held">
            <Row task={task} onOpen={onOpenTask} projectName={projectName}>
              <span>after {task.blocked_by.map((id) => `#${id}`).join(", ")}</span>
            </Row>
          </li>
        ))}
      </Lane>

      <Lane title="In progress" count={lanes.inProgress.length} hint="No agent is working right now.">
        {lanes.inProgress.map((task) => {
          const left = minutesLeft(task.lease_expires_at, now);
          return (
            <li key={task.id}>
              <Row task={task} onOpen={onOpenTask} projectName={projectName}>
                <span>{task.claimed_by}</span>
                <span
                  className="lease"
                  title={`Claim lapses in ${left} min unless the agent checks in`}
                >
                  <span
                    className="lease-fill"
                    style={{
                      width: `${leaseFraction(task.lease_expires_at, leaseMinutes, now) * 100}%`,
                    }}
                  />
                  <span className="sr-only">Claim lapses in {left} minutes</span>
                </span>
              </Row>
            </li>
          );
        })}
      </Lane>

      <Lane title="Waiting on you" count={lanes.blocked.length} hint="Nothing is parked.">
        {lanes.blocked.map((task) => (
          <li key={task.id}>
            <Row task={task} onOpen={onOpenTask} projectName={projectName}>
              {task.assignee !== null && <span>asked by {task.assignee}</span>}
            </Row>
          </li>
        ))}
      </Lane>

      <Lane title="Finished" count={finishedTotal} hint="Nothing finished yet.">
        {finished.map((task) => (
          <li key={task.id}>
            <Row task={task} onOpen={onOpenTask} projectName={projectName}>
              <span>
                {task.status === "cancelled" ? "cancelled" : (task.claimed_by ?? "done")},{" "}
                {timeAgo(task.updated_at, now)}
              </span>
            </Row>
          </li>
        ))}
        {lanes.finished.length > FINISHED_PREVIEW && (
          <li>
            <button type="button" className="link" onClick={() => setShowAllFinished(!showAllFinished)}>
              {showAllFinished ? "Show fewer" : `Show the latest ${lanes.finished.length}`}
            </button>
          </li>
        )}
        {showAllFinished && finishedTotal > lanes.finished.length && (
          <li className="fine">
            Showing the {lanes.finished.length} most recent of {finishedTotal}. Older tasks are kept; an agent
            can read them with get_task.
          </li>
        )}
      </Lane>
    </div>
  );
};
