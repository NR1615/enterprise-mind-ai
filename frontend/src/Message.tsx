import { memo, useState, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Source } from "./api";
import { CheckIcon, CopyIcon, FileIcon } from "./icons";

export type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  sources: Source[];
  // streaming: text still arriving; stopped: the user pressed Stop; error: it broke part-way
  status: "streaming" | "done" | "stopped" | "error";
  error?: string;
};

const CITE_HREF = "#cite-";

/**
 * Turn "[1]" and "[1][3]" into links the renderer below shows as chips.
 * Only numbers that match a real source become chips, so a model that
 * invents "[7]" doesn't produce a chip that leads nowhere.
 */
function linkCitations(text: string, sources: Source[]): string {
  const known = new Set(sources.map((s) => s.citation));
  return text.replace(/\[(\d{1,2})\]/g, (match, n: string) =>
    known.has(`[${n}]`) ? `[${n}](${CITE_HREF}${n})` : match
  );
}

function shortName(filename: string): string {
  return filename.replace(/\.pdf$/i, "");
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      className="icon-button small"
      type="button"
      aria-label={copied ? "Copied" : "Copy answer"}
      title={copied ? "Copied" : "Copy"}
      onClick={async () => {
        await navigator.clipboard.writeText(text);
        setCopied(true);
        window.setTimeout(() => setCopied(false), 1500);
      }}
    >
      {copied ? <CheckIcon size={15} /> : <CopyIcon size={15} />}
    </button>
  );
}

function Message({ message }: { message: ChatMessage }) {
  const [openCitation, setOpenCitation] = useState<string | null>(null);

  if (message.role === "user") {
    return (
      <div className="message user">
        <div className="bubble">{message.content}</div>
      </div>
    );
  }

  const toggle = (citation: string) =>
    setOpenCitation((current) => (current === citation ? null : citation));

  const components: Components = {
    a({ href, children }) {
      if (href?.startsWith(CITE_HREF)) {
        const citation = `[${href.slice(CITE_HREF.length)}]`;
        return (
          <button
            type="button"
            className={`cite-chip ${openCitation === citation ? "active" : ""}`}
            aria-label={`Show source ${citation}`}
            aria-expanded={openCitation === citation}
            onClick={() => toggle(citation)}
          >
            {children}
          </button>
        );
      }
      // Ordinary links from the model open in a new tab and can't reach this window.
      return (
        <a href={href} target="_blank" rel="noopener noreferrer">
          {children}
        </a>
      );
    },
  };

  const open = message.sources.find((s) => s.citation === openCitation);
  const waiting = message.status === "streaming" && message.content === "";

  return (
    <div className="message assistant">
      <div className="avatar" aria-hidden="true">
        E
      </div>
      <div className="message-body">
        {waiting ? (
          <div className="thinking" aria-label="Searching your documents">
            <span className="dot" />
            <span className="dot" />
            <span className="dot" />
            <span className="thinking-text">Searching your documents</span>
          </div>
        ) : (
          <div className={`markdown ${message.status === "streaming" ? "streaming" : ""}`}>
            {/* No raw HTML is rendered: answers are text and markdown only. */}
            <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
              {linkCitations(message.content, message.sources)}
            </ReactMarkdown>
          </div>
        )}

        {message.status === "stopped" && <p className="message-note">Stopped.</p>}
        {message.status === "error" && (
          <p className="message-note error" role="alert">
            {message.error ?? "Something went wrong."}
          </p>
        )}

        {message.sources.length > 0 && message.status !== "streaming" && (
          <SourceList sources={message.sources} open={openCitation} onToggle={toggle} />
        )}

        {open && (
          <figure className="source-card">
            <figcaption>
              <FileIcon size={14} />
              <strong>{shortName(open.source)}</strong>
              <span>page {open.page}</span>
            </figcaption>
            <blockquote>{open.excerpt || "No preview available for this passage."}</blockquote>
          </figure>
        )}

        {message.status !== "streaming" && message.content && (
          <div className="message-actions">
            <CopyButton text={message.content} />
          </div>
        )}
      </div>
    </div>
  );
}

function SourceList({
  sources,
  open,
  onToggle,
}: {
  sources: Source[];
  open: string | null;
  onToggle: (citation: string) => void;
}): ReactNode {
  return (
    <div className="sources" aria-label="Sources">
      {sources.map((source) => (
        <button
          key={source.citation}
          type="button"
          className={`source-chip ${open === source.citation ? "active" : ""}`}
          aria-expanded={open === source.citation}
          onClick={() => onToggle(source.citation)}
          title={`${source.source}, page ${source.page}`}
        >
          <span className="source-number">{source.citation.replace(/[[\]]/g, "")}</span>
          <span className="source-name">{shortName(source.source)}</span>
          <span className="source-page">p. {source.page}</span>
        </button>
      ))}
    </div>
  );
}

// Re-render a finished message only when it changes, not on every streamed word of the next one.
export default memo(Message);
