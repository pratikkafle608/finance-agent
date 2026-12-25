import { requestHeaders } from "./client";

export type ChatTurn = { role: "user" | "assistant"; content: string };

/** A stock's analysis in the exact wording the backend computed. */
export type StockFacts = { ticker: string; name: string; facts: string[] };

export type ChatEvent =
  | { type: "meta"; intent: string; tickers: string[]; cached?: boolean }
  | { type: "analysis"; stocks: StockFacts[] }
  | { type: "replace"; content: string; problems: string[] }
  | { type: "thinking"; token: string }
  | { type: "token"; token: string }
  | { type: "error"; error: string }
  | { type: "done" };

/**
 * Incremental parser for the backend's Server-Sent Events. Chunks from the
 * network can split an event anywhere, so text is buffered until a blank
 * line completes an event.
 */
export class SseParser {
  private buffer = "";

  feed(chunk: string): ChatEvent[] {
    this.buffer += chunk.replace(/\r\n/g, "\n");
    const events: ChatEvent[] = [];
    let boundary = this.buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const block = this.buffer.slice(0, boundary);
      this.buffer = this.buffer.slice(boundary + 2);
      const event = parseBlock(block);
      if (event) events.push(event);
      boundary = this.buffer.indexOf("\n\n");
    }
    return events;
  }
}

function parseBlock(block: string): ChatEvent | null {
  let name = "message";
  const dataLines: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) name = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).replace(/^ /, ""));
  }
  if (!dataLines.length) return null;
  let data: Record<string, unknown>;
  try {
    data = JSON.parse(dataLines.join("\n"));
  } catch {
    return null;
  }
  switch (name) {
    case "meta":
      return { type: "meta", intent: String(data.intent ?? ""), tickers: (data.tickers as string[]) ?? [], ...(data.cached ? { cached: true } : {}) };
    case "analysis":
      return { type: "analysis", stocks: (data.stocks as StockFacts[]) ?? [] };
    case "replace":
      return { type: "replace", content: String(data.content ?? ""), problems: (data.problems as string[]) ?? [] };
    case "thinking":
      return { type: "thinking", token: String(data.token ?? "") };
    case "error":
      return { type: "error", error: String(data.error ?? "Unknown error") };
    case "done":
      return { type: "done" };
    default:
      return typeof data.token === "string" ? { type: "token", token: data.token } : null;
  }
}

/** Has the backend read this user's data into the model while they type. Best effort. */
export function primeChat(): void {
  fetch("/api/chat/prime/", { method: "POST", credentials: "same-origin", headers: requestHeaders("POST", false) }).catch(
    () => undefined,
  );
}

/** POSTs a question and reports each streamed event until the stream ends. */
export async function streamChat(
  message: string,
  history: ChatTurn[],
  onEvent: (event: ChatEvent) => void,
  signal: AbortSignal,
  fresh = false,
): Promise<void> {
  const response = await fetch("/api/chat/", {
    method: "POST",
    credentials: "same-origin",
    headers: requestHeaders("POST", true),
    body: JSON.stringify({ message, history, ...(fresh ? { fresh: true } : {}) }),
    signal,
  });
  if (!response.ok || !response.body) {
    let detail = `The assistant is unavailable (${response.status}).`;
    try {
      const data = await response.json();
      if (data?.error) detail = data.error;
    } catch {
      /* keep the generic message */
    }
    onEvent({ type: "error", error: detail });
    onEvent({ type: "done" });
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();
  let sawDone = false;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    for (const event of parser.feed(decoder.decode(value, { stream: true }))) {
      if (event.type === "done") sawDone = true;
      onEvent(event);
    }
  }
  if (!sawDone) onEvent({ type: "done" });
}
