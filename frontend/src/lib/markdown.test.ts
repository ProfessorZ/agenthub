import { describe, expect, it } from "vitest";

import { parseMarkdown } from "./markdown";

describe("parseMarkdown", () => {
  it("returns nothing for empty text", () => {
    // Act / Assert
    expect(parseMarkdown("")).toEqual([]);
    expect(parseMarkdown("  \n\n ")).toEqual([]);
  });

  it("splits paragraphs on blank lines and keeps line breaks inside them", () => {
    // Act
    const blocks = parseMarkdown("First line\nsecond line\n\nNext paragraph");

    // Assert
    expect(blocks).toEqual([
      {
        kind: "paragraph",
        lines: [[{ kind: "text", text: "First line" }], [{ kind: "text", text: "second line" }]],
      },
      { kind: "paragraph", lines: [[{ kind: "text", text: "Next paragraph" }]] },
    ]);
  });

  it("reads dash and numbered lines as lists, even right after a paragraph line", () => {
    // Act
    const blocks = parseMarkdown("Checked:\n- one\n* two\n\n1. first\n2) second");

    // Assert
    expect(blocks).toEqual([
      { kind: "paragraph", lines: [[{ kind: "text", text: "Checked:" }]] },
      {
        kind: "list",
        ordered: false,
        items: [[{ kind: "text", text: "one" }], [{ kind: "text", text: "two" }]],
      },
      {
        kind: "list",
        ordered: true,
        start: 1,
        items: [[{ kind: "text", text: "first" }], [{ kind: "text", text: "second" }]],
      },
    ]);
  });

  it("keeps option numbers when items are separated by blank lines", () => {
    // Act: the owner answers "option 2", so the numbers must survive.
    const blocks = parseMarkdown("1. keep it\n\n2. delete it\n\nPick one.");

    // Assert
    expect(blocks[0]).toEqual({
      kind: "list",
      ordered: true,
      start: 1,
      items: [[{ kind: "text", text: "keep it" }], [{ kind: "text", text: "delete it" }]],
    });
    expect(blocks).toHaveLength(2);
  });

  it("starts a numbered list at the number the author wrote", () => {
    // Act
    const blocks = parseMarkdown("1. first\nan aside\n2. second");

    // Assert
    expect(blocks[2]).toMatchObject({ kind: "list", ordered: true, start: 2 });
  });

  it("keeps fenced code verbatim, without reading lists inside it", () => {
    // Act
    const blocks = parseMarkdown("Run:\n```bash\n- not a list\n  indented\n```\nDone.");

    // Assert
    expect(blocks).toEqual([
      { kind: "paragraph", lines: [[{ kind: "text", text: "Run:" }]] },
      { kind: "code", text: "- not a list\n  indented" },
      { kind: "paragraph", lines: [[{ kind: "text", text: "Done." }]] },
    ]);
  });

  it("joins an indented continuation line onto the list item above it", () => {
    // Act
    const blocks = parseMarkdown("- a long item\n  that wraps");

    // Assert
    expect(blocks).toEqual([
      { kind: "list", ordered: false, items: [[{ kind: "text", text: "a long item that wraps" }]] },
    ]);
  });

  it("marks inline code and bold, leaving unmatched markers as text", () => {
    // Act
    const blocks = parseMarkdown("Run `git branch -d x` **now**, not `later");

    // Assert
    expect(blocks).toEqual([
      {
        kind: "paragraph",
        lines: [
          [
            { kind: "text", text: "Run " },
            { kind: "code", text: "git branch -d x" },
            { kind: "text", text: " " },
            { kind: "strong", text: "now" },
            { kind: "text", text: ", not `later" },
          ],
        ],
      },
    ]);
  });
});
