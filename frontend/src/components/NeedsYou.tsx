import { useState } from "react";

import type { Project, Question, Task } from "../api";
import { ErrorText, useAction, useApi, useNow } from "../hooks";
import { timeAgo } from "../lib/format";

interface NeedsYouProps {
  questions: Question[];
  tasks: Task[];
  projects: Project[];
  onOpenTask: (taskId: number) => void;
}

interface QuestionCardProps {
  question: Question;
  task: Task | undefined;
  projectName: string;
  onOpenTask: (taskId: number) => void;
}

const QuestionCard = ({ question, task, projectName, onOpenTask }: QuestionCardProps) => {
  const api = useApi();
  const now = useNow();
  const [answer, setAnswer] = useState("");
  const send = useAction((text: string) => api.answerQuestion(question.id, text));
  const isApproval = question.kind === "approval";
  // Approvals can be settled with one click; a typed note is added when present.
  const verdict = (word: string) => send.run(answer.trim() ? `${word}. ${answer.trim()}` : `${word}.`);

  return (
    <li className="ask">
      <p className="ask-meta">
        <strong>{question.asked_by}</strong> {isApproval ? "asks for approval" : "asks"} in{" "}
        {projectName}, {timeAgo(question.created_at, now)}
        {task !== undefined && (
          <>
            {" "}
            <button type="button" className="link" onClick={() => onOpenTask(task.id)}>
              #{task.id} {task.title}
            </button>
          </>
        )}
      </p>
      <p className="ask-body">{question.body}</p>
      <form
        className="ask-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (answer.trim()) send.run(answer);
        }}
      >
        <textarea
          aria-label={`Answer to ${question.asked_by}`}
          placeholder={isApproval ? "Add a note (optional)" : "Type your answer"}
          rows={2}
          value={answer}
          onChange={(event) => setAnswer(event.target.value)}
        />
        <div className="ask-actions">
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
          {question.blocking && task?.status === "blocked" && (
            <span className="ask-hint">The task is parked until you answer.</span>
          )}
        </div>
        <ErrorText message={send.error} />
      </form>
    </li>
  );
};

/** The one loud element on the board: questions only the owner can settle. */
export const NeedsYou = ({ questions, tasks, projects, onOpenTask }: NeedsYouProps) => {
  if (questions.length === 0) return null;
  const projectName = (id: string) => projects.find((project) => project.id === id)?.name ?? id;
  return (
    <section className="needs-you" aria-labelledby="needs-you-title">
      <h2 id="needs-you-title">
        {questions.length === 1 ? "One thing needs you" : `${questions.length} things need you`}
      </h2>
      <ul>
        {questions.map((question) => (
          <QuestionCard
            key={question.id}
            question={question}
            task={tasks.find((task) => task.id === question.task_id)}
            projectName={projectName(question.project_id)}
            onOpenTask={onOpenTask}
          />
        ))}
      </ul>
    </section>
  );
};
