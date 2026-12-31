import { describe, expect, it } from "vitest";

import type { Task } from "../api";
import { isWebUrl, leaseFraction, previewLine, sortIntoLanes, timeAgo } from "./format";

const NOW = new Date("2026-01-01T12:00:00Z");

const task = (overrides: Partial<Task>): Task => ({
  id: 1,
  project_id: "demo",
  title: "t",
  description: "",
  status: "queued",
  priority: "normal",
  created_by: "owner",
  assignee: null,
  reserved_until: null,
  claimed_by: null,
  lease_expires_at: null,
  handoff: null,
  branch: null,
  pr_url: null,
  commit_sha: null,
  depends_on: [],
  blocked_by: [],
  ready: true,
  created_at: "2026-01-01T10:00:00Z",
  updated_at: "2026-01-01T10:00:00Z",
  completed_at: null,
  ...overrides,
});

describe("timeAgo", () => {
  it("says 'just now' within the first minute", () => {
    // Act
    const text = timeAgo("2026-01-01T11:59:30Z", NOW);

    // Assert
    expect(text).toBe("just now");
  });

  it("counts minutes, hours and days", () => {
    // Act / Assert
    expect(timeAgo("2026-01-01T11:48:00Z", NOW)).toBe("12 min ago");
    expect(timeAgo("2026-01-01T09:00:00Z", NOW)).toBe("3 h ago");
    expect(timeAgo("2025-12-30T12:00:00Z", NOW)).toBe("2 d ago");
  });

  it("treats a timestamp slightly in the future as now", () => {
    // Clock skew between server and browser must not print negative ages.
    expect(timeAgo("2026-01-01T12:00:05Z", NOW)).toBe("just now");
  });
});

describe("leaseFraction", () => {
  it("is the share of the lease that is still left", () => {
    // Act
    const fraction = leaseFraction("2026-01-01T12:15:00Z", 30, NOW);

    // Assert
    expect(fraction).toBeCloseTo(0.5);
  });

  it("is clamped between empty and full", () => {
    expect(leaseFraction("2026-01-01T11:00:00Z", 30, NOW)).toBe(0);
    expect(leaseFraction("2026-01-01T14:00:00Z", 30, NOW)).toBe(1);
    expect(leaseFraction(null, 30, NOW)).toBe(0);
  });
});

describe("sortIntoLanes", () => {
  it("separates ready work from work waiting on other tasks", () => {
    // Arrange
    const tasks = [
      task({ id: 1 }),
      task({ id: 2, ready: false, blocked_by: [1], depends_on: [1] }),
      task({ id: 3, status: "in_progress", ready: false, claimed_by: "a1" }),
      task({ id: 4, status: "blocked", ready: false }),
    ];

    // Act
    const lanes = sortIntoLanes(tasks);

    // Assert
    expect(lanes.ready.map((t) => t.id)).toEqual([1]);
    expect(lanes.waiting.map((t) => t.id)).toEqual([2]);
    expect(lanes.inProgress.map((t) => t.id)).toEqual([3]);
    expect(lanes.blocked.map((t) => t.id)).toEqual([4]);
  });

  it("lists finished work most recent first, cancelled included", () => {
    // Arrange
    const tasks = [
      task({ id: 1, status: "done", updated_at: "2026-01-01T08:00:00Z" }),
      task({ id: 2, status: "cancelled", updated_at: "2026-01-01T11:00:00Z" }),
      task({ id: 3, status: "done", updated_at: "2026-01-01T09:00:00Z" }),
    ];

    // Act
    const lanes = sortIntoLanes(tasks);

    // Assert
    expect(lanes.finished.map((t) => t.id)).toEqual([2, 3, 1]);
  });

  it("returns empty lanes for an empty board", () => {
    expect(sortIntoLanes([])).toEqual({
      ready: [],
      waiting: [],
      inProgress: [],
      blocked: [],
      finished: [],
    });
  });
});

describe("isWebUrl", () => {
  it("accepts http and https links", () => {
    expect(isWebUrl("https://example.test/pr/1")).toBe(true);
    expect(isWebUrl("HTTP://example.test")).toBe(true);
  });

  it("rejects links that would run code or are not links at all", () => {
    expect(isWebUrl("javascript:alert(1)")).toBe(false);
    expect(isWebUrl("data:text/html,<script>alert(1)</script>")).toBe(false);
    expect(isWebUrl(" https://example.test")).toBe(false);
    expect(isWebUrl("")).toBe(false);
    expect(isWebUrl(null)).toBe(false);
  });
});

describe("previewLine", () => {
  it("puts text on one line and leaves it whole when it fits", () => {
    expect(previewLine("  Seed first.\n\nThen test. ")).toBe("Seed first. Then test.");
  });

  it("counts the ellipsis towards the longest result", () => {
    expect(previewLine("abcdefgh", 5)).toBe("abcd…");
  });
});
