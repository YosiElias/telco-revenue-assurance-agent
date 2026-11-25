import { afterEach, describe, expect, it, vi } from "vitest";

import { fetchMetrics, sendChatMessage, startScoringRun } from "./api";

const metrics = {
  run: null,
  overall: { churn_rate: null, fraud_count: 0, average_qoe: null },
  regions: [],
  worst_region: null,
  empty: true,
};

describe("API service", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("parses metrics", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(metrics), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(fetchMetrics()).resolves.toEqual(metrics);
    expect(fetchMock).toHaveBeenCalledWith("/api/metrics", {
      method: "GET",
      headers: {
        "Content-Type": "application/json",
      },
    });
  });

  it("starts a scoring run and rejects failed requests", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ id: "run" }), { status: 202 }))
      .mockResolvedValueOnce(new Response("unauthorized", { status: 401 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(startScoringRun()).resolves.toEqual({ id: "run" });
    await expect(startScoringRun()).rejects.toThrow("unauthorized");
    expect(fetchMock).toHaveBeenNthCalledWith(2, "/api/scoring/runs", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: undefined,
    });
  });

  it("sends authenticated chat messages with an optional session", async () => {
    const response = {
      session_id: "session-id",
      question: "Why is risk concentrated?",
      answer: "Review customer-1 first.",
      created_at: "2026-01-01T00:00:00Z",
    };
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(response), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(sendChatMessage(null, "Why is risk concentrated?")).resolves.toEqual(
      response,
    );
    expect(fetchMock).toHaveBeenCalledWith("/api/chat/messages", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        session_id: null,
        message: "Why is risk concentrated?",
      }),
    });
  });
});
