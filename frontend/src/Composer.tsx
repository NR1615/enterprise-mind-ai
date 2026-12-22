import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import type { LibraryDocument } from "./api";
import { displayName } from "./documentFormat";
import {
  ArrowUpIcon,
  BuildingIcon,
  CheckIcon,
  ChevronIcon,
  CloseIcon,
  FileIcon,
  LockIcon,
  PlusIcon,
  StopIcon,
  TargetIcon,
  UploadIcon,
} from "./icons";

export type AttachmentChip = {
  key: string;
  name: string;
  // uploading → processing (the worker extracts its text) → ready, or failed
  state: "uploading" | "processing" | "ready" | "failed";
  progress: number;
  error?: string;
};

type Props = {
  busy: boolean; // an answer is streaming
  attachments: AttachmentChip[];
  focus: LibraryDocument | null; // answer from this company document only
  myFiles: LibraryDocument[]; // ready files in My vault
  companyFiles: LibraryDocument[]; // ready files in the Company vault
  attachedIds: Set<string>;
  maxAttachments: number;
  onSend: (text: string) => void;
  onStop: () => void;
  onUploadFiles: (files: File[]) => void;
  onToggleAttach: (doc: LibraryDocument) => void;
  onRemoveAttachment: (key: string) => void;
  onFocus: (doc: LibraryDocument | null) => void;
};

const MAX_HEIGHT_PX = 220;

function AddMenu(props: Props & { onClose: () => void; onUpload: () => void }) {
  const [panel, setPanel] = useState<"root" | "mine" | "company">("root");
  const menu = useRef<HTMLDivElement>(null);
  const { onClose } = props;

  // Close on a click outside or on Escape, like any menu.
  useEffect(() => {
    function onPointer(event: MouseEvent) {
      if (menu.current && !menu.current.contains(event.target as Node)) onClose();
    }
    function onKey(event: globalThis.KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [onClose]);

  const full = props.attachedIds.size >= props.maxAttachments;

  return (
    <div className="add-menu" ref={menu} role="menu">
      {panel === "root" && (
        <>
          <button type="button" role="menuitem" onClick={props.onUpload}>
            <UploadIcon size={16} />
            <span>
              Upload a file
              <small>Saved to My vault and attached</small>
            </span>
          </button>
          <button type="button" role="menuitem" onClick={() => setPanel("mine")}>
            <LockIcon size={16} />
            <span>
              Attach from My vault
              <small>{props.myFiles.length} ready</small>
            </span>
            <ChevronIcon size={14} className="menu-chevron" />
          </button>
          <button type="button" role="menuitem" onClick={() => setPanel("company")}>
            <TargetIcon size={16} />
            <span>
              Focus on a company document
              <small>Answer from that one only</small>
            </span>
            <ChevronIcon size={14} className="menu-chevron" />
          </button>
        </>
      )}

      {panel !== "root" && (
        <>
          <button type="button" className="menu-back" onClick={() => setPanel("root")}>
            ‹ Back
          </button>
          <div className="menu-list">
            {(panel === "mine" ? props.myFiles : props.companyFiles).map((doc) => {
              const selected =
                panel === "mine" ? props.attachedIds.has(doc.document_id) : props.focus?.document_id === doc.document_id;
              return (
                <button
                  key={doc.document_id}
                  type="button"
                  role="menuitemcheckbox"
                  aria-checked={selected}
                  disabled={panel === "mine" && !selected && full}
                  onClick={() => {
                    if (panel === "mine") props.onToggleAttach(doc);
                    else {
                      props.onFocus(selected ? null : doc);
                      onClose();
                    }
                  }}
                >
                  {panel === "mine" ? <LockIcon size={15} /> : <BuildingIcon size={15} />}
                  <span className="menu-file">{displayName(doc.filename)}</span>
                  {selected && <CheckIcon size={15} />}
                </button>
              );
            })}
            {(panel === "mine" ? props.myFiles : props.companyFiles).length === 0 && (
              <p className="menu-empty">
                {panel === "mine" ? "No ready files in My vault yet." : "No ready company documents yet."}
              </p>
            )}
            {panel === "mine" && full && <p className="menu-empty">Up to {props.maxAttachments} files per chat.</p>}
          </div>
        </>
      )}
    </div>
  );
}

export default function Composer(props: Props) {
  const { busy, attachments, focus, onSend } = props;
  const [text, setText] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const textarea = useRef<HTMLTextAreaElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  // A question can't be sent until every attached file can be read.
  const waitingFor = attachments.find((a) => a.state === "uploading" || a.state === "processing");

  // Grow with the text, up to a limit, then scroll inside the box.
  useEffect(() => {
    const box = textarea.current;
    if (!box) return;
    box.style.height = "auto";
    box.style.height = `${Math.min(box.scrollHeight, MAX_HEIGHT_PX)}px`;
  }, [text]);

  useEffect(() => {
    textarea.current?.focus();
  }, []);

  function submit() {
    const question = text.trim();
    if (!question || busy || waitingFor) return;
    onSend(question);
    setText("");
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter sends, Shift+Enter is a new line. isComposing: don't send while an
    // input method (e.g. for Japanese or Hindi) is still building a character.
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  }

  return (
    <div className="composer-wrap">
      <form
        className="composer"
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        {(attachments.length > 0 || focus) && (
          <ul className="context-chips" aria-label="Attached to this chat">
            {focus && (
              <li className="context-chip focus">
                <TargetIcon size={14} />
                <span className="chip-name" title={focus.filename}>
                  Only: {displayName(focus.filename)}
                </span>
                <button
                  className="icon-button small"
                  type="button"
                  aria-label="Stop focusing on this document"
                  onClick={() => props.onFocus(null)}
                >
                  <CloseIcon size={12} />
                </button>
              </li>
            )}
            {attachments.map((a) => (
              <li key={a.key} className={`context-chip ${a.state}`}>
                <FileIcon size={14} />
                <span className="chip-name" title={a.name}>
                  {displayName(a.name)}
                </span>
                {a.state === "uploading" && (
                  <span
                    className="progress mini"
                    role="progressbar"
                    aria-label={`Uploading ${a.name}`}
                    aria-valuenow={Math.round(a.progress * 100)}
                    aria-valuemin={0}
                    aria-valuemax={100}
                  >
                    <span style={{ width: `${a.progress * 100}%` }} />
                  </span>
                )}
                {a.state === "processing" && <span className="spinner" aria-label="Reading the file" />}
                {a.state === "failed" && <span className="chip-error">{a.error ?? "Failed"}</span>}
                <button
                  className="icon-button small"
                  type="button"
                  aria-label={`Remove ${a.name}`}
                  onClick={() => props.onRemoveAttachment(a.key)}
                >
                  <CloseIcon size={12} />
                </button>
              </li>
            ))}
          </ul>
        )}

        <textarea
          ref={textarea}
          rows={1}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={onKeyDown}
          placeholder={
            attachments.length ? "Ask about your attached files…" : focus ? `Ask about ${displayName(focus.filename)}…` : "Ask anything about your company's documents…"
          }
          aria-label="Your question"
          maxLength={4000}
        />

        <div className="composer-bar">
          <div className="add-wrap">
            <button
              className="icon-button"
              type="button"
              aria-label="Add files or focus"
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              onClick={() => setMenuOpen((open) => !open)}
            >
              <PlusIcon />
            </button>
            {menuOpen && (
              <AddMenu
                {...props}
                onClose={() => setMenuOpen(false)}
                onUpload={() => {
                  setMenuOpen(false);
                  fileInput.current?.click();
                }}
              />
            )}
          </div>
          <input
            ref={fileInput}
            type="file"
            accept=".pdf,application/pdf"
            multiple
            hidden
            onChange={(event) => {
              props.onUploadFiles(Array.from(event.target.files ?? []));
              event.target.value = ""; // so choosing the same file again still fires
            }}
          />

          <span className="composer-hint">
            {waitingFor ? `Reading ${displayName(waitingFor.name)}…` : "Enter to send · Shift+Enter for a new line"}
          </span>

          {busy ? (
            <button className="send-button" type="button" aria-label="Stop" title="Stop" onClick={props.onStop}>
              <StopIcon />
            </button>
          ) : (
            <button
              className="send-button"
              type="submit"
              aria-label="Send"
              title={waitingFor ? "Waiting for the file to be read" : "Send"}
              disabled={!text.trim() || Boolean(waitingFor)}
            >
              <ArrowUpIcon />
            </button>
          )}
        </div>
      </form>
      <p className="composer-footnote">
        Answers come only from your documents and can still be wrong. Check the sources.
      </p>
    </div>
  );
}
