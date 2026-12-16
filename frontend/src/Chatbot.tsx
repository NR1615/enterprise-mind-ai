
import { useState, type FormEvent } from "react";
import { fetchAuthSession } from "aws-amplify/auth";

const API_URL =
  (
    import.meta as ImportMeta & {
      env?: { VITE_API_URL?: string };
    }
  ).env?.VITE_API_URL ?? "http://127.0.0.1:8000";

type Source = {
  source: string;
  page?: number;
};

type Message = {
  role: "user" | "assistant";
  content: string;
  sources?: Source[];
};

function parseAnswer(data: unknown): {
  answer: string;
  sources: Source[];
} {
  if (typeof data === "string") {
    return { answer: data, sources: [] };
  }

  if (!data || typeof data !== "object") {
    throw new Error("Unexpected chatbot response.");
  }

  const result = data as Record<string, unknown>;

  const answer =
    typeof result.answer === "string"
      ? result.answer
      : typeof result.response === "string"
        ? result.response
        : null;

  if (!answer) {
    throw new Error(
      "Backend did not return an answer. Check rag_service.py."
    );
  }

  const sources: Source[] = [];

  if (Array.isArray(result.sources)) {
    for (const item of result.sources) {
      if (!item || typeof item !== "object") continue;

      const source = item as Record<string, unknown>;
      const sourceName =
        typeof source.source === "string"
          ? source.source
          : typeof source.document === "string"
            ? source.document
            : typeof source.path === "string"
              ? source.path
              : null;

      if (sourceName) {
        sources.push({
          source: sourceName,
          page:
            typeof source.page === "number"
              ? source.page
              : undefined,
        });
      }
    }
  }

  return { answer, sources };
}

export default function Chatbot() {
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  async function sendMessage(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();

    const text = question.trim();
    if (!text || loading) return;

    setMessages((previous) => [
      ...previous,
      { role: "user", content: text },
    ]);

    setQuestion("");
    setError("");
    setLoading(true);

    try {
      const session = await fetchAuthSession();
      const accessToken =
        session.tokens?.accessToken?.toString();

      if (!accessToken) {
        throw new Error("Session expired. Please sign in again.");
      }

      const response = await fetch(`${API_URL}/rag/chat`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${accessToken}`,
        },
        body: JSON.stringify({
          message: text,
        }),
      });

      if (!response.ok) {
        const details = await response.json().catch(() => null);

        throw new Error(
          typeof details?.detail === "string"
            ? details.detail
            : `Chat request failed (${response.status})`
        );
      }

      const data: unknown = await response.json();
      const result = parseAnswer(data);

      setMessages((previous) => [
        ...previous,
        {
          role: "assistant",
          content: result.answer,
          sources: result.sources,
        },
      ]);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to process your question."
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="chatbot">
      <div className="chatbot-header">
        <h2>EnterpriseMind AI Chatbot</h2>
        <span>Indexed knowledge</span>
      </div>

      <div className="chat-messages" aria-live="polite">
        {messages.length === 0 && (
          <p>Ask your first question to get started.</p>
        )}

        {messages.map((message, index) => (
          <article
            key={index}
            className={`chat-message ${message.role}`}
          >
            <strong>
              {message.role === "user" ? "You" : "EnterpriseMind AI"}
            </strong>

            <p>{message.content}</p>

            {message.sources &&
              message.sources.length > 0 && (
                <div className="chat-sources">
                  <strong>Sources</strong>
                  {message.sources.map((source, i) => (
                    <p key={i}>
                      {source.source}
                      {source.page !== undefined
                        ? ` — Page ${source.page}`
                        : ""}
                    </p>
                  ))}
                </div>
              )}
          </article>
        ))}

        {loading && <p>Searching documents and generating answer...</p>}
      </div>

      {error && <p role="alert" className="chat-error">{error}</p>}

      <form onSubmit={sendMessage} className="chat-form">
        <input
          type="text"
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          placeholder="Ask about your company documents..."
          disabled={loading}
          aria-label="Your question"
        />

        <button
          type="submit"
          disabled={loading || !question.trim()}
        >
          {loading ? "Thinking..." : "Send"}
        </button>
      </form>
    </section>
  );
}
