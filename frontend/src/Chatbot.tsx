
import { useState, type FormEvent } from "react";
import { API_URL, getAccessToken } from "./api";

type Source = {
  source: string;
  page?: number;
};

type Message = {
  role: "user" | "assistant";
  content: string;
  sources?: Source[];
};

// Validate the /rag/chat response (RagResponse in backend/app/schemas.py)
// instead of trusting its shape blindly.
function parseAnswer(data: unknown): {
  answer: string;
  sources: Source[];
} {
  const result = (data ?? {}) as Record<string, unknown>;

  if (typeof result.answer !== "string") {
    throw new Error("Unexpected response from the server.");
  }

  const sources: Source[] = [];

  if (Array.isArray(result.sources)) {
    for (const item of result.sources) {
      const source = (item ?? {}) as Record<string, unknown>;

      if (typeof source.source === "string") {
        sources.push({
          source: source.source,
          page: typeof source.page === "number" ? source.page : undefined,
        });
      }
    }
  }

  return { answer: result.answer, sources };
}

export default function Chatbot() {
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  // Set by the server on the first answer; sent with every follow-up so the
  // server can load this conversation's earlier turns.
  const [conversationId, setConversationId] = useState<string | null>(null);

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
      const accessToken = await getAccessToken();

      const response = await fetch(`${API_URL}/rag/chat`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${accessToken}`,
        },
        body: JSON.stringify({
          message: text,
          conversation_id: conversationId,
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
      const id = (data as { conversation_id?: unknown }).conversation_id;
      if (typeof id === "string") setConversationId(id);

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
