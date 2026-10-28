import { SseParser, streamChat, type ChatEvent } from "./chatStream";
import { errorMessage } from "./client";

const sse = (event: string | null, data: unknown) => `${event ? `event: ${event}\n` : ""}data: ${JSON.stringify(data)}\n\n`;

describe("SseParser", () => {
  it("parses each event type", () => {
    const parser = new SseParser();
    const events = parser.feed(
      sse("meta", { intent: "budget_status", tickers: ["AAPL"] }) +
        sse("thinking", { token: "hmm" }) +
        sse(null, { token: "Hi" }) +
        sse("error", { error: "boom" }) +
        sse("done", {}),
    );
    expect(events).toEqual<ChatEvent[]>([
      { type: "meta", intent: "budget_status", tickers: ["AAPL"] },
      { type: "thinking", token: "hmm" },
      { type: "token", token: "Hi" },
      { type: "error", error: "boom" },
      { type: "done" },
    ]);
  });

  it("parses the stock analysis and a replaced answer", () => {
    const stocks = [{ ticker: "AAPL", name: "Apple Inc.", facts: ["Return: up 31.6%."] }];
    const events = new SseParser().feed(
      sse("analysis", { stocks }) + sse("replace", { content: "**AAPL**", problems: ["420 isn't in the analysis"] }),
    );
    expect(events).toEqual<ChatEvent[]>([
      { type: "analysis", stocks },
      { type: "replace", content: "**AAPL**", problems: ["420 isn't in the analysis"] },
    ]);
  });

  it("buffers events split across chunks, even mid-character", () => {
    const parser = new SseParser();
    const text = sse(null, { token: "Hello wörld" }) + sse("done", {});
    const events: ChatEvent[] = [];
    for (const ch of text) events.push(...parser.feed(ch));
    expect(events).toEqual([{ type: "token", token: "Hello wörld" }, { type: "done" }]);
  });

  it("handles CRLF line endings and skips malformed blocks", () => {
    const parser = new SseParser();
    const events = parser.feed('data: not json\r\n\r\nevent: done\r\ndata: {}\r\n\r\n');
    expect(events).toEqual([{ type: "done" }]);
  });
});

function streamResponse(chunks: string[], status = 200): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      const encoder = new TextEncoder();
      chunks.forEach((c) => controller.enqueue(encoder.encode(c)));
      controller.close();
    },
  });
  return new Response(body, { status, headers: { "Content-Type": "text/event-stream" } });
}

describe("streamChat", () => {
  afterEach(() => vi.restoreAllMocks());

  it("posts the message with history and reports events", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(streamResponse([sse("meta", { intent: "general", tickers: [] }), sse(null, { token: "Hi" }), sse("done", {})]));
    const events: ChatEvent[] = [];
    await streamChat("hello", [{ role: "user", content: "earlier" }], (e) => events.push(e), new AbortController().signal);

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/chat/");
    expect(JSON.parse(String(init?.body))).toEqual({ message: "hello", history: [{ role: "user", content: "earlier" }] });
    expect(events.map((e) => e.type)).toEqual(["meta", "token", "done"]);
  });

  it("always finishes with done, even if the stream is cut short", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(streamResponse([sse(null, { token: "partial" })]));
    const events: ChatEvent[] = [];
    await streamChat("q", [], (e) => events.push(e), new AbortController().signal);
    expect(events).toEqual([{ type: "token", token: "partial" }, { type: "done" }]);
  });

  it("turns an HTTP error into an error event", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ error: "'message' is required" }), { status: 400 }),
    );
    const events: ChatEvent[] = [];
    await streamChat("", [], (e) => events.push(e), new AbortController().signal);
    expect(events).toEqual([{ type: "error", error: "'message' is required" }, { type: "done" }]);
  });
});

describe("errorMessage", () => {
  it("flattens DRF error shapes", () => {
    expect(errorMessage({ error: "Invalid username or password." }, "x")).toBe("Invalid username or password.");
    expect(errorMessage({ detail: "Not found." }, "x")).toBe("Not found.");
    expect(errorMessage({ ticker: ["Unknown ticker 'ZZZ'."] }, "x")).toBe("ticker: Unknown ticker 'ZZZ'.");
    expect(errorMessage({ non_field_errors: ["AAPL is already on your watchlist."] }, "x")).toBe(
      "AAPL is already on your watchlist.",
    );
    expect(errorMessage(null, "fallback")).toBe("fallback");
  });
});
