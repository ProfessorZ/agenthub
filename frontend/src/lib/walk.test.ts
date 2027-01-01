import { describe, expect, it } from "vitest";

import { planWalk } from "./walk";

describe("planWalk", () => {
  it("goes to the aisle, along it, and on to the spot", () => {
    const legs = planWalk({ x: 0, y: 0 }, { x: 300, y: 200 }, 150);

    expect(legs.map(({ to, facing }) => [to.x, to.y, facing])).toEqual([
      [0, 150, "down"],
      [300, 150, "right"],
      [300, 200, "down"],
    ]);
  });

  it("turns around on the way back", () => {
    const legs = planWalk({ x: 300, y: 200 }, { x: 0, y: 0 }, 150);

    expect(legs.map(({ facing }) => facing)).toEqual(["up", "left", "up"]);
  });

  it.each([
    [{ x: 0, y: 80 }, { x: 160, y: 80 }, "right"],
    [{ x: 40, y: 80 }, { x: 40, y: 0 }, "up"],
  ] as const)("goes straight where it can: %o to %o", (from, to, facing) => {
    expect(planWalk(from, to, 500)).toMatchObject([{ from, to, facing }]);
  });

  it("stays put when it is already there", () => {
    expect(planWalk({ x: 5, y: 5 }, { x: 5, y: 5 }, 90)).toEqual([]);
  });

  it("walks at one pace, but hurries across a big office", () => {
    const time = (x: number) => planWalk({ x: 0, y: 0 }, { x, y: 0 }, 0).reduce((sum, { ms }) => sum + ms, 0);

    expect(time(400)).toBeCloseTo(2 * time(200));
    expect(time(20_000)).toBeCloseTo(time(5_000));
  });
});
