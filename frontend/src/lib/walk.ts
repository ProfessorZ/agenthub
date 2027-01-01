/** A position on the floor, in CSS pixels. */
export interface Point {
  x: number;
  y: number;
}

export type Facing = "up" | "down" | "left" | "right";

/** One straight stretch of a walk. */
export interface Leg {
  from: Point;
  to: Point;
  facing: Facing;
  ms: number;
}

const PIXELS_PER_MS = 0.2;

/** Nobody wants to watch someone cross a big office; they hurry instead. */
const LONGEST_MS = 3_600;

const facingOf = (from: Point, to: Point): Facing => {
  if (from.x !== to.x) return to.x > from.x ? "right" : "left";
  return to.y > from.y ? "down" : "up";
};

/**
 * Plan a walk that keeps to the aisles: to the aisle, along it, then to the spot.
 *
 * @param from - Where the walk starts.
 * @param to - Where it ends.
 * @param aisle - Height of the aisle to cross the room by.
 * @returns The stretches in walking order; none if there is nowhere to go.
 */
export const planWalk = (from: Point, to: Point, aisle: number): Leg[] => {
  // Moving up in a queue needs no detour, nor does going straight up or down.
  const direct = from.y === to.y || from.x === to.x;
  const stops = direct ? [from, to] : [from, { x: from.x, y: aisle }, { x: to.x, y: aisle }, to];
  const stretches = stops.slice(1).flatMap((stop, index) => {
    const start = stops[index] ?? from;
    const length = Math.abs(stop.x - start.x) + Math.abs(stop.y - start.y);
    return length === 0 ? [] : [{ from: start, to: stop, length }];
  });
  const total = stretches.reduce((sum, { length }) => sum + length, 0);
  const msPerPixel = Math.min(1 / PIXELS_PER_MS, LONGEST_MS / Math.max(total, 1));
  return stretches.map(({ from: start, to: stop, length }) => ({
    from: start,
    to: stop,
    facing: facingOf(start, stop),
    ms: length * msPerPixel,
  }));
};
