import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import { ApiError, createApi } from "./api";
import type { Project } from "./api";
import { Board } from "./components/Board";
import { NewProjectDialog, NewTaskDialog } from "./components/Forms";
import { NeedsYou } from "./components/NeedsYou";
import { Messages, Notes, Rail } from "./components/Panels";
import { TaskDrawer } from "./components/TaskDrawer";
import { ApiProvider, ErrorText, REFRESH_MS, useAction, useApi } from "./hooks";

const TOKEN_KEY = "agenthub.token";
const TOKEN_FRAGMENT = "#token=";
const PROJECT_FRAGMENT = "#/p/";

type Tab = "board" | "messages" | "notes";
const TABS: { id: Tab; label: string }[] = [
  { id: "board", label: "Tasks" },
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
  onSelect: (projectId: string | null) => void;
  onNewProject: () => void;
  onSignOut: () => void;
}

const Sidebar = ({ projects, selected, onSelect, onNewProject, onSignOut }: SidebarProps) => (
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
    <button type="button" className="quiet signout" onClick={onSignOut}>
      Sign out
    </button>
  </nav>
);

const ProjectHeader = ({ project, onNewTask }: { project: Project | null; onNewTask: () => void }) => {
  const api = useApi();
  const archive = useAction((id: string) => api.archiveProject(id));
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

const Shell = ({ onSignOut }: { onSignOut: () => void }) => {
  const api = useApi();
  const [projectId, setProjectId] = useState<string | null>(projectFromHash);
  const [tab, setTab] = useState<Tab>("board");
  const [openTask, setOpenTask] = useState<number | null>(null);
  const [dialog, setDialog] = useState<"task" | "project" | null>(null);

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
  const tasks = useQuery({ queryKey: ["tasks", projectId], queryFn: () => api.tasks(projectId), ...live });
  const questions = useQuery({
    queryKey: ["questions", projectId],
    queryFn: () => api.openQuestions(projectId),
    ...live,
  });
  const messages = useQuery({
    queryKey: ["messages", projectId],
    queryFn: () => api.messages(projectId),
    ...live,
  });
  const agents = useQuery({ queryKey: ["agents"], queryFn: api.agents, ...live });
  const events = useQuery({ queryKey: ["events", projectId], queryFn: () => api.events(projectId), ...live });

  const failure = projects.error ?? tasks.error;
  useEffect(() => {
    if (failure instanceof ApiError && failure.status === 401) onSignOut();
  }, [failure, onSignOut]);

  const projectList = projects.data ?? [];
  const project = projectList.find((candidate) => candidate.id === projectId) ?? null;
  const taskList = tasks.data ?? [];
  const nameOf = (id: string) => projectList.find((candidate) => candidate.id === id)?.name ?? id;
  const newTask = () => setDialog(projectList.length === 0 ? "project" : "task");

  return (
    <div className="shell">
      <Sidebar
        projects={projectList}
        selected={projectId}
        onSelect={select}
        onNewProject={() => setDialog("project")}
        onSignOut={onSignOut}
      />
      <main className="main">
        {failure !== null && <ErrorText message={failure.message} />}
        <ProjectHeader project={project} onNewTask={newTask} />
        <NeedsYou
          questions={questions.data ?? []}
          tasks={taskList}
          projects={projectList}
          onOpenTask={setOpenTask}
        />
        <div className="tabs" role="tablist">
          {TABS.map(({ id, label }) => (
            <button key={id} type="button" role="tab" aria-selected={tab === id} onClick={() => setTab(id)}>
              {label}
            </button>
          ))}
        </div>
        {tab === "board" && projectList.length === 0 && projects.isSuccess && (
          <div className="blank">
            <h3>Start with a project</h3>
            <p>A project groups the tasks, notes and messages for one codebase.</p>
            <button type="button" onClick={() => setDialog("project")}>
              Add project
            </button>
          </div>
        )}
        {tab === "board" && projectList.length > 0 && tasks.isSuccess && (
          <Board
            tasks={taskList}
            leaseMinutes={me.data?.lease_minutes ?? 30}
            projectName={projectId === null ? nameOf : null}
            onOpenTask={setOpenTask}
            onNewTask={newTask}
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
      <Rail agents={agents.data ?? []} events={events.data ?? []} onOpenTask={setOpenTask} />

      {openTask !== null && (
        <TaskDrawer key={openTask} taskId={openTask} onClose={() => setOpenTask(null)} onOpenTask={setOpenTask} />
      )}
      {dialog === "task" && (
        <NewTaskDialog
          projects={projectList}
          projectId={projectId}
          openTasks={taskList.filter((task) => task.status !== "done" && task.status !== "cancelled")}
          onClose={() => setDialog(null)}
        />
      )}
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
        onSignOut={() => {
          window.localStorage.removeItem(TOKEN_KEY);
          setRejected(true);
          setToken("");
        }}
      />
    </ApiProvider>
  );
};
