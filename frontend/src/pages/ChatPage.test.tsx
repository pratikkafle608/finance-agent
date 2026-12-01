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

  it("asks the backend to prime the model once the user is known", async () => {
    const fetchMock = mockBackend([]);
    renderChat();
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([url, init]) => url === "/api/chat/prime/" && init?.method === "POST")).toBe(true),
    );
  });

  it("joins a fast stream of tokens into one answer", async () => {
    const words = "You spent 191.00 on dining in September .".split(" ");
    mockBackend([
      sse("status", { status: "reading" }),
      ...words.map((w, i) => sse(null, { token: i ? ` ${w}` : w })),
      sse("done", {}),
    ]);
    const user = userEvent.setup();
    renderChat();
    await user.type(screen.getByLabelText("Ask about your finances"), "dining?{Enter}");
    expect(await screen.findByText("You spent 191.00 on dining in September .")).toBeInTheDocument();
    // No reasoning was streamed, so no "Thought for" panel either.
    expect(screen.queryByText(/Thought for/)).not.toBeInTheDocument();
  });
});
