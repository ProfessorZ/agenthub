import { useEffect, useRef, useState } from "react";

import { planWalk } from "../lib/walk";
import type { Facing, Point } from "../lib/walk";
import { CatSprite, Heart } from "./OfficeSprites";
import type { CatPose } from "./OfficeSprites";
import { mayMove, walkAlong } from "./officeMotion";

const SHORTEST_REST_MS = 8_000;
const LONGEST_REST_MS = 26_000;
const HEART_MS = 1_800;

/** Cats keep their own pace: slower than anyone with a job. */
const between = (low: number, high: number): number => low + Math.random() * (high - low);

interface CatProps {
  columns: number;
  rows: number;
  /** Cells it can lie down in, next to someone who sleeps. */
  company: readonly { col: number; row: number }[];
}

/** The office cat: strolls from place to place, naps near nappers, and can be petted. */
export const OfficeCat = ({ columns, rows, company }: CatProps) => {
  const cat = useRef<HTMLButtonElement>(null);
  // In cells, so that it stays in its place when the window changes size.
  const [spot, setSpot] = useState({ col: columns - 1, row: rows - 1 });
  const [facing, setFacing] = useState<Facing | null>(null);
  const [looksLeft, setLooksLeft] = useState(false);
  const [pose, setPose] = useState<CatPose>("asleep");
  const [petted, setPetted] = useState(0);
  const room = useRef({ columns, rows, company });
  room.current = { columns, rows, company };

  useEffect(() => {
    if (!mayMove()) return;
    const walk = new AbortController();
    const timer = window.setTimeout(() => {
      const element = cat.current;
      const floor = element?.parentElement;
      if (!element || !floor) return;
      const { columns: across, rows: down, company: sleepers } = room.current;
      const friend = Math.random() < 0.6 ? sleepers[Math.floor(Math.random() * sleepers.length)] : undefined;
      const next = friend ?? { col: Math.floor(Math.random() * across), row: Math.floor(Math.random() * down) };
      const cell = { width: floor.clientWidth / across, height: floor.clientHeight / down };
      const place = ({ col, row }: typeof next): Point => ({ x: col * cell.width, y: row * cell.height });
      const [from, to] = [place(spot), place(next)];
      if (planWalk(from, to, to.y).length === 0) return setSpot({ ...next });
      const turn = (towards: Facing) => {
        setFacing(towards);
        if (towards === "left" || towards === "right") setLooksLeft(towards === "left");
      };
      setPose("walking");
      // Its place in the document only changes once it is there.
      void walkAlong(element, { from, to, home: from, aisle: to.y }, turn, walk.signal).then((arrived) => {
        if (!arrived) return;
        setFacing(null);
        setPose(friend === undefined && Math.random() < 0.5 ? "sitting" : "asleep");
        setSpot({ ...next });
      });
    }, between(SHORTEST_REST_MS, LONGEST_REST_MS));
    return () => {
      window.clearTimeout(timer);
      walk.abort();
    };
  }, [spot]);

  useEffect(() => {
    if (petted === 0) return;
    const timer = window.setTimeout(() => setPetted(0), HEART_MS);
    return () => window.clearTimeout(timer);
  }, [petted]);

  return (
    <button
      ref={cat}
      type="button"
      className={looksLeft ? "cat looks-left" : "cat"}
      style={{
        left: `${((Math.min(spot.col, columns - 1) + 0.5) / columns) * 100}%`,
        top: `calc(var(--cell-height) * ${Math.min(spot.row, rows - 1) + 0.52})`,
      }}
      aria-label="Pet the office cat"
      title="Pet the office cat"
      onClick={() => setPetted((times) => times + 1)}
    >
      <CatSprite pose={facing === null && pose === "walking" ? "sitting" : pose} />
      {petted > 0 && <Heart key={petted} />}
    </button>
  );
};
