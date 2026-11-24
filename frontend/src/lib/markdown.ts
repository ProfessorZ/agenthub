/**
 * A deliberately tiny Markdown reader for text agents write on the board.
 *
 * Agents format questions and handoffs with the few constructs they always
 * reach for: paragraphs, bullet and numbered lists, fenced code, `code` and
 * **bold**.
 * Supporting just those keeps the output a plain data structure that React
 * renders as text, so nothing an agent writes can ever become HTML.
 */

/** A run of text inside a line. */
export interface Inline {
  kind: "text" | "code" | "strong";
  text: string;
}

/** A paragraph keeps its line breaks: agents use them as soft structure. */
export interface Paragraph {
  kind: "paragraph";
  lines: Inline[][];
}

/** A bullet or numbered list; each item is one line of inline runs. */
export interface List {
  kind: "list";
  ordered: boolean;
  /** The number the author gave the first item, so "option 3" stays 3. */
  start?: number;
  items: Inline[][];
}

/** Fenced code, shown verbatim: commands and output keep their shape. */
export interface CodeBlock {
  kind: "code";
  text: string;
}

export type Block = Paragraph | List | CodeBlock;

const BULLET = /^\s*[-*]\s+(.*)$/;
const NUMBERED = /^\s*(\d+)[.)]\s+(.*)$/;
const CONTINUATION = /^\s{2,}\S/;
const FENCE = /^\s*```/;
const INLINE = /(`[^`]+`|\*\*[^*]+\*\*)/;

/**
 * Split one line into plain, code and bold runs.
 *
 * @param line - A single line of text.
 * @returns Its runs; markers without a partner stay as plain text.
 */
export const parseInline = (line: string): Inline[] =>
  line
    .split(INLINE)
    .filter((part) => part !== "")
    .map((part): Inline => {
      if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
        return { kind: "code", text: part.slice(1, -1) };
      }
      if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
        return { kind: "strong", text: part.slice(2, -2) };
      }
      return { kind: "text", text: part };
    });

interface ListLine {
  ordered: boolean;
  number: number;
  text: string;
}

const listLine = (line: string): ListLine | null => {
  const bullet = BULLET.exec(line);
  if (bullet !== null) return { ordered: false, number: 0, text: bullet[1] ?? "" };
  const numbered = NUMBERED.exec(line);
  if (numbered !== null) return { ordered: true, number: Number(numbered[1]), text: numbered[2] ?? "" };
  return null;
};

interface OpenList {
  ordered: boolean;
  start: number;
  items: string[];
}

/**
 * Turn agent-written text into blocks for display.
 *
 * @param text - Raw text from a question, handoff, note or message.
 * @returns Paragraphs, lists and code blocks in reading order.
 */
export const parseMarkdown = (text: string): Block[] => {
  const blocks: Block[] = [];
  // Raw item text is kept until the block ends, so continuation lines can be
  // joined before inline parsing sees them.
  let paragraph: string[] = [];
  let list: OpenList | null = null;
  let code: string[] | null = null;

  const flushParagraph = () => {
    if (paragraph.length > 0) blocks.push({ kind: "paragraph", lines: paragraph.map(parseInline) });
    paragraph = [];
  };
  const flushList = () => {
    if (list === null) return;
    const items = list.items.map(parseInline);
    blocks.push(
      list.ordered ? { kind: "list", ordered: true, start: list.start, items } : { kind: "list", ordered: false, items },
    );
    list = null;
  };

  for (const line of text.split(/\r?\n/)) {
    if (code !== null) {
      if (FENCE.test(line)) {
        blocks.push({ kind: "code", text: code.join("\n") });
        code = null;
      } else {
        code.push(line);
      }
      continue;
    }
    if (FENCE.test(line)) {
      flushParagraph();
      flushList();
      code = [];
      continue;
    }
    if (line.trim() === "") {
      // A blank line ends a paragraph but not a list: agents often space out
      // numbered options, and splitting them would restart the numbering.
      flushParagraph();
      continue;
    }
    const item = listLine(line);
    if (item !== null) {
      flushParagraph();
      if (list !== null && list.ordered !== item.ordered) flushList();
      list ??= { ordered: item.ordered, start: item.number, items: [] };
      list.items.push(item.text);
      continue;
    }
    if (list !== null && CONTINUATION.test(line)) {
      const last = list.items.length - 1;
      list.items[last] = `${list.items[last] ?? ""} ${line.trim()}`;
      continue;
    }
    flushList();
    paragraph.push(line);
  }
  // An unclosed fence still shows what it held rather than dropping it.
  if (code !== null) blocks.push({ kind: "code", text: code.join("\n") });
  flushParagraph();
  flushList();
  return blocks;
};
