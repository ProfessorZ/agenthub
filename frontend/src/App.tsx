import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";

import { ApiError, createApi } from "./api";
import type { Project } from "./api";
import { Board } from "./components/Board";
import { AgentTokensDialog } from "./components/AgentTokens";
import { NewProjectDialog, NewTaskDialog } from "./components/Forms";
import { NeedsYou } from "./components/NeedsYou";
import { Office } from "./components/Office";
import { Messages, Notes, Rail } from "./components/Panels";
import { TaskDrawer } from "./components/TaskDrawer";
import { TeamMemberDialog } from "./components/TeamMember";
import { ApiProvider, ErrorText, REFRESH_MS, useAction, useApi, useQuestionAlerts } from "./hooks";
import type { AlertControls } from "./hooks";

const TOKEN_KEY = "agenthub.token";
const TOKEN_FRAGMENT = "#token=";
const PROJECT_FRAGMENT = "#/p/";

type Tab = "board" | "office" | "messages" | "notes";
const TABS: { id: Tab; label: string }[] = [
  { id: "board", label: "Tasks" },
  { id: "office", label: "Office" },
  { id: "messages", label: "Messages" },
  { id: "notes", label: "Notes" },
];

/** Read the token from the link printed by `agenthub serve`, then from storage. */
const initialToken = (): string => {
  if (window.location.hash.startsWith(TOKEN_FRAGMENT)) {
    const token = decodeURIComponent(window.location.hash.slice(TOKEN_FRAGMENT.length));
    window.localStorage.setItem(TOKEN_KEY, token);
    // Drop the secret from the address bar and history once it is stored.
    window.history.replaceState(null, "", window.location.pathname);
    return token;
  }
  return window.localStorage.getItem(TOKEN_KEY) ?? "";
};

const projectFromHash = (): string | null =>
  window.location.hash.startsWith(PROJECT_FRAGMENT)
    ? decodeURIComponent(window.location.hash.slice(PROJECT_FRAGMENT.length))
    : null;

const SignIn = ({ onToken, rejected }: { onToken: (token: string) => void; rejected: boolean }) => {
  const [value, setValue] = useState("");
  return (
    <main className="signin">
      <h1>Agenthub</h1>
      <p>
        Paste the board's access token. Print it on the machine running the server with{" "}
        <code>agenthub token</code>.
      </p>
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault();
          if (value.trim()) onToken(value.trim());
        }}
      >
        <label>
          Access token
          <input
            type="password"
            autoComplete="off"
            value={value}
            onChange={(event) => setValue(event.target.value)}
            autoFocus
          />
        </label>
        <button type="submit">Open the board</button>
        <ErrorText message={rejected ? "That token was not accepted. Check it and try again." : null} />
      </form>
    </main>
  );
};

interface SidebarProps {
  projects: Project[];
  selected: string | null;
  alerts: AlertControls;
  onSelect: (projectId: string | null) => void;
  onNewProject: () => void;
  onSignOut: () => void;
}

const Sidebar = ({ projects, selected, alerts, onSelect, onNewProject, onSignOut }: SidebarProps) => (
  <nav className="sidebar" aria-label="Projects">
    <p className="wordmark">Agenthub</p>
    <ul className="plain">
      <li>
        <button
          type="button"
          className="nav-item"
          aria-current={selected === null ? "page" : undefined}
          onClick={() => onSelect(null)}
        >
          <span>All projects</span>
        </button>
      </li>
      {projects.map((project) => {
        const running = project.task_counts.in_progress;
        const queued = project.task_counts.queued;
        return (
          <li key={project.id}>
            <button
              type="button"
              className="nav-item"
              aria-current={selected === project.id ? "page" : undefined}
              onClick={() => onSelect(project.id)}
            >
              <span>{project.name}</span>
              <span className="nav-meta">
                {project.open_questions > 0 && (
                  <span className="flag" title={`${project.open_questions} waiting on you`}>
                    {project.open_questions}
                  </span>
                )}
                <span>
                  {running > 0 ? `${running} running` : `${queued} queued`}
                </span>
              </span>
            </button>
          </li>
        );
      })}
    </ul>
    <button type="button" className="secondary" onClick={onNewProject}>
      Add project
    </button>
    <div className="sidebar-foot">
      {alerts.supported && (
        <button
          type="button"
          className="quiet alerts-toggle"
          aria-pressed={alerts.enabled}
          disabled={alerts.denied}
          onClick={() => void alerts.toggle()}
        >
          {alerts.denied
            ? "Desktop alerts blocked"
            : alerts.enabled
              ? "Desktop alerts: On"
              : "Desktop alerts: Off"}
        </button>
      )}
      <button type="button" className="quiet signout" onClick={onSignOut}>
        Sign out
      </button>
    </div>
  </nav>
);

interface ProjectHeaderProps {
  project: Project | null;
  onNewTask: () => void;
  onArchived: () => void;
}

const ProjectHeader = ({ project, onNewTask, onArchived }: ProjectHeaderProps) => {
  const api = useApi();
  const archive = useAction((id: string) => api.archiveProject(id), onArchived);
  return (
    <header className="project-head">
      <div>
        <h1>{project?.name ?? "All projects"}</h1>
        {project !== null && project.description && <p className="lede">{project.description}</p>}
        {project !== null && (
          <p className="fine">
            {project.repo_url !== null && <code>{project.repo_url}</code>} Agents refer to this project as{" "}
            <code>{project.id}</code>.{" "}
            <button
              type="button"
              className="link"
              disabled={archive.pending}
              onClick={() => {
                if (window.confirm(`Archive “${project.name}”? It leaves the board; nothing is deleted.`)) {
                  archive.run(project.id);
                }
              }}
            >
              Archive project
            </button>
          </p>
        )}
        <ErrorText message={archive.error} />
      </div>
      <button type="button" onClick={onNewTask}>
        Queue a task
      </button>
    </header>
  );
};

interface ShellProps {
  onSignOut: () => void;
  /** The server refused the stored token. */
  onRejected: () => void;
}

const Shell = ({ onSignOut, onRejected }: ShellProps) => {
  const api = useApi();
  const [projectId, setProjectId] = useState<string | null>(projectFromHash);
  const [tab, setTab] = useState<Tab>("board");
  const [openTask, setOpenTask] = useState<number | null>(null);
  const [openMember, setOpenMember] = useState<string | null>(null);
  const sections = useRef<HTMLElement>(null);
  const [dialog, setDialog] = useState<"task" | "project" | "tokens" | null>(null);

  useEffect(() => {
    const onHash = () => setProjectId(projectFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const select = (id: string | null) => {
    window.location.hash = id === null ? "" : `${PROJECT_FRAGMENT}${encodeURIComponent(id)}`;
    setProjectId(id);
  };

  const live = { refetchInterval: REFRESH_MS };
  const me = useQuery({ queryKey: ["me"], queryFn: api.me });
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects, ...live });
  const openTasks = useQuery({
    queryKey: ["tasks", "open", projectId],
    queryFn: () => api.openTasks(projectId),
    ...live,
  });
  const finishedTasks = useQuery({
    queryKey: ["tasks", "finished", projectId],
    queryFn: () => api.finishedTasks(projectId),
    ...live,
  });
  const questions = useQuery({
    queryKey: ["questions", "all"],
    queryFn: () => api.openQuestions(null),
    ...live,
  });
  const messages = useQuery({
    queryKey: ["messages", projectId],
    queryFn: () => api.messages(projectId),
    ...live,
  });
  const agents = useQuery({ queryKey: ["agents"], queryFn: api.agents, ...live });
  const events = useQuery({ queryKey: ["events", projectId], queryFn: () => api.events(projectId), ...live });

  // Every query is checked: if only the questions failed to load, the
  // needs-you band would vanish silently, and it is the owner's only alarm.
  const failure =
    projects.error ??
    openTasks.error ??
    finishedTasks.error ??
    questions.error ??
    messages.error ??
    agents.error ??
    events.error;
  useEffect(() => {
    if (failure instanceof ApiError && failure.status === 401) onRejected();
  }, [failure, onRejected]);

  const known = projects.data?.some((candidate) => candidate.id === projectId) ?? true;
  useEffect(() => {
    // A bookmarked or archived project no longer exists on the board; fall
    // back to the overview instead of showing its tasks under a wrong title.
    if (projectId !== null && !known) select(null);
  }, [projectId, known]);

  const projectList = projects.data ?? [];
  const project = projectList.find((candidate) => candidate.id === projectId) ?? null;
  const openList = openTasks.data ?? [];
  const taskList = [...openList, ...(finishedTasks.data ?? [])];
  const allQuestions = questions.data ?? [];
  const visibleQuestions =
    projectId === null ? allQuestions : allQuestions.filter((item) => item.project_id === projectId);
  const alerts = useQuestionAlerts(questions.data, project?.name ?? null);
  const finishedTotal = (project === null ? projectList : [project]).reduce(
    (total, each) => total + each.task_counts.done + each.task_counts.cancelled,
    0,
  );
  const nameOf = (id: string) => projectList.find((candidate) => candidate.id === id)?.name ?? id;
  const newTask = () => setDialog(projectList.length === 0 ? "project" : "task");

  return (
    <div className="shell">
      <Sidebar
        projects={projectList}
        selected={projectId}
        alerts={alerts}
        onSelect={select}
        onNewProject={() => setDialog("project")}
        onSignOut={onSignOut}
      />
      <main className="main">
        {failure !== null && <ErrorText message={failure.message} />}
        <ProjectHeader project={project} onNewTask={newTask} onArchived={() => select(null)} />
        <NeedsYou
          questions={visibleQuestions}
          tasks={taskList}
          projects={projectList}
          onOpenTask={setOpenTask}
        />
        <nav ref={sections} className="tabs" aria-label="Project sections">
          {TABS.map(({ id, label }) => (
            <button
              key={id}
              type="button"
              aria-current={tab === id ? "page" : undefined}
              onClick={() => setTab(id)}
            >
              {label}
            </button>
          ))}
        </nav>
        {tab === "board" && projectList.length === 0 && projects.isSuccess && (
          <div className="blank">
            <h3>Start with a project</h3>
            <p>A project groups the tasks, notes and messages for one codebase.</p>
            <button type="button" onClick={() => setDialog("project")}>
              Add project
            </button>
          </div>
        )}
        {tab === "board" && projectList.length > 0 && openTasks.isSuccess && finishedTasks.isSuccess && (
          <Board
            tasks={taskList}
            finishedTotal={finishedTotal}
            leaseMinutes={me.data?.lease_minutes ?? 30}
            projectName={projectId === null ? nameOf : null}
            onOpenTask={setOpenTask}
            onNewTask={newTask}
          />
        )}
        {/* Waits for all four: without the questions, a parked agent would look idle. */}
        {tab === "office" && projects.isSuccess && agents.isSuccess && openTasks.isSuccess && questions.isSuccess && (
          <Office
            // Another project is another office: nobody walks from the one to the other.
            key={projectId ?? ""}
            agents={agents.data}
            tasks={openTasks.data}
            questions={questions.data}
            project={project}
            onOpenTask={setOpenTask}
            onOpenMember={setOpenMember}
            onConnect={() => setDialog("tokens")}
          />
        )}
        {tab === "messages" && (
          <Messages
            messages={messages.data ?? []}
            agents={agents.data ?? []}
            projectId={projectId}
            owner={me.data?.owner ?? "owner"}
            onOpenTask={setOpenTask}
          />
        )}
        {tab === "notes" && <Notes projectId={projectId} />}
      </main>
      <Rail
        agents={agents.data ?? []}
        events={events.data ?? []}
        onOpenTask={setOpenTask}
        onManageTokens={() => setDialog("tokens")}
      />

      {openTask !== null && (
        <TaskDrawer
          key={openTask}
          taskId={openTask}
          availableTasks={openList}
          onClose={() => setOpenTask(null)}
          onOpenTask={setOpenTask}
        />
      )}
      {openMember !== null && (
        <TeamMemberDialog
          memberId={openMember}
          agents={agents.data ?? []}
          tasks={openList}
          questions={allQuestions}
          onClose={() => setOpenMember(null)}
          onRemoved={() => {
            // The dialog hands focus back to the desk, which is about to go too.
            // Closed first, because nothing behind an open dialog can take focus.
            flushSync(() => setOpenMember(null));
            sections.current?.querySelector<HTMLElement>("[aria-current]")?.focus();
          }}
          onOpenTask={(taskId) => {
            // One at a time: closing the task then leads back to the member's desk.
            setOpenMember(null);
            setOpenTask(taskId);
          }}
        />
      )}
      {dialog === "task" && (
        <NewTaskDialog
          projects={projectList}
          projectId={projectId}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog === "tokens" && <AgentTokensDialog agents={agents.data ?? []} onClose={() => setDialog(null)} />}
      {dialog === "project" && <NewProjectDialog onClose={() => setDialog(null)} onCreated={select} />}
    </div>
  );
};

/** Root component: asks for the access token, then shows the board. */
export const App = () => {
  const [token, setToken] = useState(initialToken);
  const [rejected, setRejected] = useState(false);
  const api = useMemo(() => createApi(token), [token]);

  useEffect(() => {
    // Opening the sign-in link while the board is already loaded only changes
    // the fragment; without this the page would stay on the sign-in screen.
    const onHash = () => {
      if (!window.location.hash.startsWith(TOKEN_FRAGMENT)) return;
      setRejected(false);
      setToken(initialToken());
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const leave = (wasRejected: boolean) => {
    window.localStorage.removeItem(TOKEN_KEY);
    // Only a refused token is an error; signing out on purpose is not.
    setRejected(wasRejected);
    setToken("");
  };

  if (token === "") {
    return (
      <SignIn
        rejected={rejected}
        onToken={(value) => {
          window.localStorage.setItem(TOKEN_KEY, value);
          setRejected(false);
          setToken(value);
        }}
      />
    );
  }
  return (
    <ApiProvider value={api}>
      <Shell
        onSignOut={() => leave(false)}
        onRejected={() => leave(true)}
      />
    </ApiProvider>
  );
};
