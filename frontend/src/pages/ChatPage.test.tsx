import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { ChatProvider } from "../state/chat";
import { AuthProvider } from "../state/auth";
import ChatPage from "./ChatPage";

const sse = (event: string | null, data: unknown) => `${event ? `event: ${event}\n` : ""}data: ${JSON.stringify(data)}\n\n`;

function mockBackend(chatChunks: string[]) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    if (url.startsWith("/api/auth/session/")) {
      return new Response(JSON.stringify({ user: { id: 1, username: "alice", first_name: "Alice", is_staff: false } }));
    }
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        chatChunks.forEach((c) => controller.enqueue(new TextEncoder().encode(c)));
        controller.close();
      },
    });
    return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
  });
}

function renderChat() {
  return render(
    <MemoryRouter>
      <AuthProvider>
        <ChatProvider userId={1}>
          <ChatPage />
        </ChatProvider>
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe("ChatPage", () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => vi.restoreAllMocks());

  it("sends a question and renders the streamed, grounded answer", async () => {
    const fetchMock = mockBackend([
      sse("meta", { intent: "budget_status", tickers: [] }),
      sse("thinking", { token: "Checking dining budget." }),
      sse(null, { token: "You're **over** budget on dining." }),
      sse("done", {}),
    ]);
    const user = userEvent.setup();
    renderChat();

    await user.type(screen.getByLabelText("Ask about your finances"), "Am I over budget?{Enter}");

    expect(await screen.findByText("Am I over budget?")).toBeInTheDocument();
    expect(await screen.findByText("over")).toContainHTML("over"); // markdown bold rendered
    expect(screen.getByText("Using: Budgets")).toBeInTheDocument();
    expect(screen.getByText(/Thought for/)).toBeInTheDocument();
    const chatCall = fetchMock.mock.calls.find(([url]) => String(url) === "/api/chat/");
    expect(JSON.parse(String(chatCall?.[1]?.body)).message).toBe("Am I over budget?");
  });

  it("shows backend errors inline", async () => {
    mockBackend([sse("error", { error: "model server unavailable (ConnectError)" }), sse("done", {})]);
    const user = userEvent.setup();
    renderChat();
    await user.click(screen.getByText("Am I on budget?"));
    expect(await screen.findByRole("alert")).toHaveTextContent("model server unavailable");
  });

  it("persists the conversation per user", async () => {
    mockBackend([sse(null, { token: "Saved answer" }), sse("done", {})]);
    const user = userEvent.setup();
    const { unmount } = renderChat();
    await user.type(screen.getByLabelText("Ask about your finances"), "hello{Enter}");
    await screen.findByText("Saved answer");
    await waitFor(() => expect(localStorage.getItem("selfonomics.chat.1")).toContain("Saved answer"));
    unmount();
    renderChat();
    expect(screen.getByText("Saved answer")).toBeInTheDocument();
  });

  it("marks a saved answer and can ask the model again", async () => {
    const fetchMock = mockBackend([
      sse("meta", { intent: "account_balance", tickers: [], cached: true }),
      sse(null, { token: "You have 2400." }),
      sse("done", {}),
    ]);
    const user = userEvent.setup();
    renderChat();
    await user.type(screen.getByLabelText("Ask about your finances"), "What's my balance?{Enter}");
    await user.click(await screen.findByRole("button", { name: "Ask again" }));

    await waitFor(() => {
      const bodies = fetchMock.mock.calls
        .filter(([url]) => String(url) === "/api/chat/")
        .map(([, init]) => JSON.parse(String(init?.body)));
      expect(bodies.map((b) => [b.message, b.fresh])).toEqual([
        ["What's my balance?", undefined],
        ["What's my balance?", true],
      ]);
    });
    expect(fetchMock.mock.calls.filter(([url]) => String(url) === "/api/chat/prime/")).toHaveLength(1);
  });
});
