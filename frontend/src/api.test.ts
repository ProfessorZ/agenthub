import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createApi } from "./api";

describe("createApi for team members", () => {
  const fetchMock = vi.fn<typeof fetch>();
  const lastCall = () => {
    const [url, init] = fetchMock.mock.lastCall ?? [];
    return { url, method: init?.method, body: init?.body };
  };

  beforeEach(() => {
    fetchMock.mockImplementation(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    fetchMock.mockReset();
  });

  // A bare slash would split the name over two path segments and miss the route.
  it("escapes the slash in a member's name on every call", async () => {
    // Arrange
    const api = createApi("secret");
    const url = "/api/agents/shop%2Fqa-tester";

    // Act / Assert
    await api.updateAgent("shop/qa-tester", { description: "Tests" });
    expect(lastCall()).toEqual({ url, method: "PATCH", body: '{"description":"Tests"}' });
    await api.removeAgent("shop/qa-tester");
    expect(lastCall()).toEqual({ url, method: "DELETE", body: undefined });
    await api.memories("shop/qa-tester");
    expect(lastCall()).toEqual({ url: `${url}/memories`, method: "GET", body: undefined });
  });

  it("deletes a single note by its number", async () => {
    await createApi("secret").deleteMemory(7);

    expect(lastCall()).toEqual({ url: "/api/memories/7", method: "DELETE", body: undefined });
  });
});
