import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import type { Scope } from "./api";
import { ArrowUpIcon, CloseIcon, FileIcon, PaperclipIcon, StopIcon } from "./icons";

export type Upload = {
  id: string;
  file: File;
  // choosing: an admin picks who can see it; uploading: progress 0–1; done; error
  state: "choosing" | "uploading" | "done" | "error";
  progress: number;
  error?: string;
};

type Props = {
  busy: boolean; // an answer is streaming
  uploads: Upload[];
  isAdmin: boolean;
  tenantId: string;
  onSend: (text: string) => void;
  onStop: () => void;
  onFiles: (files: File[]) => void;
  onChooseScope: (uploadId: string, scope: Scope) => void;
  onDismissUpload: (uploadId: string) => void;
};

const MAX_HEIGHT_PX = 220;

export default function Composer({
  busy,
  uploads,
  isAdmin,
  tenantId,
  onSend,
  onStop,
  onFiles,
  onChooseScope,
  onDismissUpload,
}: Props) {
  const [text, setText] = useState("");
  const textarea = useRef<HTMLTextAreaElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);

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
    if (!question || busy) return;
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
      {uploads.length > 0 && (
        <ul className="upload-chips" aria-label="Uploads">
          {uploads.map((upload) => (
            <li key={upload.id} className={`upload-chip ${upload.state}`}>
              <FileIcon size={15} />
              <span className="upload-name" title={upload.file.name}>
                {upload.file.name}
              </span>

              {upload.state === "choosing" && (
                <span className="scope-choice" role="group" aria-label="Who can see this file">
                  <button type="button" onClick={() => onChooseScope(upload.id, "private")}>
                    Only me
                  </button>
                  <button type="button" onClick={() => onChooseScope(upload.id, "company")}>
                    Everyone at {tenantId}
                  </button>
                </span>
              )}
              {upload.state === "uploading" && (
                <span
                  className="progress"
                  role="progressbar"
                  aria-label={`Uploading ${upload.file.name}`}
                  aria-valuenow={Math.round(upload.progress * 100)}
                  aria-valuemin={0}
                  aria-valuemax={100}
                >
                  <span style={{ width: `${upload.progress * 100}%` }} />
                </span>
              )}
              {upload.state === "done" && <span className="upload-status">Processing…</span>}
              {upload.state === "error" && (
                <span className="upload-status error">{upload.error}</span>
              )}

              {upload.state !== "uploading" && (
                <button
                  className="icon-button small"
                  type="button"
                  aria-label={`Dismiss ${upload.file.name}`}
                  onClick={() => onDismissUpload(upload.id)}
                >
                  <CloseIcon size={13} />
                </button>
              )}
            </li>
          ))}
        </ul>
      )}

      <form
        className="composer"
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <textarea
          ref={textarea}
          rows={1}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={onKeyDown}
          placeholder="Ask about your documents…"
          aria-label="Your question"
          maxLength={4000}
        />

        <div className="composer-bar">
          <button
            className="icon-button"
            type="button"
            aria-label="Attach a PDF"
            title={isAdmin ? "Attach a PDF (you can share it with your company)" : "Attach a PDF"}
            onClick={() => fileInput.current?.click()}
          >
            <PaperclipIcon />
          </button>
          <input
            ref={fileInput}
            type="file"
            accept=".pdf,application/pdf"
            multiple
            hidden
            onChange={(event) => {
              onFiles(Array.from(event.target.files ?? []));
              event.target.value = ""; // so choosing the same file again still fires
            }}
          />

          <span className="composer-hint">Enter to send · Shift+Enter for a new line</span>

          {busy ? (
            <button className="send-button" type="button" aria-label="Stop" title="Stop" onClick={onStop}>
              <StopIcon />
            </button>
          ) : (
            <button
              className="send-button"
              type="submit"
              aria-label="Send"
              title="Send"
              disabled={!text.trim()}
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
