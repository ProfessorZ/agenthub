import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { RefObject } from "react";

import type { Cell } from "../lib/office";
import { planWalk } from "../lib/walk";
import type { Facing, Point } from "../lib/walk";

/** Tell whether things may move: not for people who asked for calm, nor in a test. */
export const mayMove = (): boolean =>
  typeof Element.prototype.animate === "function" &&
  !(typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

/**
 * Move an element along a route. It has its final place already, so the walk
 * is drawn as a shift away from there that shrinks to nothing.
 *
 * @returns Whether it got there; not if the signal stopped it.
 */
export const walkAlong = async (
  element: Element,
  route: { from: Point; to: Point; home: Point; aisle: number },
  onTurn: (facing: Facing) => void,
  signal: AbortSignal,
): Promise<boolean> => {
  const { from, to, home, aisle } = route;
  const shift = ({ x, y }: Point): string => `${x - home.x}px ${y - home.y}px`;
  for (const leg of planWalk(from, to, aisle)) {
    if (signal.aborted) return false;
    onTurn(leg.facing);
    const animation = element.animate([{ translate: shift(leg.from) }, { translate: shift(leg.to) }], {
      duration: leg.ms,
    });
    const stop = () => animation.cancel();
    signal.addEventListener("abort", stop, { once: true });
    try {
      await animation.finished;
    } catch {
      // Cancelled: whoever did that decides where it goes next.
      return false;
    } finally {
      signal.removeEventListener("abort", stop);
    }
  }
  return !signal.aborted;
};

/** Where things are on the floor, in pixels; measured when someone sets off. */
export interface FloorPlan {
  /** Position of a cell. */
  at: (cell: Cell) => Point;
  /** Where to stand to be in the doorway of the lift. */
  lift: Point;
  /** Height of the aisle in front of a row. */
  aisleTo: (row: number) => number;
}

/** How far the middle of the lift is from the right-hand wall, in pixels. The stylesheet agrees. */
const LIFT_FROM_RIGHT = 84;

/** Measure the floor that a cell is on. */
export const measureFloor = (cell: HTMLElement, columns: number): FloorPlan => {
  const floor = cell.closest<HTMLElement>(".office-floor");
  const width = (floor?.clientWidth ?? 0) / columns;
  const height = cell.offsetHeight;
  const at = ({ col, row }: Cell): Point => ({ x: col * width, y: row * height });
  return {
    at,
    lift: { x: (floor?.clientWidth ?? 0) - LIFT_FROM_RIGHT - width / 2, y: -height * 0.72 },
    aisleTo: (row) => (row - 0.24) * height,
  };
};

interface WalkInput {
  element: RefObject<HTMLElement | null>;
  cell: Cell;
  /** Name of that place, see `OfficeLayout`. Only a new one is worth a walk. */
  place: string;
  columns: number;
  /** False for an empty desk. Who turns up later comes in by the lift. */
  present: boolean;
  /** False while the office opens: then everybody is simply there. */
  opened: RefObject<boolean>;
  onLift: () => void;
}

/**
 * Let someone walk to the cell they are given, instead of appearing there.
 *
 * @returns Which way they face while walking, or null once they are there.
 */
export const useWalk = ({ element, cell, place, columns, present, opened, onLift }: WalkInput): Facing | null => {
  const [facing, setFacing] = useState<Facing | null>(null);
  // Where they were, as of the last time the room was drawn.
  const before = useRef<Cell | null>(null);
  const room = useRef({ cell, columns });
  room.current = { cell, columns };
  useLayoutEffect(() => {
    const last = before.current;
    const { cell: here, columns: across } = room.current;
    before.current = present ? here : null;
    const target = element.current;
    if (!present || target === null || !mayMove()) return;
    if (last === null && !opened.current) return;
    const plan = measureFloor(target, across);
    const home = plan.at(here);
    const from = last === null ? plan.lift : plan.at(last);
    if (last === null) onLift();
    const walk = new AbortController();
    void walkAlong(target, { from, to: home, home, aisle: plan.aisleTo(here.row) }, setFacing, walk.signal).then(
      (arrived) => {
        if (arrived) setFacing(null);
      },
    );
    return () => {
      walk.abort();
      setFacing(null);
    };
    // `onLift` and the refs stay the same for as long as the office is open.
  }, [place, present, element, opened, onLift]);
  useLayoutEffect(() => {
    // The room may have changed around them.
    if (present) before.current = room.current.cell;
  });
  return facing;
};

/** Run something once after the first paint, and remember that it happened. */
export const useOpened = (): RefObject<boolean> => {
  const opened = useRef(false);
  useEffect(() => {
    opened.current = true;
  }, []);
  return opened;
};
