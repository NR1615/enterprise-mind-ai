import { useRef, useState, type DragEvent } from "react";
import { checkUpload, deleteDocument, uploadDocument, type LibraryDocument, type Scope } from "./api";
import { displayName, formatAge, formatSize } from "./documentFormat";
import { StatusPill } from "./documentUi";
import { BuildingIcon, LockIcon, TrashIcon, UploadIcon } from "./icons";
import { useToast } from "./toasts";

// Gives each upload in progress its own row key.
let uploadSeq = 0;

type Props = {
  documents: LibraryDocument[] | null;
  error: string;
  checkedAt: number;
  tenantId: string;
  isAdmin: boolean;
  onChanged: () => void;
  // "Ask": a personal file is attached to a new chat; a company file becomes its focus.
  onAsk: (doc: LibraryDocument) => void;
};

type Upload = { id: string; name: string; progress: number };

// A file still processing after this long probably needs attention:
// the worker may not be running, or the message went to the dead-letter queue.
const SLOW_AFTER_MS = 5 * 60 * 1000;

const VAULTS: Record<Scope, { title: string; icon: typeof LockIcon; describe: (tenant: string) => string }> = {
  private: {
    title: "My vault",
    icon: LockIcon,
    describe: () =>
      "Only you can see these. They're never added to the shared search: attach one to a chat when you want to ask about it.",
  },
  company: {
    title: "Company vault",
    icon: BuildingIcon,
    describe: (tenant) => `Searched in every chat by everyone at ${tenant}.`,
  },
};

function Vault({ scope, ...props }: Props & { scope: Scope }) {
  const notify = useToast();
  const input = useRef<HTMLInputElement>(null);
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Set<string>>(new Set());
  const [dragOver, setDragOver] = useState(false);

  const vault = VAULTS[scope];
  const canChange = scope === "private" || props.isAdmin;
  const docs = (props.documents ?? []).filter((d) => d.scope === scope && !deleting.has(d.document_id));

  async function add(files: File[]) {
    for (const file of files) {
      const problem = checkUpload(file);
      if (problem) {
        notify(`${file.name}: ${problem}`, "error");
        continue;
      }
      const id = `upload-${uploadSeq++}`;
      setUploads((all) => [...all, { id, name: file.name, progress: 0 }]);
      try {
        await uploadDocument(file, scope, (progress) =>
          setUploads((all) => all.map((u) => (u.id === id ? { ...u, progress } : u)))
        );
        props.onChanged();
      } catch (err) {
        notify(`${file.name}: ${err instanceof Error ? err.message : "upload failed"}`, "error");
      } finally {
        setUploads((all) => all.filter((u) => u.id !== id));
      }
    }
  }

  async function remove(doc: LibraryDocument) {
    setConfirming(null);
    setDeleting((all) => new Set(all).add(doc.document_id)); // hide it at once
    try {
      await deleteDocument(scope, doc.document_id);
      notify(`${doc.filename} deleted.`);
      props.onChanged();
    } catch (err) {
      setDeleting((all) => {
        const next = new Set(all);
        next.delete(doc.document_id);
        return next;
      });
      notify(err instanceof Error ? err.message : "Could not delete the file.", "error");
    }
  }

  const dropProps = canChange
    ? {
        onDragOver(event: DragEvent) {
          if (!event.dataTransfer.types.includes("Files")) return;
          event.preventDefault();
          setDragOver(true);
        },
        onDragLeave() {
          setDragOver(false);
        },
        onDrop(event: DragEvent) {
          event.preventDefault();
          setDragOver(false);
          void add(Array.from(event.dataTransfer.files));
        },
      }
    : {};

  const Icon = vault.icon;

  return (
    <section className={`vault ${scope} ${dragOver ? "drag-over" : ""}`} aria-labelledby={`vault-${scope}`} {...dropProps}>
      <header className="vault-header">
        <span className="vault-icon" aria-hidden="true">
          <Icon size={20} />
        </span>
        <div className="vault-heading">
          <h2 id={`vault-${scope}`}>
            {vault.title}
            {props.documents && <span className="count">{docs.length}</span>}
          </h2>
          <p>{vault.describe(props.tenantId)}</p>
        </div>
        {canChange ? (
          <>
            <button className="add-button" type="button" onClick={() => input.current?.click()}>
              <UploadIcon size={15} />
              Add
            </button>
            <input
              ref={input}
              type="file"
              accept=".pdf,application/pdf"
              multiple
              hidden
              onChange={(event) => {
                void add(Array.from(event.target.files ?? []));
                event.target.value = "";
              }}
            />
          </>
        ) : (
          <span className="vault-note">Only admins can add here</span>
        )}
      </header>

      <ul className="vault-files">
        {uploads.map((upload) => (
          <li key={upload.id} className="vault-file uploading">
            <span className="file-badge" aria-hidden="true">PDF</span>
            <span className="vault-file-name">{upload.name}</span>
            <span
              className="progress"
              role="progressbar"
              aria-label={`Uploading ${upload.name}`}
              aria-valuenow={Math.round(upload.progress * 100)}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <span style={{ width: `${upload.progress * 100}%` }} />
            </span>
          </li>
        ))}

        {props.documents === null &&
          !props.error &&
          [0, 1].map((i) => <li key={i} className="vault-file skeleton" aria-hidden="true" />)}

        {docs.map((doc) => {
          const slow = doc.status === "processing" && props.checkedAt - new Date(doc.uploaded_at).getTime() > SLOW_AFTER_MS;
          return (
            <li key={doc.document_id} className={`vault-file ${doc.status}`}>
              <span className="file-badge" aria-hidden="true">PDF</span>
              <div className="vault-file-main">
                <span className="vault-file-name" title={doc.filename}>
                  {displayName(doc.filename)}
                </span>
                <span className="vault-file-meta">
                  <StatusPill status={doc.status} />
                  {formatSize(doc.size_bytes)} · {formatAge(doc.uploaded_at, props.checkedAt)}
                </span>
                {doc.status === "failed" && doc.detail && <span className="vault-file-error">{doc.detail}</span>}
                {slow && <span className="vault-file-error">Taking longer than usual. Is the ingestion worker running?</span>}
              </div>

              {confirming === doc.document_id ? (
                <span className="vault-confirm">
                  Delete for good?
                  <button type="button" className="danger-link" onClick={() => void remove(doc)}>
                    Delete
                  </button>
                  <button type="button" className="plain-link" onClick={() => setConfirming(null)}>
                    Cancel
                  </button>
                </span>
              ) : (
                <span className="vault-file-actions">
                  <button
                    type="button"
                    className="ask-button"
                    disabled={doc.status !== "ready"}
                    onClick={() => props.onAsk(doc)}
                  >
                    Ask
                  </button>
                  {canChange && (
                    <button
                      type="button"
                      className="icon-button small"
                      aria-label={`Delete ${doc.filename}`}
                      onClick={() => setConfirming(doc.document_id)}
                    >
                      <TrashIcon size={14} />
                    </button>
                  )}
                </span>
              )}
            </li>
          );
        })}
      </ul>

      {props.documents !== null && docs.length === 0 && uploads.length === 0 && (
        <div className="vault-empty">
          {canChange ? "Drop PDFs here, or use Add." : "No company documents yet."}
        </div>
      )}
    </section>
  );
}

export default function VaultsPage(props: Props) {
  return (
    <div className="vaults-page">
      <div className="vaults-inner">
        <header className="vaults-intro">
          <h1>Vaults</h1>
          <p>
            Your files and your company's, kept apart. Names and status are shown here; the content only ever appears
            as quoted passages in answers.
          </p>
          {props.error && (
            <p className="vault-file-error" role="alert">
              {props.error}
            </p>
          )}
        </header>
        <div className="vault-grid">
          <Vault scope="private" {...props} />
          <Vault scope="company" {...props} />
        </div>
      </div>
    </div>
  );
}
