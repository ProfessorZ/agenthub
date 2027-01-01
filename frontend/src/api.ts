/** Typed client for the Agenthub REST API. Shapes mirror the server's models. */

export type TaskStatus = "queued" | "in_progress" | "blocked" | "done" | "cancelled";
export type Priority = "low" | "normal" | "high" | "urgent";
export type NoteKind = "note" | "decision";
export type QuestionKind = "question" | "approval";

export interface Project {
  id: string;
  name: string;
  description: string;
  repo_url: string | null;
  status: "active" | "archived";
  created_at: string;
  task_counts: Record<TaskStatus, number>;
  open_questions: number;
  /** Lowercase folder names whose sessions and teams belong here: its id and its repository. */
  folders: string[];
}

export interface Agent {
  id: string;
  kind:
    | "claude"
    | "codex"
    | "chatgpt"
    | "cursor"
    | "copilot"
    | "gemini"
    | "opencode"
    | "antigravity"
    | "grok"
    | "human"
    | "other";
  description: string;
  current_project_id: string | null;
  first_seen_at: string;
  last_seen_at: string;
  online: boolean;
  current_task_ids: number[];
  /** Set while a session is open in an agent connected with `agenthub setup`. */
  session: AgentSession | null;
  /** Folder whose team it belongs to; null or absent for an agent that just visits. */
  team?: string | null;
  /** The last task it completed; absent on servers that don't report it. */
  last_result?: LastResult | null;
}

/** The last task an agent completed. */
export interface LastResult {
  task_id: number;
  title: string;
  finished_at: string;
}

/** Something a team member wrote down for whoever fills its role next. */
export interface Memory {
  id: number;
  agent: string;
  text: string;
  created_at: string;
}

/** What the tool that an agent used last is for. */
export type Activity = "edit" | "run" | "read" | "web" | "delegate";

/** `needs_you`: it shows a prompt in its own window, not a question on the board. */
export type SessionState = "working" | "idle" | "needs_you";

/** A subagent without a place in the team, there for one assignment. */
export interface Helper {
  id: string;
  /** Its type, such as "general-purpose". Several can have the same. */
  role: string;
  state: SessionState;
  started_at: string;
  last_event_at: string;
  activity: Activity | null;
}

/** An agent's open session, as its hooks report it. */
export interface AgentSession {
  state: SessionState;
  folder: string;
  started_at: string;
  last_event_at: string;
  activity: Activity | null;
  helpers: Helper[];
}

/** An agent that holds a personal token. The token itself is never listed. */
export interface AgentToken {
  agent: string;
  created_at: string;
}

/** A new personal token; the only response that ever carries the secret. */
export interface IssuedToken {
  agent: string;
  token: string;
}

export interface Task {
  id: number;
  project_id: string;
  title: string;
  description: string;
  status: TaskStatus;
  priority: Priority;
  created_by: string;
  assignee: string | null;
  /** Set when the reservation lapses on its own; null for a permanent one. */
  reserved_until: string | null;
  claimed_by: string | null;
  lease_expires_at: string | null;
  handoff: string | null;
  branch: string | null;
  pr_url: string | null;
  commit_sha: string | null;
  depends_on: number[];
  blocked_by: number[];
  ready: boolean;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface Message {
  id: number;
  project_id: string | null;
  task_id: number | null;
  sender: string;
  recipient: string | null;
  body: string;
  created_at: string;
}

export interface Question {
  id: number;
  project_id: string;
  task_id: number | null;
  asked_by: string;
  kind: QuestionKind;
  body: string;
  blocking: boolean;
  status: "open" | "answered" | "withdrawn";
  answer: string | null;
  answered_by: string | null;
  created_at: string;
  answered_at: string | null;
}

export interface Note {
  id: number;
  project_id: string;
  kind: NoteKind;
  title: string;
  body: string;
  author: string;
  created_at: string;
  updated_at: string;
}

export interface BoardEvent {
  id: number;
  project_id: string | null;
  task_id: number | null;
  actor: string;
  type: string;
  summary: string;
  created_at: string;
}

export interface TaskDetail {
  task: Task;
  questions: Question[];
  messages: Message[];
  events: BoardEvent[];
}

export interface Me {
  owner: string;
  lease_minutes: number;
}

export interface NewTask {
  project_id: string;
  title: string;
  description: string;
  priority: Priority;
  assignee: string | null;
  depends_on: number[];
}

export interface TaskEdit {
  title?: string;
  description?: string;
  priority?: Priority;
  /** An empty string removes the reservation. */
  assignee?: string;
  depends_on?: number[];
}

/** A failed API call; `status` 401 means the access token was rejected. */
export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

type QueryValue = string | number | boolean | readonly string[] | null | undefined;

/** Build a query string; null and undefined are left out, arrays repeat the key. */
const query = (params: Record<string, QueryValue>): string => {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined) continue;
    const values = typeof value === "object" ? value : [String(value)];
    for (const item of values) search.append(key, item);
  }
  const text = search.toString();
  return text === "" ? "" : `?${text}`;
};

const OPEN_STATUSES: readonly TaskStatus[] = ["queued", "in_progress", "blocked"];
const FINISHED_STATUSES: readonly TaskStatus[] = ["done", "cancelled"];

/** How many finished tasks the board loads; older ones stay in the database. */
export const FINISHED_LIMIT = 50;

// A member's name holds a slash, which would otherwise split it over two segments.
const agentPath = (id: string): string => `/api/agents/${encodeURIComponent(id)}`;

const errorMessage = async (response: Response): Promise<string> => {
  try {
    const body: unknown = await response.json();
    if (typeof body === "object" && body !== null && "detail" in body) {
      const { detail } = body as { detail: unknown };
      if (typeof detail === "string") return detail;
    }
  } catch {
    // Not JSON (for example a proxy error page); fall through to the status text.
  }
  return `The server answered ${response.status} ${response.statusText}.`;
};

/**
 * Build an API client bound to one access token.
 *
 * @param token - The board's access token, sent as a bearer credential.
 * @returns Functions for every endpoint the board uses.
 */
export const createApi = (token: string) => {
  const request = async <T>(path: string, method = "GET", body?: unknown): Promise<T> => {
    let response: Response;
    try {
      response = await fetch(path, {
        method,
        headers: {
          Authorization: `Bearer ${token}`,
          ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch {
      throw new ApiError(0, "Can't reach the Agenthub server. Check that it is running.");
    }
    if (!response.ok) throw new ApiError(response.status, await errorMessage(response));
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  };

  return {
    me: () => request<Me>("/api/me"),
    projects: () => request<Project[]>("/api/projects"),
    createProject: (project: { name: string; description: string; repo_url: string | null }) =>
      request<Project>("/api/projects", "POST", project),
    archiveProject: (id: string) =>
      request<Project>(`/api/projects/${id}`, "PATCH", { status: "archived" }),

    // Open and finished work are fetched separately: finished tasks pile up
    // forever, and one combined, capped list would eventually push open work
    // off the board without any sign that something is missing.
    openTasks: (projectId: string | null) =>
      request<Task[]>(`/api/tasks${query({ project_id: projectId, status: OPEN_STATUSES })}`),
    finishedTasks: (projectId: string | null) =>
      request<Task[]>(
        `/api/tasks${query({
          project_id: projectId,
          status: FINISHED_STATUSES,
          recent: true,
          limit: FINISHED_LIMIT,
        })}`,
      ),
    task: (id: number) => request<TaskDetail>(`/api/tasks/${id}`),
    createTask: (task: NewTask) => request<Task>("/api/tasks", "POST", task),
    updateTask: (id: number, edit: TaskEdit) => request<Task>(`/api/tasks/${id}`, "PATCH", edit),
    completeTask: (id: number, handoff: string) =>
      request<Task>(`/api/tasks/${id}/complete`, "POST", { handoff }),
    releaseTask: (id: number, handoff: string) =>
      request<Task>(`/api/tasks/${id}/release`, "POST", { handoff }),
    cancelTask: (id: number) => request<Task>(`/api/tasks/${id}/cancel`, "POST"),
    requeueTask: (id: number) => request<Task>(`/api/tasks/${id}/requeue`, "POST"),

    openQuestions: (projectId: string | null) =>
      request<Question[]>(`/api/questions${query({ status: "open", project_id: projectId })}`),
    answerQuestion: (id: number, answer: string) =>
      request<Question>(`/api/questions/${id}/answer`, "POST", { answer }),

    messages: (projectId: string | null) =>
      request<Message[]>(`/api/messages${query({ project_id: projectId, limit: 200 })}`),
    sendMessage: (message: {
      body: string;
      recipient: string | null;
      project_id: string | null;
      task_id: number | null;
    }) => request<Message>("/api/messages", "POST", message),

    notes: (projectId: string) => request<Note[]>(`/api/notes${query({ project_id: projectId })}`),
    addNote: (note: { project_id: string; title: string; body: string; kind: NoteKind }) =>
      request<Note>("/api/notes", "POST", note),
    updateNote: (id: number, edit: { title: string; body: string }) =>
      request<Note>(`/api/notes/${id}`, "PATCH", edit),
    deleteNote: (id: number) => request<void>(`/api/notes/${id}`, "DELETE"),

    agents: () => request<Agent[]>("/api/agents"),
    updateAgent: (id: string, edit: { description: string }) => request<Agent>(agentPath(id), "PATCH", edit),
    removeAgent: (id: string) => request<void>(agentPath(id), "DELETE"),
    memories: (agentId: string) => request<Memory[]>(`${agentPath(agentId)}/memories`),
    deleteMemory: (id: number) => request<void>(`/api/memories/${id}`, "DELETE"),
    agentTokens: () => request<AgentToken[]>("/api/agent-tokens"),
    issueAgentToken: (agent: string) => request<IssuedToken>("/api/agent-tokens", "POST", { agent }),
    revokeAgentToken: (agent: string) =>
      request<void>(`/api/agent-tokens/${encodeURIComponent(agent)}`, "DELETE"),
    events: (projectId: string | null) =>
      request<BoardEvent[]>(`/api/events${query({ project_id: projectId, limit: 60 })}`),
  };
};

export type Api = ReturnType<typeof createApi>;
