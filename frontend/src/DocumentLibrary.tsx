import type { LibraryDocument } from "./api";

type Props = {
  documents: LibraryDocument[] | null;
  error: string;
  checkedAt: number;
  onRetry: () => void;
};

// A file still processing after this long probably needs attention:
// the worker may not be running, or the message went to the dead-letter queue.
const SLOW_AFTER_MS = 5 * 60 * 1000;

function formatSize(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatAge(iso: string, now: number): string {
  const seconds = Math.max(0, (now - new Date(iso).getTime()) / 1000);
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}

export function StatusPill({ status }: { status: LibraryDocument["status"] }) {
  if (status === "ready") return <span className="pill ready">Ready</span>;
  if (status === "failed") return <span className="pill failed">Failed</span>;
  return (
    <span className="pill processing">
      <span className="spinner" aria-hidden="true" />
      Processing
    </span>
  );
}

export default function DocumentLibrary({ documents, error, checkedAt, onRetry }: Props) {
  return (
    <section className="library" aria-label="Your documents">
      <div className="section-label">
        Documents
        {documents && <span className="count">{documents.length}</span>}
      </div>

      {error && (
        <p className="library-note error" role="alert">
          {error}{" "}
          <button className="link-button" type="button" onClick={onRetry}>
            Retry
          </button>
        </p>
      )}

      {documents === null && !error && (
        <ul className="library-list" aria-busy="true">
          {[0, 1, 2].map((i) => (
            <li key={i} className="library-item skeleton" />
          ))}
        </ul>
      )}

      {documents?.length === 0 && (
        <p className="library-note">
          No documents yet. Attach a PDF in the chat box to get started.
        </p>
      )}

      {documents && documents.length > 0 && (
        <ul className="library-list" aria-live="polite">
          {documents.map((doc) => {
            const slow =
              doc.status === "processing" &&
              checkedAt - new Date(doc.uploaded_at).getTime() > SLOW_AFTER_MS;
            return (
              <li key={doc.document_id} className={`library-item ${doc.status}`}>
                <div className="library-file" title={doc.filename}>
                  <span className="file-icon" aria-hidden="true">
                    PDF
                  </span>
                  <span className="file-name">{doc.filename}</span>
                </div>
                <div className="library-meta">
                  <span className={`pill scope ${doc.scope}`}>
                    {doc.scope === "company" ? "Company" : "Private"}
                  </span>
                  <StatusPill status={doc.status} />
                  <span className="library-sub">
                    {formatSize(doc.size_bytes)} · {formatAge(doc.uploaded_at, checkedAt)}
                  </span>
                </div>
                {doc.status === "failed" && doc.detail && (
                  <p className="library-detail">{doc.detail}</p>
                )}
                {slow && (
                  <p className="library-detail">
                    Taking longer than usual. Is the ingestion worker running?
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
