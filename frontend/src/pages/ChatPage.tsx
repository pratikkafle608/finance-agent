import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ArrowUp, Brain, ChartLine, ChartPie, ChevronDown, Square, Target, TriangleAlert, Wallet } from "lucide-react";
import { primeChat } from "../api/chatStream";
import { useChat, type ChatMessage } from "../state/chat";
import { useAuth } from "../state/auth";
import { INTENT_LABELS } from "../lib/format";
import { BrandMark } from "../components/Layout";

const SUGGESTIONS = [
  { icon: ChartPie, title: "Where did my money go?", prompt: "How much did I spend this month, and on what?" },
  { icon: Wallet, title: "Am I on budget?", prompt: "Am I over budget in any category this month?" },
  { icon: ChartLine, title: "Market check-in", prompt: "What's the latest news on my watchlist and how does it affect me?" },
  { icon: Target, title: "Plan ahead", prompt: "Based on my cash flow, how can I reach my savings goals faster?" },
];

function ThinkingPanel({ message }: { message: ChatMessage }) {
  const active = message.status === "thinking";
  if (!active && !message.thinking) return null;
  const seconds = message.thinkingMs ? Math.max(1, Math.round(message.thinkingMs / 1000)) : null;
  return (
    <details className="thinking">
      <summary>
        {active ? <span className="pulse-dot" aria-hidden /> : <Brain size={14} />}
        {active ? "Reasoning over your data…" : message.cached ? "Reasoning" : `Thought for ${seconds ?? "a few"} seconds`}
        {message.thinking && <ChevronDown size={14} />}
      </summary>
      {message.thinking && <div className="thinking-body">{message.thinking}</div>}
    </details>
  );
}

/** The exact figures from the analysis libraries, so the reworded answer can be checked at a glance. */
function AnalysisFacts({ message }: { message: ChatMessage }) {
  if (!message.analysis?.length) return null;
  return (
    <details className="thinking analysis-facts">
      <summary>
        <ChartLine size={14} />
        Exact figures from the analysis ({message.analysis.map((s) => s.ticker).join(", ")})
        <ChevronDown size={14} />
      </summary>
      <div className="thinking-body">
        {message.analysis.map((stock) => (
          <div key={stock.ticker}>
            <strong>
              {stock.ticker} · {stock.name}
            </strong>
            <ul>
              {stock.facts.map((fact) => (
                <li key={fact}>{fact}</li>
              ))}
            </ul>
          </div>
        ))}
        <div className="muted small">Computed with pandas and the ta library from daily Yahoo Finance prices.</div>
      </div>
    </details>
  );
}

function AssistantMessage({ message, onAskAgain }: { message: ChatMessage; onAskAgain?: () => void }) {
  const label = message.intent ? INTENT_LABELS[message.intent] : undefined;
  const typing = message.status === "answering";
  return (
    <div className="msg msg-bot">
      <div className="bot-avatar" aria-hidden>
        <BrandMark size={16} />
      </div>
      <div className="content">
        {(label || message.tickers?.length) && (
          <div className="msg-meta">
            {label && <span className="chip">Using: {label}</span>}
            {message.tickers?.map((t) => (
              <span key={t} className="chip">
                ${t}
              </span>
            ))}
          </div>
        )}
        <ThinkingPanel message={message} />
        {message.content && (
          <div className={`markdown${typing ? " cursor" : ""}`}>
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{message.content}</ReactMarkdown>
          </div>
        )}
        {message.corrected?.length ? (
          <div className="muted small" role="note" style={{ marginTop: 8 }}>
            The model's wording changed some figures ({message.corrected.join("; ")}), so this shows the analysis exactly as computed.
          </div>
        ) : null}
        <AnalysisFacts message={message} />
        {message.cached && message.status === "done" && (
          <div className="muted small" style={{ marginTop: 8 }}>
            Saved answer; your data hasn't changed since.{" "}
            {onAskAgain && (
              <button type="button" className="btn btn-ghost btn-sm" onClick={onAskAgain}>
                Ask again
              </button>
            )}
          </div>
        )}
        {message.error && (
          <div className="error-banner" role="alert" style={{ marginTop: message.content ? 10 : 0 }}>
            <TriangleAlert size={16} style={{ flex: "none", marginTop: 2 }} />
            <span>{message.error}</span>
          </div>
        )}
      </div>
    </div>
  );
}

export default function ChatPage() {
  const { messages, streaming, send, stop } = useChat();
  const { user } = useAuth();
  const [draft, setDraft] = useState("");
  const scrollRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const stickToBottom = useRef(true);
  const location = useLocation();
  const navigate = useNavigate();

  // Other sections link here with a ready-made question.
  useEffect(() => {
    const ask = (location.state as { ask?: string } | null)?.ask;
    if (ask) {
      send(ask);
      navigate(".", { replace: true, state: null });
    }
  }, [location.state, navigate, send]);

  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (el && stickToBottom.current) el.scrollTop = el.scrollHeight;
  }, [messages]);

  useLayoutEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`;
    // Only show a scrollbar once the text outgrows the max height.
    el.style.overflowY = el.scrollHeight > 200 ? "auto" : "hidden";
  }, [draft]);

  useEffect(() => textareaRef.current?.focus(), []);

  useEffect(() => primeChat(), []);

  const submit = (text = draft) => {
    if (!text.trim() || streaming) return;
    stickToBottom.current = true;
    send(text);
    setDraft("");
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  };

  const onScroll = () => {
    const el = scrollRef.current;
    if (el) stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  };

  const name = user?.first_name || user?.username;

  return (
    <div className="chat">
      <div className="chat-scroll" ref={scrollRef} onScroll={onScroll}>
        <div className="chat-column">
          {messages.length === 0 ? (
            <div className="welcome">
              <div className="bot-avatar">
                <BrandMark size={28} />
              </div>
              <h1>Hi{name ? `, ${name}` : ""}. What would you like to know?</h1>
              <p>Answers are grounded in your accounts, spending, budgets, goals and watchlist.</p>
              <div className="suggestions">
                {SUGGESTIONS.map(({ icon: Icon, title, prompt }) => (
                  <button key={title} className="suggestion" onClick={() => submit(prompt)}>
                    <Icon size={18} />
                    <div>
                      <strong>{title}</strong>
                      <span>{prompt}</span>
                    </div>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((m, i) =>
              m.role === "user" ? (
                <div key={m.id} className="msg msg-user">
                  <div className="bubble">{m.content}</div>
                </div>
              ) : (
                <AssistantMessage
                  key={m.id}
                  message={m}
                  onAskAgain={
                    streaming || messages[i - 1]?.role !== "user" ? undefined : () => send(messages[i - 1].content, true)
                  }
                />
              ),
            )
          )}
        </div>
      </div>

      <div className="composer-wrap">
        <form
          className="composer"
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          <label htmlFor="chat-input" className="sr-only">
            Ask about your finances
          </label>
          <textarea
            id="chat-input"
            ref={textareaRef}
            rows={1}
            value={draft}
            placeholder="Ask about your spending, budgets, goals or stocks…"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={onKeyDown}
          />
          {streaming ? (
            <button type="button" className="send-btn" onClick={stop} title="Stop generating" aria-label="Stop generating">
              <Square size={16} fill="currentColor" />
            </button>
          ) : (
            <button type="submit" className="send-btn" disabled={!draft.trim()} title="Send" aria-label="Send">
              <ArrowUp size={20} />
            </button>
          )}
        </form>
        <div className="composer-hint">
          Runs locally on DeepSeek-R1 via Ollama · Enter to send, Shift+Enter for a new line · Not professional advice
        </div>
      </div>
    </div>
  );
}
