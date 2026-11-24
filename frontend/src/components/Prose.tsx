import { Fragment, useState } from "react";

import type { Block, Inline } from "../lib/markdown";
import { parseMarkdown } from "../lib/markdown";

/** Past this, a collapsible text hides everything after its first block. */
const LONG_CHARS = 400;
const LONG_BLOCKS = 2;

const Runs = ({ runs }: { runs: Inline[] }) => (
  <>
    {runs.map((run, index) => {
      if (run.kind === "code") return <code key={index}>{run.text}</code>;
      if (run.kind === "strong") return <strong key={index}>{run.text}</strong>;
      return <Fragment key={index}>{run.text}</Fragment>;
    })}
  </>
);

const BlockView = ({ block }: { block: Block }) => {
  if (block.kind === "code") {
    return (
      <pre>
        <code>{block.text}</code>
      </pre>
    );
  }
  if (block.kind === "list") {
    const items = block.items.map((runs, index) => (
      <li key={index}>
        <Runs runs={runs} />
      </li>
    ));
    return block.ordered ? <ol start={block.start}>{items}</ol> : <ul>{items}</ul>;
  }
  return (
    <p>
      {block.lines.map((runs, index) => (
        <Fragment key={index}>
          {index > 0 && <br />}
          <Runs runs={runs} />
        </Fragment>
      ))}
    </p>
  );
};

interface ProseProps {
  /** Text written by an agent or the owner. */
  text: string;
  /**
   * When set, long text shows only its first block, with a toggle carrying
   * this label. Agents lead with the gist, so that is what stays visible.
   */
  collapsible?: string;
  className?: string;
}

/** Agent-written text with light Markdown formatting, rendered as text only. */
export const Prose = ({ text, collapsible, className = "prose" }: ProseProps) => {
  const [expanded, setExpanded] = useState(false);
  const blocks = parseMarkdown(text);
  const isLong = blocks.length > LONG_BLOCKS || text.length > LONG_CHARS;
  const canCollapse = collapsible !== undefined && isLong;
  const collapsed = canCollapse && !expanded;
  const shown = collapsed ? blocks.slice(0, 1) : blocks;
  // A first block that is itself long (one wall of text) is cut off by
  // height, so the answer buttons stay close whatever shape the text has.
  const classes = collapsed ? `${className} clamped` : className;

  return (
    <div className={classes}>
      {shown.map((block, index) => (
        <BlockView key={index} block={block} />
      ))}
      {canCollapse && (
        <button
          type="button"
          className="link prose-toggle"
          aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? "Show less" : collapsible}
        </button>
      )}
    </div>
  );
};
