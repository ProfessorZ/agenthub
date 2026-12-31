import { describe, expect, it } from "vitest";

import { lookOf } from "./looks";

describe("lookOf", () => {
  it("dresses the same agent the same way every time", () => {
    expect(lookOf("claude@shop", "shop")).toEqual(lookOf("claude@shop", "shop"));
  });

  it("gives everyone in a folder the same shirt, whatever the capitals", () => {
    const shirts = ["claude@Shop", "shop/qa-tester", "h1"].map((id) => lookOf(id, id === "h1" ? "Shop" : "shop").shirt);

    expect(new Set(shirts).size).toBe(1);
  });

  it("tells the people in one folder apart", () => {
    const people = Array.from({ length: 12 }, (_, index) => {
      const { shirt: _shirt, ...person } = lookOf(`helper-${index}`, "shop");
      return JSON.stringify(person);
    });

    expect(new Set(people).size).toBeGreaterThan(9);
  });
});
