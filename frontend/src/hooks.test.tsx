import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { Modal } from "./hooks";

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
