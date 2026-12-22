import { useCallback, useEffect, useState } from "react";
import { API_URL, getAccessToken } from "./api";

type DocumentStatus = "processing" | "ready" | "failed";

type LibraryDocument = {
  document_id: string;
  filename: string;
  scope: "private" | "company";
  size_bytes: number;
  uploaded_at: string;
  status: DocumentStatus;
  detail: string | null;
};

type Props = {
  // Bumped by the parent after an upload, so the list reloads at once.
  refreshKey: number;
};

const POLL_MS = 3000;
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

function StatusPill({ doc }: { doc: LibraryDocument }) {
  if (doc.status === "ready") {
    return <span className="status-pill ready">Ready</span>;
  }
  if (doc.status === "failed") {
    return <span className="status-pill failed">Failed</span>;
  }
  return (
    <span className="status-pill processing">
      <span className="spinner" aria-hidden="true" />
      Processing
    </span>
  );
}

export default function DocumentLibrary({ refreshKey }: Props) {
  const [documents, setDocuments] = useState<LibraryDocument[] | null>(null);
  const [error, setError] = useState("");
  // When the list was last fetched: ages and the "slow" hint are measured from
  // here, so rendering stays pure and every row uses the same clock.
  const [checkedAt, setCheckedAt] = useState(0);

  const load = useCallback(async () => {
    try {
      const token = await getAccessToken();
      const response = await fetch(`${API_URL}/api/documents`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!response.ok) throw new Error(`Could not load documents (${response.status})`);

      const data: unknown = await response.json();
      const list = (data as { documents?: unknown })?.documents;
      if (!Array.isArray(list)) throw new Error("Unexpected response from the server.");

      setDocuments(list as LibraryDocument[]);
      setCheckedAt(Date.now());
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load documents.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  // Poll only while something is still processing; stop once all are settled.
  const processing = documents?.some((doc) => doc.status === "processing") ?? false;
  useEffect(() => {
    if (!processing) return;
    const timer = window.setTimeout(() => void load(), POLL_MS);
    return () => window.clearTimeout(timer);
  }, [documents, processing, load]);

  return (
    <section className="library" aria-label="Your documents">
      <div className="library-header">
        <h2>Documents</h2>
        {documents && <span className="library-count">{documents.length}</span>}
      </div>

      {error && (
        <p className="library-error" role="alert">
          {error}{" "}
          <button className="link-button" type="button" onClick={() => void load()}>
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
        <p className="library-empty">
          No documents yet. Upload a PDF and it will appear here while it's processed.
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
                  <span className="file-icon" aria-hidden="true">PDF</span>
                  <span className="file-name">{doc.filename}</span>
                </div>
                <div className="library-meta">
                  <span className={`scope-badge ${doc.scope}`}>
                    {doc.scope === "company" ? "Company" : "Private"}
                  </span>
                  <StatusPill doc={doc} />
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
