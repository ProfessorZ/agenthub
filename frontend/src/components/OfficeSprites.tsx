import type { ReactNode } from "react";

import type { Activity } from "../api";
import type { Look } from "../lib/looks";
import type { Facing } from "../lib/walk";

/**
 * Pixel art for the office, drawn as text: one character per pixel, a dot for
 * transparent. Colours are CSS variables, so that one drawing serves everyone.
 */
const INK: Record<string, string> = {
  o: "var(--px-outline)",
  h: "var(--hair)",
  k: "var(--skin)",
  s: "var(--shirt)",
  d: "color-mix(in srgb, var(--shirt) 76%, black)",
  p: "var(--trousers)",
  b: "var(--px-shoe)",
  c: "var(--px-chair)",
  n: "var(--chair)",
  w: "var(--px-mug)",
  a: "var(--signal)",
  i: "var(--signal-ink)",
  z: "var(--px-snooze)",
  g: "var(--leaf)",
  f: "color-mix(in srgb, var(--leaf) 70%, black)",
  t: "var(--px-pot)",
  r: "var(--px-heart)",
  m: "var(--px-cat)",
  q: "color-mix(in srgb, var(--px-cat) 72%, black)",
};

const BARE = "..............";

/** Heads as seen from the front, twelve rows each. From behind, hair covers the face. */
const HEADS: Record<Look["hairstyle"] | "cap", readonly string[]> = {
  short: [
    BARE,
    BARE,
    "....oooooo....",
    "...ohhhhhho...",
    "..ohhhhhhhho..",
    "..ohhhhhhhho..",
    "..ohkkkkkhho..",
    "..okkkkkkkko..",
    "..okkkkkkkko..",
    "..okkkkkkkko..",
    "...okkkkkko...",
    "....okkkko....",
  ],
  long: [
    BARE,
    BARE,
    "....oooooo....",
    "...ohhhhhho...",
    "..ohhhhhhhho..",
    ".ohhhhhhhhhho.",
    ".ohhkkkkkkhho.",
    ".ohhkkkkkkhho.",
    ".ohhkkkkkkhho.",
    ".ohhkkkkkkhho.",
    ".ohhokkkkohho.",
    ".ohhookkoohho.",
  ],
  bun: [
    ".....oooo.....",
    ".....ohho.....",
    "....oohhoo....",
    "...ohhhhhho...",
    "..ohhhhhhhho..",
    "..ohhhhhhhho..",
    "..ohkkkkkkho..",
    "..okkkkkkkko..",
    "..okkkkkkkko..",
    "..okkkkkkkko..",
    "...okkkkkko...",
    "....okkkko....",
  ],
  curly: [
    BARE,
    "...oooooooo...",
    "..ohhhhhhhho..",
    ".ohhhhhhhhhho.",
    ".ohhhhhhhhhho.",
    ".ohhhhhhhhhho.",
    ".ohhkkkkkkhho.",
    ".oohkkkkkkhoo.",
    "..okkkkkkkko..",
    "..okkkkkkkko..",
    "...okkkkkko...",
    "....okkkko....",
  ],
  // Subagents wear a cap in the colour of their team.
  cap: [
    BARE,
    BARE,
    "....oooooo....",
    "...osssssso...",
    "..osssssssso..",
    "..osssssssso..",
    ".oddddddddddo.",
    "..okkkkkkkko..",
    "..okkkkkkkko..",
    "..okkkkkkkko..",
    "...okkkkkko...",
    "....okkkko....",
  ],
};

const NECK_ROW = 10;

const headOf = (style: Look["hairstyle"] | "cap", isBack: boolean): readonly string[] =>
  isBack ? HEADS[style].map((row, y) => (y < NECK_ROW ? row.replaceAll("k", "h") : row)) : HEADS[style];

const TORSO = ["...osssssso...", "..osssssssso..", "..osdssssdso..", "..okdssssdko..", "..oooppppooo.."];
const LEGS = ["....oppppo....", "....opoopo....", "....opoopo....", "....oboobo....", "....oo..oo...."];
const STEP_LEFT = ["....oppppo....", "....opoopo....", "....opoobo....", "....obo.oo....", "....oo........"];
const STEP_RIGHT = ["....oppppo....", "....opoopo....", "....oboopo....", "....oo.obo....", "........oo...."];
const LAP = ["..oppppppppo..", "..oppo..oppo..", "..obbo..obbo..", "...oo....oo..."];

/** Shoulders above the back of an office chair. */
const IN_CHAIR = [
  "...osssssso...",
  "..osssssssso..",
  "..occcccccco..",
  "..onnnnnnnno..",
  "..occcccccco..",
  "..occcccccco..",
  "...oooooooo...",
  "......oo......",
  "....oooooo....",
];
const CHAIR = IN_CHAIR.slice(2);

const OWNER_HEIGHT = 17;

const QUESTION = [
  ".aaaaaaa.",
  "aaaiiiaaa",
  "aaiaaaiaa",
  "aaaaaiaaa",
  "aaaaiaaaa",
  "aaaaaaaaa",
  "aaaaiaaaa",
  ".aaaaaaa.",
  "..aa.....",
  "..a......",
];

const PROMPT = [
  ".aaaaaaa.",
  "aaaiiiaaa",
  "aaaiiiaaa",
  "aaaiiiaaa",
  "aaaaiaaaa",
  "aaaaaaaaa",
  "aaaaiaaaa",
  ".aaaaaaa.",
  "..aa.....",
  "..a......",
];

const SNOOZE = ["....zzzz", "......z.", ".....z..", "....zzzz", "zzz.....", "..z.....", ".z......", "zzz....."];

const HEART = [".rr.rr.", "rrrrrrr", "rrrrrrr", ".rrrrr.", "..rrr..", "...r..."];

const MUG = ["ooooo..", "owwwooo", "owwwo.o", "owwwooo", "ooooo.."];

const PLANT = [
  "...g...",
  ".g.g.g.",
  ".ggggg.",
  "ggfgfgg",
  ".gfgfg.",
  "..gfg..",
  "ooooooo",
  ".ottto.",
  ".ottto.",
  "..ooo..",
];

/** The office cat, facing right. */
const CAT = {
  sitting: [
    "...........o..o.",
    "..........omoomo",
    "o.........ommmmo",
    "mo........omimio",
    "omo..ooooooommmo",
    ".omoommmmmmmmoo.",
    "..ommmmmmmmmmo..",
    "...ommqmmmqmmo..",
    "...ommoommoomo..",
    "...ooo.oooo.oo..",
  ],
  asleep: [
    "................",
    "................",
    "................",
    ".........o..o...",
    "....oooooomomo..",
    "..oommmmmommmmo.",
    ".ommqmmqmmoiimo.",
    "ommmmmmmmmmmmmo.",
    "omqqqqqmmmmmmoo.",
    ".ooooooooooooo..",
  ],
};
const CAT_STEP = [
  ...CAT.sitting.slice(0, 8),
  "...omo.omo.omo..",
  "...oo...oo..oo..",
];

/** One SVG path per colour keeps a sprite to a handful of elements. */
const pathsOf = (rows: readonly string[]): [string, string][] => {
  const paths = new Map<string, string>();
  rows.forEach((row, y) => {
    for (const run of row.matchAll(/([^.])\1*/g)) {
      const key = run[0].charAt(0);
      paths.set(key, `${paths.get(key) ?? ""}M${run.index} ${y}h${run[0].length}v1h-${run[0].length}z`);
    }
  });
  return [...paths];
};

interface CanvasProps {
  width: number;
  height: number;
  className?: string;
  children: ReactNode;
}

/** An SVG measured in art pixels; `--px` in the stylesheet sets their size. */
const Canvas = ({ width, height, className, children }: CanvasProps) => (
  <svg
    className={className}
    viewBox={`0 0 ${width} ${height}`}
    style={{ width: `calc(var(--px) * ${width})`, height: `calc(var(--px) * ${height})` }}
    shapeRendering="crispEdges"
    aria-hidden="true"
  >
    {children}
  </svg>
);

const Pixels = ({ rows, x = 0, y = 0 }: { rows: readonly string[]; x?: number; y?: number }) => (
  <g transform={`translate(${x} ${y})`}>
    {pathsOf(rows).map(([key, path]) => (
      <path key={key} d={path} style={{ fill: INK[key] }} />
    ))}
  </g>
);

const Block = ({ at, fill }: { at: [x: number, y: number, width: number, height: number]; fill: string }) => (
  <rect x={at[0]} y={at[1]} width={at[2]} height={at[3]} style={{ fill }} />
);

/** Where the left and the right eye are, by where someone looks. */
const EYES: Record<Exclude<Facing, "up">, [number, number]> = { down: [4, 9], left: [3, 7], right: [6, 10] };

const Eyes = ({ facing, closed = false }: { facing: Facing; closed?: boolean }) => {
  if (facing === "up") return null;
  return EYES[facing].map((x) => (
    <Block key={x} at={closed ? [x - 1, 9, 2, 1] : [x, 8, 1, 2]} fill="var(--px-eye)" />
  ));
};

/** What someone's body is doing, whatever the reason. */
export type Pose = "typing" | "slumped" | "waiting" | "coffee" | "napping" | "walking";

interface PersonProps {
  pose: Pose;
  hairstyle: Look["hairstyle"];
  /** Subagents wear one. */
  cap?: boolean;
  facing?: Facing;
}

/** A coworker. Colours come from the variables that `Look` fills in. */
export const Person = ({ pose, hairstyle, cap = false, facing = "down" }: PersonProps) => {
  const style = cap ? "cap" : hairstyle;
  if (pose === "typing" || pose === "slumped") {
    return (
      <Canvas width={20} height={21} className={`person person-${pose}`}>
        {pose === "typing" && (
          <>
            <Block at={[2, 7, 2, 7]} fill="var(--shirt)" />
            <Block at={[16, 7, 2, 7]} fill="var(--shirt)" />
            <g className="hand hand-left">
              <Block at={[2, 5, 2, 2]} fill="var(--skin)" />
            </g>
            <g className="hand hand-right">
              <Block at={[16, 5, 2, 2]} fill="var(--skin)" />
            </g>
          </>
        )}
        <Pixels rows={IN_CHAIR} x={3} y={12} />
        <Pixels rows={headOf(style, true)} x={3} y={pose === "slumped" ? -1 : 0} />
      </Canvas>
    );
  }
  if (pose === "napping") {
    return (
      <Canvas width={20} height={21} className="person person-napping">
        <Pixels rows={[...TORSO.slice(0, 4), ...LAP]} x={3} y={12} />
        <Pixels rows={headOf(style, false)} x={3} y={1} />
        <g transform="translate(3 1)">
          <Eyes facing="down" closed />
        </g>
      </Canvas>
    );
  }
  return (
    <Canvas width={20} height={22} className={`person person-${pose}`}>
      <g transform="translate(3 0)">
        {pose === "walking" ? (
          <>
            <g className="step-left">
              <Pixels rows={STEP_LEFT} y={17} />
            </g>
            <g className="step-right">
              <Pixels rows={STEP_RIGHT} y={17} />
            </g>
          </>
        ) : (
          <Pixels rows={LEGS} y={17} />
        )}
        <Pixels rows={TORSO} y={12} />
        <Pixels rows={headOf(style, facing === "up")} />
        <Eyes facing={facing} />
        {/* A raised hand, as in class. */}
        {pose === "waiting" && (
          <>
            <Block at={[11, 13, 4, 2]} fill="var(--shirt)" />
            <Block at={[13, 7, 2, 6]} fill="var(--shirt)" />
            <Block at={[13, 5, 2, 2]} fill="var(--skin)" />
          </>
        )}
      </g>
      {pose === "coffee" && <Pixels rows={MUG} x={12} y={14} />}
    </Canvas>
  );
};

/** Raised by an agent with a question; amber because it is for the owner. */
export const QuestionBubble = () => (
  <Canvas width={9} height={10} className="bubble bubble-question">
    <Pixels rows={QUESTION} />
  </Canvas>
);

/** Raised by an agent with a prompt open in its own window; amber for the same reason. */
export const PromptBubble = () => (
  <Canvas width={9} height={10} className="bubble bubble-question">
    <Pixels rows={PROMPT} />
  </Canvas>
);

/** Shown over an agent that has gone silent, at its desk or on the sofa. */
export const SnoozeBubble = () => (
  <Canvas width={8} height={8} className="bubble bubble-snooze">
    <Pixels rows={SNOOZE} />
  </Canvas>
);

/** What the screen shows for each sort of work: a colour, and a shape for who can't tell colours. */
const SCREENS: Record<Activity | "other", ReactNode> = {
  other: (
    <>
      <Block at={[2, 2, 7, 1]} fill="var(--glow)" />
      <Block at={[4, 4, 10, 1]} fill="var(--glow-soft)" />
      <Block at={[4, 6, 6, 1]} fill="var(--glow)" />
    </>
  ),
  // Code, with a line being changed.
  edit: (
    <>
      <Block at={[2, 1, 6, 1]} fill="var(--glow-soft)" />
      <Block at={[4, 3, 9, 1]} fill="var(--glow)" />
      <Block at={[1, 5, 16, 1]} fill="var(--glow-soft)" />
      <Block at={[4, 5, 6, 1]} fill="var(--glow)" />
      <Block at={[2, 7, 5, 1]} fill="var(--glow-soft)" />
    </>
  ),
  // A terminal: prompts down the left side.
  run: (
    <>
      <Block at={[1, 1, 1, 1]} fill="var(--glow)" />
      <Block at={[3, 1, 8, 1]} fill="var(--glow-soft)" />
      <Block at={[1, 3, 1, 1]} fill="var(--glow)" />
      <Block at={[3, 3, 11, 1]} fill="var(--glow-soft)" />
      <Block at={[1, 5, 1, 1]} fill="var(--glow)" />
      <Block at={[3, 5, 5, 1]} fill="var(--glow-soft)" />
      <Block at={[1, 7, 1, 1]} fill="var(--glow)" />
    </>
  ),
  // A page of text.
  read: (
    <>
      <Block at={[4, 1, 10, 8]} fill="var(--glow)" />
      <Block at={[5, 2, 8, 1]} fill="var(--screen)" />
      <Block at={[5, 4, 6, 1]} fill="var(--screen)" />
      <Block at={[5, 6, 7, 1]} fill="var(--screen)" />
    </>
  ),
  // A browser: an address bar above a picture.
  web: (
    <>
      <Block at={[1, 1, 16, 2]} fill="var(--glow-soft)" />
      <Block at={[3, 1, 12, 1]} fill="var(--glow)" />
      <Block at={[2, 4, 6, 4]} fill="var(--glow)" />
      <Block at={[10, 4, 6, 1]} fill="var(--glow-soft)" />
      <Block at={[10, 6, 5, 1]} fill="var(--glow-soft)" />
    </>
  ),
  // Faces in a call.
  delegate: (
    <>
      <Block at={[2, 2, 4, 5]} fill="var(--glow)" />
      <Block at={[7, 2, 4, 5]} fill="var(--glow-soft)" />
      <Block at={[12, 2, 4, 5]} fill="var(--glow)" />
    </>
  ),
};

interface DeskProps {
  /** What the screen shows; null while it is off. */
  screen: Activity | "other" | null;
  /** Belongs to a team member. Only those who stay bring a plant. */
  permanent?: boolean;
}

/** A desk seen from behind its chair, so that the screen is in view. */
export const Desk = ({ screen, permanent = false }: DeskProps) => (
  <Canvas width={48} height={33} className="furniture">
    <Block at={[4, 11, 40, 8]} fill="var(--desk)" />
    <Block at={[4, 11, 40, 1]} fill="var(--desk-light)" />
    <Block at={[4, 19, 40, 1]} fill="var(--px-outline)" />
    <Block at={[5, 20, 38, 6]} fill="var(--desk-front)" />
    <Block at={[33, 21, 8, 4]} fill="var(--desk)" />
    <Block at={[36, 22, 2, 1]} fill="var(--px-outline)" />
    <Block at={[5, 26, 3, 2]} fill="var(--px-outline)" />
    <Block at={[40, 26, 3, 2]} fill="var(--px-outline)" />
    {/* Papers and a lamp, or the plant of someone who stays. */}
    {permanent ? (
      <Pixels rows={PLANT} x={5} y={4} />
    ) : (
      <>
        <Block at={[6, 13, 6, 4]} fill="var(--paper-sheet)" />
        <Block at={[7, 14, 4, 1]} fill="var(--px-outline)" />
      </>
    )}
    <Block at={[38, 13, 5, 2]} fill="var(--px-outline)" />
    <Block at={[40, 6, 1, 7]} fill="var(--px-outline)" />
    <Block at={[37, 4, 6, 3]} fill="var(--lampshade)" />
    <g className={screen === null ? undefined : `screen screen-${screen}`}>
      <Block at={[22, 11, 4, 2]} fill="var(--px-outline)" />
      <Block at={[14, 0, 20, 12]} fill="var(--px-outline)" />
      <Block at={[15, 1, 18, 10]} fill={screen === null ? "var(--screen-off)" : "var(--screen)"} />
      {screen !== null && <g transform="translate(15 1)">{SCREENS[screen]}</g>}
    </g>
    <Block at={[18, 14, 12, 3]} fill="var(--px-outline)" />
    <Pixels rows={CHAIR} x={17} y={26 - CHAIR.length + 7} />
  </Canvas>
);

/** The owner at their own desk, facing the room. */
export const OwnerDesk = () => (
  <Canvas width={48} height={33} className="furniture owner">
    <g transform="translate(9 1)">
      <Pixels rows={[...HEADS.short, ...TORSO].slice(0, OWNER_HEIGHT)} />
      <Eyes facing="down" />
    </g>
    <Block at={[2, 14, 44, 8]} fill="var(--desk)" />
    <Block at={[2, 14, 44, 1]} fill="var(--desk-light)" />
    <Block at={[2, 22, 44, 1]} fill="var(--px-outline)" />
    <Block at={[3, 23, 42, 7]} fill="var(--desk-front)" />
    <Block at={[3, 30, 3, 2]} fill="var(--px-outline)" />
    <Block at={[42, 30, 3, 2]} fill="var(--px-outline)" />
    {/* An in-tray, a lamp and a sheet of paper: no screen, the board is the screen. */}
    <Block at={[11, 16, 9, 4]} fill="var(--paper-sheet)" />
    <Block at={[27, 13, 9, 1]} fill="var(--paper-sheet)" />
    <Block at={[26, 14, 11, 3]} fill="var(--px-outline)" />
    <Block at={[42, 8, 1, 8]} fill="var(--px-outline)" />
    <Block at={[39, 6, 7, 3]} fill="var(--lampshade)" />
    <Block at={[40, 16, 5, 1]} fill="var(--px-outline)" />
  </Canvas>
);

/** The kitchen counter, where agents between tasks fetch their coffee. */
const Counter = () => (
  <Canvas width={48} height={33} className="furniture">
    <Block at={[0, 14, 48, 5]} fill="var(--counter)" />
    <Block at={[0, 19, 48, 1]} fill="var(--px-outline)" />
    <Block at={[1, 20, 46, 9]} fill="var(--desk-front)" />
    <Block at={[16, 21, 1, 7]} fill="var(--px-outline)" />
    <Block at={[31, 21, 1, 7]} fill="var(--px-outline)" />
    <Block at={[1, 29, 46, 1]} fill="var(--px-outline)" />
    {/* Coffee machine */}
    <Block at={[5, 3, 13, 13]} fill="var(--px-outline)" />
    <Block at={[6, 4, 11, 4]} fill="var(--px-shirt)" />
    <Block at={[14, 5, 2, 1]} fill="var(--leaf)" />
    <Block at={[7, 10, 9, 5]} fill="var(--screen-off)" />
    <Block at={[10, 12, 3, 3]} fill="var(--px-mug)" />
    <Pixels rows={MUG} x={22} y={11} />
    <Pixels rows={PLANT} x={36} y={6} />
  </Canvas>
);

const Sofa = () => (
  <Canvas width={48} height={33} className="furniture">
    <Block at={[4, 9, 40, 12]} fill="var(--px-outline)" />
    <Block at={[5, 10, 38, 10]} fill="var(--sofa)" />
    <Block at={[23, 10, 1, 8]} fill="var(--px-outline)" />
    <Block at={[2, 14, 6, 14]} fill="var(--px-outline)" />
    <Block at={[40, 14, 6, 14]} fill="var(--px-outline)" />
    <Block at={[3, 15, 4, 11]} fill="var(--sofa)" />
    <Block at={[41, 15, 4, 11]} fill="var(--sofa)" />
    <Block at={[8, 19, 32, 8]} fill="var(--px-outline)" />
    <Block at={[8, 20, 32, 5]} fill="var(--sofa-seat)" />
    <Block at={[5, 28, 3, 2]} fill="var(--px-outline)" />
    <Block at={[40, 28, 3, 2]} fill="var(--px-outline)" />
  </Canvas>
);

const BOOKS: readonly (readonly [x: number, height: number, fill: string])[] = [
  [0, 6, "#b3402f"],
  [2, 5, "#2f7d72"],
  [4, 7, "#d1b46a"],
  [7, 6, "#4a62b8"],
  [9, 6, "#7a4f8f"],
  [11, 4, "#b3402f"],
];

const Bookshelf = () => (
  <Canvas width={48} height={33} className="furniture">
    <Block at={[4, 0, 20, 30]} fill="var(--px-outline)" />
    <Block at={[5, 1, 18, 28]} fill="var(--desk-front)" />
    {[1, 11, 20].map((top, shelf) => (
      <g key={top} transform={`translate(7 ${top})`}>
        <Block at={[-1, 0, 16, 8]} fill="var(--px-outline)" />
        {BOOKS.map(([x, height, fill], index) => (
          <Block key={x} at={[x, 8 - height, index % 3 === shelf ? 1 : 2, height]} fill={fill} />
        ))}
      </g>
    ))}
    <Pixels rows={PLANT} x={33} y={20} />
  </Canvas>
);

const Cooler = () => (
  <Canvas width={48} height={33} className="furniture">
    {/* Vending machine and water cooler */}
    <Block at={[4, 0, 18, 30]} fill="var(--px-outline)" />
    <Block at={[5, 1, 16, 27]} fill="var(--px-shirt)" />
    <Block at={[6, 3, 10, 17]} fill="var(--screen-off)" />
    {[4, 9, 14].map((y) => (
      <g key={y}>
        <Block at={[7, y, 2, 4]} fill="#d1b46a" />
        <Block at={[10, y, 2, 4]} fill="#c8553d" />
        <Block at={[13, y, 2, 4]} fill="#7fd6ab" />
      </g>
    ))}
    <Block at={[18, 6, 2, 5]} fill="var(--paper-sheet)" />
    <Block at={[7, 23, 9, 3]} fill="var(--px-outline)" />
    <Block at={[33, 4, 9, 9]} fill="var(--px-outline)" />
    <Block at={[34, 5, 7, 8]} fill="#8cc8ee" />
    <Block at={[32, 13, 11, 17]} fill="var(--px-outline)" />
    <Block at={[33, 14, 9, 14]} fill="var(--paper-sheet)" />
    <Block at={[35, 17, 2, 2]} fill="#c8553d" />
    <Block at={[38, 17, 2, 2]} fill="#3f86b8" />
  </Canvas>
);

/** A whiteboard, for the empty end of the front row. */
export const Whiteboard = () => (
  <Canvas width={48} height={33} className="furniture">
    <Block at={[8, 2, 32, 19]} fill="var(--px-outline)" />
    <Block at={[9, 3, 30, 17]} fill="var(--paper-sheet)" />
    {[12, 21, 30].map((x, column) => (
      <g key={x}>
        <Block at={[x, 5, 7, 1]} fill="var(--px-outline)" />
        <Block at={[x, 7, 6, 4]} fill={["#e8c65a", "#8ea3ff", "#7fd6ab"][column] ?? "#e8c65a"} />
        {column < 2 && <Block at={[x, 12, 6, 4]} fill={["#e59a86", "#e8c65a"][column] ?? "#e59a86"} />}
      </g>
    ))}
    <Block at={[13, 21, 2, 10]} fill="var(--px-outline)" />
    <Block at={[33, 21, 2, 10]} fill="var(--px-outline)" />
  </Canvas>
);

const LOUNGE = [Sofa, Bookshelf, Sofa, Cooler] as const;

/**
 * Furnish the lounge: the counter comes first, then sofas and things to stand at.
 *
 * @param index - The place in the lounge, counted from the counter.
 */
export const LoungeFurniture = ({ index }: { index: number }) => {
  const Furniture = index === 0 ? Counter : (LOUNGE[(index - 1) % LOUNGE.length] ?? Sofa);
  return <Furniture />;
};

/** Tell whether the place in the lounge is one to sit down. */
export const isSofa = (index: number): boolean => index > 0 && LOUNGE[(index - 1) % LOUNGE.length] === Sofa;

export type CatPose = keyof typeof CAT | "walking";

/** The office cat. It belongs to nobody and does nothing. */
export const CatSprite = ({ pose }: { pose: CatPose }) => (
  <Canvas width={16} height={10} className={`cat-body cat-${pose}`}>
    {pose === "walking" ? (
      <>
        <g className="step-left">
          <Pixels rows={CAT.sitting} />
        </g>
        <g className="step-right">
          <Pixels rows={CAT_STEP} />
        </g>
      </>
    ) : (
      <Pixels rows={CAT[pose]} />
    )}
  </Canvas>
);

export const Heart = () => (
  <Canvas width={7} height={6} className="heart">
    <Pixels rows={HEART} />
  </Canvas>
);

/** The lift that everyone comes and goes by. */
export const Lift = () => (
  <Canvas width={28} height={32} className="lift">
    <Block at={[7, 0, 14, 5]} fill="var(--px-outline)" />
    <Block at={[8, 1, 12, 3]} fill="#7fd6ab" />
    <Block at={[10, 2, 3, 1]} fill="var(--px-outline)" />
    <Block at={[15, 2, 3, 1]} fill="var(--px-outline)" />
    <Block at={[2, 6, 24, 26]} fill="var(--wall-trim)" />
    <Block at={[4, 8, 20, 24]} fill="#2b2024" />
    <Block at={[5, 9, 18, 23]} fill="#e8c98a" />
    <svg x={4} y={8} width={20} height={24}>
      <g className="door door-left">
        <Block at={[0, 0, 10, 24]} fill="var(--px-outline)" />
        <Block at={[0, 0, 9, 24]} fill="var(--lift)" />
        <Block at={[2, 2, 1, 20]} fill="var(--lift-line)" />
      </g>
      <g className="door door-right">
        <Block at={[10, 0, 10, 24]} fill="var(--px-outline)" />
        <Block at={[11, 0, 9, 24]} fill="var(--lift)" />
        <Block at={[17, 2, 1, 20]} fill="var(--lift-line)" />
      </g>
    </svg>
  </Canvas>
);

/** A clock on the wall that tells the time. */
export const WallClock = ({ now }: { now: Date }) => {
  const minutes = now.getHours() * 60 + now.getMinutes();
  return (
    <Canvas width={13} height={13} className="clock">
      <Block at={[3, 0, 7, 13]} fill="var(--px-outline)" />
      <Block at={[0, 3, 13, 7]} fill="var(--px-outline)" />
      <Block at={[1, 1, 11, 11]} fill="var(--px-outline)" />
      <Block at={[3, 1, 7, 11]} fill="var(--paper-sheet)" />
      <Block at={[1, 3, 11, 7]} fill="var(--paper-sheet)" />
      <Block at={[2, 2, 9, 9]} fill="var(--paper-sheet)" />
      <g transform={`rotate(${minutes / 2} 6.5 6.5)`}>
        <Block at={[6, 4, 1, 3]} fill="var(--px-outline)" />
      </g>
      <g transform={`rotate(${(minutes % 60) * 6} 6.5 6.5)`}>
        <Block at={[6, 2, 1, 5]} fill="var(--px-mug)" />
      </g>
    </Canvas>
  );
};

/** The back wall: a row of windows with the city behind them. */
export const Wall = () => (
  <svg className="office-windows" shapeRendering="crispEdges" aria-hidden="true">
    <defs>
      <pattern id="office-windows" width="72" height="34" patternUnits="userSpaceOnUse" patternTransform="scale(3)">
        <Block at={[0, 0, 72, 34]} fill="var(--wall)" />
        <Block at={[3, 3, 66, 26]} fill="var(--wall-trim)" />
        <Block at={[4, 4, 64, 24]} fill="var(--sky)" />
        <Block at={[4, 14, 64, 14]} fill="var(--sky-low)" />
        {/* Clouds by day, stars by night. */}
        <Block at={[9, 8, 11, 2]} fill="var(--cloud)" />
        <Block at={[12, 7, 5, 1]} fill="var(--cloud)" />
        <Block at={[44, 6, 13, 2]} fill="var(--cloud)" />
        <Block at={[48, 5, 6, 1]} fill="var(--cloud)" />
        {[
          [7, 6],
          [18, 9],
          [29, 5],
          [41, 11],
          [54, 7],
          [63, 10],
        ].map(([x = 0, y = 0]) => (
          <Block key={x} at={[x, y, 1, 1]} fill="var(--star)" />
        ))}
        {/* The skyline, in two depths, with lights on after dark. */}
        {(
          [
            [4, 19, 7, 9],
            [17, 15, 6, 13],
            [30, 18, 9, 10],
            [45, 14, 6, 14],
            [58, 17, 10, 11],
          ] as const
        ).map((at) => (
          <Block key={at[0]} at={[...at]} fill="var(--skyline-far)" />
        ))}
        {(
          [
            [9, 21, 9, 7],
            [22, 19, 8, 9],
            [38, 22, 8, 6],
            [50, 18, 9, 10],
          ] as const
        ).map((at) => (
          <Block key={at[0]} at={[...at]} fill="var(--skyline)" />
        ))}
        {(
          [
            [11, 23],
            [15, 25],
            [19, 18],
            [24, 21],
            [27, 24],
            [32, 21],
            [40, 24],
            [47, 17],
            [52, 20],
            [55, 23],
            [62, 20],
            [65, 24],
          ] as const
        ).map(([x, y]) => (
          <Block key={x} at={[x, y, 1, 1]} fill="var(--lights)" />
        ))}
        <Block at={[35, 4, 2, 24]} fill="var(--wall-trim)" />
        <Block at={[2, 29, 68, 1]} fill="var(--desk-light)" />
        <Block at={[0, 32, 72, 2]} fill="var(--wall-trim)" />
      </pattern>
    </defs>
    <rect width="100%" height="100%" fill="url(#office-windows)" />
  </svg>
);
