import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { Prose } from "./Prose";

const LONG = "Short summary of the ask.\n\nWhat I checked:\n- `git log` is empty\n- no stashes\n\nOptions follow.";

describe("Prose", () => {
  it("renders lists, inline code and bold as formatting, not raw markers", () => {
    // Act
    const { container } = render(<Prose text={"Done:\n- ran `pytest`\n- **all** green"} />);

    // Assert
    expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toEqual(["ran pytest", "all green"]);
    expect(container.querySelector("code")).toHaveTextContent("pytest");
    expect(container.querySelector("strong")).toHaveTextContent("all");
    expect(container.textContent).not.toContain("`");
  });

  it("never turns agent text into markup", () => {
    // Act
    const { container } = render(<Prose text={"<img src=x onerror=alert(1)> **<b>hi</b>**"} />);

    // Assert
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("b")).toBeNull();
    expect(container.textContent).toContain("<img src=x onerror=alert(1)>");
  });

  it("can show only the first paragraph until asked for the rest", async () => {
    // Arrange
    const { container } = render(<Prose text={LONG} collapsible="Show the full question" />);
    const before = container.textContent;

    // Act
    await userEvent.click(screen.getByRole("button", { name: "Show the full question" }));

    // Assert
    expect(before).toContain("Short summary of the ask.");
    expect(before).not.toContain("no stashes");
    expect(container.textContent).toContain("no stashes");
    expect(screen.getByRole("button", { name: "Show less" })).toHaveAttribute("aria-expanded", "true");
  });

  it("numbers a list from where the author started it", () => {
    // Act
    const { container } = render(<Prose text={"Intro\n\n3. third option"} />);

    // Assert
    expect(container.querySelector("ol")).toHaveAttribute("start", "3");
  });

  it("shows fenced code as a block, markers and all", () => {
    // Act
    const { container } = render(<Prose text={"```\n- keep\n```"} />);

    // Assert
    expect(container.querySelector("pre code")).toHaveTextContent("- keep");
    expect(screen.queryByRole("listitem")).toBeNull();
  });

  it("also collapses one long paragraph, so the buttons stay close", () => {
    // Act
    render(<Prose text={"Words go on. ".repeat(60)} collapsible="Show the full question" />);

    // Assert
    expect(screen.getByRole("button", { name: "Show the full question" })).toHaveAttribute("aria-expanded", "false");
  });

  it("does not offer to expand text that is already short", () => {
    // Act
    render(<Prose text={"One line.\n\nAnother."} collapsible="Show the full question" />);

    // Assert
    expect(screen.queryByRole("button")).toBeNull();
  });
});
