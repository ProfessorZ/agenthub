import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { Modal, useQuestionAlerts } from "./hooks";
import type { Question } from "./api";
import { aQuestion } from "./test/harness";

const Opener = () => {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Open
      </button>
      {open && (
        <Modal title="Details" onClose={() => setOpen(false)}>
          <p>Inside</p>
        </Modal>
      )}
    </>
  );
};

describe("Modal", () => {
  it("opens as a labelled dialog", () => {
    // Arrange / Act
    render(
      <Modal title="Details" onClose={vi.fn()}>
        <p>Inside</p>
      </Modal>,
    );

    // Assert
    expect(screen.getByRole("dialog", { name: "Details" })).toBeInTheDocument();
  });

  it("closes on a backdrop click but not on a click inside", () => {
    // Arrange
    const onClose = vi.fn();
    render(
      <Modal title="Details" onClose={onClose}>
        <p>Inside</p>
      </Modal>,
    );

    // Act
    fireEvent.click(screen.getByText("Inside"));
    const afterInside = onClose.mock.calls.length;
    fireEvent.click(screen.getByRole("dialog"));

    // Assert
    expect(afterInside).toBe(0);
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("returns focus to the control that opened it", async () => {
    // Arrange: keyboard users would otherwise be dropped at the top of the page.
    render(<Opener />);
    const opener = screen.getByRole("button", { name: "Open" });
    await userEvent.click(opener);

    // Act
    await userEvent.click(screen.getByRole("button", { name: "Close" }));

    // Assert
    expect(opener).toHaveFocus();
  });
});

const AlertHarness = ({
  questions,
  projectName,
}: {
  questions: Question[] | undefined;
  projectName: string | null;
}) => {
  const alerts = useQuestionAlerts(questions, projectName);
  return (
    <button type="button" onClick={() => void alerts.toggle()}>
      {alerts.enabled ? "On" : "Off"}
    </button>
  );
};

describe("useQuestionAlerts", () => {
  it("updates the browser title with open question counts and project name", () => {
    const { rerender, unmount } = render(
      <AlertHarness questions={[aQuestion({ id: 1 }), aQuestion({ id: 2 })]} projectName="Payments" />,
    );
    expect(document.title).toBe("(2) Payments | Agenthub");

    rerender(<AlertHarness questions={[]} projectName="Payments" />);
    expect(document.title).toBe("Payments | Agenthub");

    unmount();
    expect(document.title).toBe("Agenthub");
  });

  it("fires a desktop notification only for newly arriving questions when opted in", async () => {
    window.localStorage.setItem("agenthub.alerts", "on");
    const created: Array<{ title: string; body?: string }> = [];
    class FakeNotification {
      static permission: NotificationPermission = "granted";
      static requestPermission = vi.fn(async () => "granted" as NotificationPermission);
      onclick: (() => void) | null = null;
      close = vi.fn();
      constructor(title: string, options?: NotificationOptions) {
        created.push({ title, body: options?.body });
      }
    }
    vi.stubGlobal("Notification", FakeNotification);

    try {
      const first = aQuestion({ id: 1, asked_by: "alice", body: "Initial question" });
      const second = aQuestion({ id: 2, asked_by: "bob", kind: "approval", body: "Approve deploy?" });

      // Initial load must not fire alerts for already-open questions.
      const { rerender } = render(<AlertHarness questions={[first]} projectName={null} />);
      expect(created).toHaveLength(0);

      // A new question arriving afterwards triggers a notification.
      rerender(<AlertHarness questions={[first, second]} projectName={null} />);
      expect(created).toEqual([{ title: "bob asks for approval", body: "Approve deploy?" }]);
    } finally {
      vi.unstubAllGlobals();
      window.localStorage.removeItem("agenthub.alerts");
    }
  });
});
