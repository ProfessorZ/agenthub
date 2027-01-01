import type { Task } from "../api";

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/**
 * Describe how long ago something happened, in the board's short form.
 *
 * @param iso - Timestamp from the server.
 * @param now - Reference time; injected so the output is testable.
 * @returns Text such as "just now", "12 min ago" or "2 d ago".
 */
export const timeAgo = (iso: string, now: Date = new Date()): string => {
  const elapsed = now.getTime() - new Date(iso).getTime();
  if (elapsed < MINUTE) return "just now";
  if (elapsed < HOUR) return `${Math.floor(elapsed / MINUTE)} min ago`;
  if (elapsed < DAY) return `${Math.floor(elapsed / HOUR)} h ago`;
  return `${Math.floor(elapsed / DAY)} d ago`;
};

/**
 * Flatten a text to one line and cut it short, for places without room for more.
 *
 * @param text - Text that may run over several lines.
 * @param max - Longest result, including the ellipsis.
 * @returns The start of the text on a single line.
 */
export const previewLine = (text: string, max = 120): string => {
  const flat = text.trim().replace(/\s+/g, " ");
  return flat.length <= max ? flat : `${flat.slice(0, max - 1)}…`;
};

/**
 * Share of a task's lease that is still left, for the draining lease bar.
 *
 * @param expiresAt - When the claim lapses, or null if the task is not claimed.
 * @param leaseMinutes - Full lease length configured on the server.
 * @param now - Reference time.
 * @returns A number from 0 (lapsed) to 1 (just renewed).
 */
export const leaseFraction = (
  expiresAt: string | null,
  leaseMinutes: number,
  now: Date = new Date(),
): number => {
  if (expiresAt === null || leaseMinutes <= 0) return 0;
  const left = new Date(expiresAt).getTime() - now.getTime();
  return Math.min(1, Math.max(0, left / (leaseMinutes * MINUTE)));
};

/** Whole minutes until a lease lapses, never negative. */
export const minutesLeft = (expiresAt: string | null, now: Date = new Date()): number => {
  if (expiresAt === null) return 0;
  return Math.max(0, Math.ceil((new Date(expiresAt).getTime() - now.getTime()) / MINUTE));
};

export interface Lanes {
  /** Queued and claimable now, in the order agents will receive them. */
  ready: Task[];
  /** Queued but held back by unfinished prerequisite tasks. */
  waiting: Task[];
  inProgress: Task[];
  /** Parked until the owner answers a question. */
  blocked: Task[];
  /** Done and cancelled, most recently changed first. */
  finished: Task[];
}

/**
 * Sort tasks into the lanes shown on the board.
 *
 * The server returns tasks in queue order (priority, then age); that order is
 * kept within each lane except for finished work, which reads newest first.
 *
 * @param tasks - Tasks as returned by the API.
 * @returns The tasks split by lane.
 */
export const sortIntoLanes = (tasks: readonly Task[]): Lanes => {
  const queued = tasks.filter((task) => task.status === "queued");
  const finished = tasks
    .filter((task) => task.status === "done" || task.status === "cancelled")
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  return {
    ready: queued.filter((task) => task.ready),
    waiting: queued.filter((task) => !task.ready),
    inProgress: tasks.filter((task) => task.status === "in_progress"),
    blocked: tasks.filter((task) => task.status === "blocked"),
    finished,
  };
};

/**
 * Whether a link supplied by an agent is safe to render as a clickable link.
 *
 * Only plain web links qualify; a `javascript:` or `data:` URL would run in
 * the owner's session. The server rejects those too, so this is a second line
 * of defence for rows written before that check existed.
 */
export const isWebUrl = (value: string | null): value is string =>
  value !== null && /^https?:\/\/\S+$/i.test(value);

export const STATUS_LABEL: Record<Task["status"], string> = {
  queued: "Queued",
  in_progress: "In progress",
  blocked: "Waiting on you",
  done: "Done",
  cancelled: "Cancelled",
};
