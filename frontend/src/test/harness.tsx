import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { RenderResult } from "@testing-library/react";
import type { ReactElement, ReactNode } from "react";

import type { Agent, AgentSession, Api, Helper, Memory, Project, Question, Task, TaskDetail } from "../api";
import { ApiProvider } from "../hooks";

/** The moment tests pin the clock to, so relative times are predictable. */
export const NOW = new Date("2026-01-01T12:00:00Z");

/**
 * Build an API client from only the calls a test expects.
 *
 * Any other call rejects, so a component reaching for an endpoint the test
 * did not anticipate fails loudly instead of hanging on a missing mock.
 */
export const fakeApi = (calls: Partial<Api>): Api =>
  new Proxy(calls as Api, {
    get: (target, key, receiver) =>
      Reflect.has(target, key)
        ? (Reflect.get(target, key, receiver) as unknown)
        : () => Promise.reject(new Error(`Unexpected API call: ${String(key)}`)),
  });

/** Render a component with the API client and query cache the board provides. */
export const renderWithApi = (ui: ReactElement, calls: Partial<Api> = {}): RenderResult => {
  // Retries would only delay the error states the tests want to see.
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const api = fakeApi(calls);
  // A wrapper rather than inline providers, so `rerender` keeps them too.
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>
      <ApiProvider value={api}>{children}</ApiProvider>
    </QueryClientProvider>
  );
  return render(ui, { wrapper });
};

export const aTask = (overrides: Partial<Task> = {}): Task => ({
  id: 1,
  project_id: "demo",
  title: "Write the docs",
  description: "",
  status: "queued",
  priority: "normal",
  created_by: "owner",
  assignee: null,
  reserved_until: null,
  claimed_by: null,
  lease_expires_at: null,
  handoff: null,
  branch: null,
  pr_url: null,
  commit_sha: null,
  depends_on: [],
  blocked_by: [],
  ready: true,
  created_at: "2026-01-01T10:00:00Z",
  updated_at: "2026-01-01T10:00:00Z",
  completed_at: null,
  ...overrides,
});

export const aQuestion = (overrides: Partial<Question> = {}): Question => ({
  id: 1,
  project_id: "demo",
  task_id: null,
  asked_by: "alice",
  kind: "question",
  body: "Which database should I use?",
  blocking: true,
  status: "open",
  answer: null,
  answered_by: null,
  created_at: "2026-01-01T11:00:00Z",
  answered_at: null,
  ...overrides,
});

export const anAgent = (overrides: Partial<Agent> = {}): Agent => ({
  id: "alice",
  kind: "claude",
  description: "",
  current_project_id: "demo",
  first_seen_at: "2026-01-01T09:00:00Z",
  last_seen_at: "2026-01-01T11:59:00Z",
  online: true,
  current_task_ids: [],
  session: null,
  ...overrides,
});

/** A team member whose role nobody fills at the moment. */
export const aMember = (overrides: Partial<Agent> = {}): Agent =>
  anAgent({
    id: "shop/qa-tester",
    description: "Tries finished work the way a user would.",
    current_project_id: null,
    last_seen_at: "2026-01-01T09:00:00Z",
    online: false,
    team: "shop",
    last_result: null,
    ...overrides,
  });

export const aMemory = (overrides: Partial<Memory> = {}): Memory => ({
  id: 1,
  agent: "shop/qa-tester",
  text: "The checkout tests need a seeded database.",
  created_at: "2026-01-01T10:00:00Z",
  ...overrides,
});

/** A session reported by an agent's hooks, busy a moment ago unless told otherwise. */
export const aSession = (overrides: Partial<AgentSession> = {}): AgentSession => ({
  state: "working",
  folder: "shop",
  started_at: "2026-01-01T11:00:00Z",
  last_event_at: "2026-01-01T11:59:30Z",
  activity: null,
  helpers: [],
  ...overrides,
});

export const aHelper = (overrides: Partial<Helper> = {}): Helper => ({
  id: "claude:h1",
  role: "general-purpose",
  state: "working",
  started_at: "2026-01-01T11:30:00Z",
  last_event_at: "2026-01-01T11:59:30Z",
  activity: null,
  ...overrides,
});

export const aProject = (overrides: Partial<Project> = {}): Project => ({
  id: "demo",
  name: "Demo",
  description: "",
  repo_url: null,
  status: "active",
  created_at: "2026-01-01T09:00:00Z",
  task_counts: { queued: 0, in_progress: 0, blocked: 0, done: 0, cancelled: 0 },
  open_questions: 0,
  folders: [overrides.id ?? "demo"],
  ...overrides,
});

export const aDetail = (task: Partial<Task> = {}, rest: Partial<TaskDetail> = {}): TaskDetail => ({
  task: aTask(task),
  questions: [],
  messages: [],
  events: [],
  ...rest,
});
