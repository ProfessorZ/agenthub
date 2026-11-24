import { useState } from "react";

import type { Project, Question, Task } from "../api";
import { ErrorText, useAction, useApi, useNow } from "../hooks";
import { timeAgo } from "../lib/format";
import { Prose } from "./Prose";

interface NeedsYouProps {
  questions: Question[];
  tasks: Task[];
  projects: Project[];
  onOpenTask: (taskId: number) => void;
}

/** An answer the owner just gave, kept on screen after its card is gone. */
interface Sent {
  question: Question;
  task: Task | undefined;
  answer: string;
}

interface QuestionCardProps {
  question: Question;
  task: Task | undefined;
  projectName: string;
  onOpenTask: (taskId: number) => void;
  onAnswered: (sent: Sent) => void;
}

const QuestionCard = ({ question, task, projectName, onOpenTask, onAnswered }: QuestionCardProps) => {
  const api = useApi();
  const now = useNow();
  const [answer, setAnswer] = useState("");
  const send = useAction(async (text: string) => {
    await api.answerQuestion(question.id, text);
    onAnswered({ question, task, answer: text });
  });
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
      <Prose text={question.body} className="ask-body" collapsible="Show the full question" />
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

const firstLine = (text: string, max = 60): string => {
  const line = text.trim().split(/\r?\n/)[0] ?? "";
  return line.length > max ? `${line.slice(0, max - 1)}…` : line;
};

interface ConfirmationProps {
  sent: Sent;
  onDismiss: () => void;
}

/**
 * Names what was just answered. The card itself disappears on the next
 * refresh, so without this the owner cannot tell which question a click hit.
 */
const Confirmation = ({ sent, onDismiss }: ConfirmationProps) => (
  <p className="ask-sent" role="status">
    <span>
      Sent “{sent.answer}” to <strong>{sent.question.asked_by}</strong>{" "}
      {sent.task !== undefined ? `about #${sent.task.id} ${sent.task.title}` : `about “${firstLine(sent.question.body)}”`}.
    </span>
    <button type="button" className="link" onClick={onDismiss}>
      Dismiss
    </button>
  </p>
);

/** The one loud element on the board: questions only the owner can settle. */
export const NeedsYou = ({ questions, tasks, projects, onOpenTask }: NeedsYouProps) => {
  const [sent, setSent] = useState<Sent | null>(null);
  const confirmation = sent !== null && <Confirmation sent={sent} onDismiss={() => setSent(null)} />;
  // Once nothing is waiting the loud panel goes, but the receipt stays quietly.
  if (questions.length === 0) return confirmation || null;
  const projectName = (id: string) => projects.find((project) => project.id === id)?.name ?? id;
  return (
    <section className="needs-you" aria-labelledby="needs-you-title">
      <h2 id="needs-you-title">
        {questions.length === 1 ? "One thing needs you" : `${questions.length} things need you`}
      </h2>
      {confirmation}
      <ul>
        {questions.map((question) => (
          <QuestionCard
            key={question.id}
            question={question}
            task={tasks.find((task) => task.id === question.task_id)}
            projectName={projectName(question.project_id)}
            onOpenTask={onOpenTask}
            onAnswered={setSent}
          />
        ))}
      </ul>
    </section>
  );
};
