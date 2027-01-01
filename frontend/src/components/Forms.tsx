import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import type { Priority, Project } from "../api";
import { ErrorText, Modal, useAction, useApi } from "../hooks";

const PRIORITIES: Priority[] = ["low", "normal", "high", "urgent"];

interface NewTaskProps {
  projects: Project[];
  /** Project preselected from the current view, if any. */
  projectId: string | null;
  onClose: () => void;
}

/** Dialog for queueing a task. */
export const NewTaskDialog = ({ projects, projectId, onClose }: NewTaskProps) => {
  const api = useApi();
  // The preselected project may have been archived since the view was opened.
  const preselected = projects.some((option) => option.id === projectId) ? projectId : null;
  const [project, setProject] = useState(preselected ?? projects[0]?.id ?? "");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [priority, setPriority] = useState<Priority>("normal");
  const [assignee, setAssignee] = useState("");
  const [dependsOn, setDependsOn] = useState<number[]>([]);
  const create = useAction(
    () =>
      api.createTask({
        project_id: project,
        title,
        description,
        priority,
        assignee: assignee.trim() || null,
        depends_on: dependsOn,
      }),
    onClose,
  );
  // Prerequisites are loaded for the project chosen in this dialog, which need
  // not be the one the board is currently showing.
  const candidates =
    useQuery({
      queryKey: ["tasks", "open", project],
      queryFn: () => api.openTasks(project),
      enabled: project !== "",
    }).data ?? [];

  return (
    <Modal title="Queue a task" onClose={onClose}>
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault();
          create.run(undefined);
        }}
      >
        <label>
          Project
          <select
            value={project}
            onChange={(event) => {
              setProject(event.target.value);
              // Selections from the previous project would be submitted unseen.
              setDependsOn([]);
            }}
            required
          >
            {projects.map((option) => (
              <option key={option.id} value={option.id}>
                {option.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Title
          <input
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="Add rate limiting to the upload endpoint"
            required
            autoFocus
          />
        </label>
        <label>
          Brief
          <textarea
            rows={6}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            placeholder="What done looks like, which files matter, and any constraints. The agent that picks this up starts with no other context."
          />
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
            Reserve for
            <input value={assignee} onChange={(event) => setAssignee(event.target.value)} placeholder="Anyone" />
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
              {candidates.map((task) => (
                <option key={task.id} value={task.id}>
                  #{task.id} {task.title}
                </option>
              ))}
            </select>
          </label>
        )}
        <div className="row">
          <button type="submit" disabled={create.pending || !project}>
            Queue task
          </button>
        </div>
        <ErrorText message={create.error} />
      </form>
    </Modal>
  );
};

interface NewProjectProps {
  onClose: () => void;
  onCreated: (projectId: string) => void;
}

/** Dialog for adding a project to the board. */
export const NewProjectDialog = ({ onClose, onCreated }: NewProjectProps) => {
  const api = useApi();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [repoUrl, setRepoUrl] = useState("");
  const create = useAction(async () => {
    const project = await api.createProject({ name, description, repo_url: repoUrl.trim() || null });
    onCreated(project.id);
  }, onClose);

  return (
    <Modal title="Add a project" onClose={onClose}>
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault();
          create.run(undefined);
        }}
      >
        <label>
          Name
          <input value={name} onChange={(event) => setName(event.target.value)} required autoFocus />
        </label>
        <label>
          What it is
          <textarea
            rows={3}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            placeholder="One or two sentences an agent can orient on."
          />
        </label>
        <label>
          Repository
          <input
            value={repoUrl}
            onChange={(event) => setRepoUrl(event.target.value)}
            placeholder="URL or local path (optional)"
            aria-describedby="repository-use"
          />
        </label>
        <p id="repository-use" className="fine">
          Agents in a folder named after the project or its repository show up in this project’s office.
        </p>
        <div className="row">
          <button type="submit" disabled={create.pending}>
            Add project
          </button>
        </div>
        <ErrorText message={create.error} />
      </form>
    </Modal>
  );
};
