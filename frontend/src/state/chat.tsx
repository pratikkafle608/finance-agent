import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { streamChat, type ChatTurn, type StockFacts } from "../api/chatStream";

export type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  thinking?: string;
  thinkingMs?: number;
  intent?: string;
  tickers?: string[];
  /** Exact analysis figures the answer was written from. */
  analysis?: StockFacts[];
  /** Why the model's wording was replaced by the exact analysis, if it was. */
  corrected?: string[];
  error?: string;
  status?: "thinking" | "answering" | "done";
};

type ChatState = {
  messages: ChatMessage[];
  streaming: boolean;
  send: (text: string) => void;
  stop: () => void;
  reset: () => void;
};

const ChatContext = createContext<ChatState | null>(null);
const HISTORY_TURNS = 6;

const newId = () => Math.random().toString(36).slice(2, 10);

function load(key: string, legacyKey?: string): ChatMessage[] {
  try {
    const raw = localStorage.getItem(key) ?? (legacyKey ? localStorage.getItem(legacyKey) : null);
    const parsed = raw ? (JSON.parse(raw) as ChatMessage[]) : [];
    // A reload mid-answer leaves a message that will never finish.
    return parsed.map((m) => (m.status && m.status !== "done" ? { ...m, status: "done" } : m));
  } catch {
    return [];
  }
}

/**
 * Holds the conversation above the router so an answer keeps streaming while
 * the user browses other sections, and persists it per user in localStorage.
 */
export function ChatProvider({ userId, children }: { userId: number; children: ReactNode }) {
  const storageKey = `selfonomics.chat.${userId}`;
  // Chats saved before the app was renamed live under the old key.
  const [messages, setMessages] = useState<ChatMessage[]>(() => load(storageKey, `finance-agent.chat.${userId}`));
  const [streaming, setStreaming] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const messagesRef = useRef(messages);
  messagesRef.current = messages;

  // Saved at most once a second while an answer streams in (serializing the
  // whole chat on every frame would slow the typing), and right away otherwise.
  const lastSaved = useRef(0);
  useEffect(() => {
    const save = () => {
      lastSaved.current = Date.now();
      try {
        localStorage.setItem(storageKey, JSON.stringify(messagesRef.current));
      } catch {
        /* storage full or blocked: the chat still works for this session */
      }
    };
    const wait = streaming ? 1000 - (Date.now() - lastSaved.current) : 0;
    if (wait <= 0) {
      save();
      return;
    }
    const timer = setTimeout(save, wait);
    return () => clearTimeout(timer);
  }, [messages, storageKey, streaming]);

  const patch = useCallback((id: string, update: (m: ChatMessage) => ChatMessage) => {
    setMessages((all) => all.map((m) => (m.id === id ? update(m) : m)));
  }, []);

  const send = useCallback(
    (text: string) => {
      const question = text.trim();
      if (!question || controller.current) return;

      const history: ChatTurn[] = messagesRef.current
        .filter((m) => m.content && !m.error)
        .slice(-HISTORY_TURNS)
        .map((m) => ({ role: m.role, content: m.content }));
      const replyId = newId();
      setMessages((all) => [
        ...all,
        { id: newId(), role: "user", content: question },
        { id: replyId, role: "assistant", content: "", thinking: "", status: "thinking" },
      ]);
      setStreaming(true);

      const abort = new AbortController();
      controller.current = abort;
      const started = performance.now();
      let answerStarted = false;

      // Tokens arrive faster than the screen redraws; render them in one
      // batch per frame instead of re-rendering the chat for every token.
      let pendingText = "";
      let pendingThinking = "";
      let frame: number | null = null;
      const flush = () => {
        frame = null;
        if (!pendingText && !pendingThinking) return;
        const text = pendingText;
        const thinking = pendingThinking;
        pendingText = pendingThinking = "";
        patch(replyId, (m) => ({ ...m, content: m.content + text, thinking: (m.thinking ?? "") + thinking }));
      };
      const schedule = () => {
        if (frame === null) frame = requestAnimationFrame(flush);
      };
      const flushNow = () => {
        if (frame !== null) cancelAnimationFrame(frame);
        flush();
      };

      streamChat(
        question,
        history,
        (event) => {
          if (event.type !== "token" && event.type !== "thinking") flushNow();
          switch (event.type) {
            case "meta":
              patch(replyId, (m) => ({ ...m, intent: event.intent, tickers: event.tickers }));
              break;
            case "analysis":
              patch(replyId, (m) => ({ ...m, analysis: event.stocks }));
              break;
            case "replace":
              patch(replyId, (m) => ({ ...m, content: event.content, corrected: event.problems }));
              break;
            case "thinking":
              pendingThinking += event.token;
              schedule();
              break;
            case "token":
              pendingText += event.token;
              if (!answerStarted) {
                // The first words show at once, not a frame later.
                answerStarted = true;
                const elapsed = performance.now() - started;
                flushNow();
                patch(replyId, (m) => ({ ...m, status: "answering", thinkingMs: elapsed }));
              } else {
                schedule();
              }
              break;
            case "error":
              patch(replyId, (m) => ({ ...m, error: event.error }));
              break;
            case "done":
              patch(replyId, (m) => ({ ...m, status: "done" }));
              break;
          }
        },
        abort.signal,
      )
        .catch((error: unknown) => {
          flushNow();
          const aborted = error instanceof DOMException && error.name === "AbortError";
          patch(replyId, (m) => ({
            ...m,
            status: "done",
            error: aborted ? (m.content ? undefined : "Stopped.") : "Couldn't reach the assistant. Is the backend running?",
          }));
        })
        .finally(() => {
          flushNow();
          controller.current = null;
          setStreaming(false);
        });
    },
    [patch],
  );

  const stop = useCallback(() => controller.current?.abort(), []);

  const reset = useCallback(() => {
    controller.current?.abort();
    setMessages([]);
  }, []);

  return (
    <ChatContext.Provider value={{ messages, streaming, send, stop, reset }}>{children}</ChatContext.Provider>
  );
}

export function useChat(): ChatState {
  const context = useContext(ChatContext);
  if (!context) throw new Error("useChat must be used inside ChatProvider");
  return context;
}
