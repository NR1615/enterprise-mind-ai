import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type DragEvent } from "react";
import { checkUpload, getConversation, streamChat, uploadDocument, type LibraryDocument } from "./api";
import Composer, { type AttachmentChip } from "./Composer";
import { displayName } from "./documentFormat";
import { ArrowDownIcon, FileIcon, SparkIcon } from "./icons";
import Message, { type ChatMessage } from "./Message";
import { useToast } from "./toasts";

type Props = {
  // The saved conversation to open, or null for a new chat. Fixed for the
  // life of this component: the parent remounts it to switch chats.
  initialId: string | null;
  // For a new chat started from the Vaults page.
  initialAttachments?: string[];
  initialFocus?: string | null;
  tenantId: string;
  documents: LibraryDocument[] | null;
  onConversationStarted: (id: string, title: string) => void;
  onTitle: (id: string, title: string) => void;
  onActivity: (id: string) => void;
  onUploaded: () => void;
};

// What this chat knows about an attached file. Whether it's still being
// processed is read from the shared document list (which polls), not stored here.
type Attachment = {
  key: string;
  documentId: string | null; // known once the upload has been authorized
  name: string;
  local: "uploading" | "uploaded" | "failed";
  progress: number;
  error?: string;
};

const MAX_ATTACHMENTS = 5;
let nextId = 0;
const localId = () => `local-${Date.now()}-${nextId++}`;

// Within this many pixels of the bottom, new text keeps the view scrolled down.
const STICK_PX = 80;

function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 5) return "Working late";
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

function readable(filename: string): string | null {
  const name = filename.replace(/\.pdf$/i, "");
  return /^[0-9a-f-]{32,36}$/i.test(name) ? null : displayName(filename);
}

function companySuggestions(documents: LibraryDocument[] | null): string[] {
  const names = (documents ?? [])
    .filter((doc) => doc.scope === "company" && doc.status === "ready")
    .map((doc) => readable(doc.filename))
    .filter((name): name is string => name !== null)
    .slice(0, 3);
  const prompts = names.map((name) => `Summarize the key ideas in "${name}"`);
  if (names.length >= 2) prompts.push(`How do "${names[0]}" and "${names[1]}" differ?`);
  prompts.push("What topics do our company documents cover?");
  return prompts.slice(0, 4);
}

const FILE_SUGGESTIONS = [
  "Summarize this in five bullet points",
  "What are the most important details?",
  "Are there any dates or deadlines I should know about?",
  "What should I double-check or ask about?",
];

export default function ChatView({
  initialId,
  initialAttachments = [],
  initialFocus = null,
  tenantId,
  documents,
  onConversationStarted,
  onTitle,
  onActivity,
  onUploaded,
}: Props) {
  const notify = useToast();
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loading, setLoading] = useState(initialId !== null);
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);
  const [attachments, setAttachments] = useState<Attachment[]>(() =>
    initialAttachments.map((id) => ({ key: localId(), documentId: id, name: "", local: "uploaded", progress: 1 }))
  );
  const [focusId, setFocusId] = useState<string | null>(initialFocus);
  const [dragging, setDragging] = useState(false);
  const [atBottom, setAtBottom] = useState(true);

  const conversationId = useRef<string | null>(initialId);
  const abort = useRef<AbortController | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const dragDepth = useRef(0);

  const byId = useMemo(() => new Map((documents ?? []).map((d) => [d.document_id, d])), [documents]);

  // The chips: local upload state, then the worker's status from the shared list.
  const chips: AttachmentChip[] = attachments.map((a) => {
    const doc = a.documentId ? byId.get(a.documentId) : undefined;
    const name = doc?.filename ?? (a.name || "Attached file");
    if (a.local === "uploading") return { key: a.key, name, state: "uploading", progress: a.progress };
    if (a.local === "failed") return { key: a.key, name, state: "failed", progress: 0, error: a.error };
    if (documents !== null && !doc) return { key: a.key, name, state: "failed", progress: 0, error: "Deleted" };
    if (doc?.status === "ready") return { key: a.key, name, state: "ready", progress: 1 };
    if (doc?.status === "failed") return { key: a.key, name, state: "failed", progress: 0, error: doc.detail ?? "Failed" };
    return { key: a.key, name, state: "processing", progress: 1 };
  });
  const readyIds = attachments
    .filter((a, i) => chips[i].state === "ready" && a.documentId)
    .map((a) => a.documentId as string);
  const focus = focusId ? byId.get(focusId) ?? null : null;

  // Open a saved conversation, with the files that were attached to it.
  useEffect(() => {
    if (initialId === null) return;
    let cancelled = false;
    getConversation(initialId)
      .then((conversation) => {
        if (cancelled) return;
        setMessages(
          conversation.messages.map((m) => ({
            id: localId(),
            role: m.role,
            content: m.content,
            sources: m.sources,
            status: "done",
          }))
        );
        setAttachments(
          (conversation.attachments ?? []).map((id) => ({
            key: localId(),
            documentId: id,
            name: "",
            local: "uploaded",
            progress: 1,
          }))
        );
      })
      .catch((err) => !cancelled && setLoadError(err instanceof Error ? err.message : String(err)))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [initialId]);

  // Switching chats mid-answer stops the answer. The server keeps what was sent.
  useEffect(() => () => abort.current?.abort(), []);

  // Follow new text down, unless the reader scrolled up to look at something.
  useLayoutEffect(() => {
    const box = scroller.current;
    if (box && stick.current) box.scrollTop = box.scrollHeight;
  }, [messages, loading]);

  function onScroll() {
    const box = scroller.current;
    if (!box) return;
    const near = box.scrollHeight - box.scrollTop - box.clientHeight < STICK_PX;
    stick.current = near;
    setAtBottom(near);
  }

  function scrollToBottom() {
    stick.current = true;
    setAtBottom(true);
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }

  const send = useCallback(
    async (text: string, attached: string[], focusOn: string | null) => {
      const answerId = localId();
      setMessages((all) => [
        ...all,
        { id: localId(), role: "user", content: text, sources: [], status: "done" },
        { id: answerId, role: "assistant", content: "", sources: [], status: "streaming" },
      ]);
      setBusy(true);
      stick.current = true;
      setAtBottom(true);

      const update = (change: (m: ChatMessage) => ChatMessage) =>
        setMessages((all) => all.map((m) => (m.id === answerId ? change(m) : m)));

      const controller = new AbortController();
      abort.current = controller;
      try {
        await streamChat(
          text,
          { conversationId: conversationId.current, attachments: attached, documentIds: focusOn ? [focusOn] : [] },
          controller.signal,
          (event) => {
            switch (event.type) {
              case "conversation":
                if (conversationId.current === null) {
                  conversationId.current = event.conversation_id;
                  onConversationStarted(event.conversation_id, event.title);
                } else {
                  onActivity(event.conversation_id);
                }
                break;
              case "sources":
                update((m) => ({ ...m, sources: event.sources }));
                break;
              case "delta":
                update((m) => ({ ...m, content: m.content + event.text }));
                break;
              case "title":
                if (conversationId.current) onTitle(conversationId.current, event.title);
                break;
              case "error":
                update((m) => ({ ...m, status: "error", error: event.message }));
                break;
              case "done":
                update((m) => ({ ...m, status: "done" }));
                break;
            }
          }
        );
        update((m) => (m.status === "streaming" ? { ...m, status: "done" } : m));
      } catch (err) {
        if (controller.signal.aborted) {
          update((m) => ({ ...m, status: "stopped" }));
        } else {
          const message = err instanceof Error ? err.message : "The question could not be answered.";
          update((m) => ({ ...m, status: "error", error: message }));
        }
      } finally {
        setBusy(false);
        abort.current = null;
      }
    },
    [onActivity, onConversationStarted, onTitle]
  );

  // --- attachments -------------------------------------------------------------------

  const change = (key: string, update: Partial<Attachment>) =>
    setAttachments((all) => all.map((a) => (a.key === key ? { ...a, ...update } : a)));

  /** Upload to My vault and attach. Personal files are never added to the shared index. */
  function uploadAndAttach(files: File[]) {
    const room = MAX_ATTACHMENTS - attachments.length;
    if (files.length > room) notify(`Up to ${MAX_ATTACHMENTS} files per chat.`, "error");
    for (const file of files.slice(0, Math.max(0, room))) {
      const problem = checkUpload(file);
      if (problem) {
        notify(`${file.name}: ${problem}`, "error");
        continue;
      }
      const key = localId();
      setAttachments((all) => [...all, { key, documentId: null, name: file.name, local: "uploading", progress: 0 }]);
      uploadDocument(file, "private", (progress) => change(key, { progress }))
        .then((documentId) => {
          change(key, { documentId, local: "uploaded", progress: 1 });
          onUploaded(); // the list now shows it as processing, then ready
        })
        .catch((err) => change(key, { local: "failed", error: err instanceof Error ? err.message : "Upload failed" }));
    }
  }

  function toggleAttach(doc: LibraryDocument) {
    setAttachments((all) =>
      all.some((a) => a.documentId === doc.document_id)
        ? all.filter((a) => a.documentId !== doc.document_id)
        : all.length >= MAX_ATTACHMENTS
          ? all
          : [...all, { key: localId(), documentId: doc.document_id, name: doc.filename, local: "uploaded", progress: 1 }]
    );
  }

  // --- drag and drop: a dropped file is attached, like in Claude ----------------------
  // dragenter/dragleave fire for every child element, so count them: the
  // overlay hides only when the pointer has left the whole chat area.

  const hasFiles = (event: DragEvent) => event.dataTransfer.types.includes("Files");
  const dropHandlers = {
    onDragEnter(event: DragEvent) {
      if (!hasFiles(event)) return;
      event.preventDefault();
      dragDepth.current += 1;
      setDragging(true);
    },
    onDragOver(event: DragEvent) {
      if (hasFiles(event)) event.preventDefault(); // allows the drop
    },
    onDragLeave(event: DragEvent) {
      if (!hasFiles(event)) return;
      dragDepth.current -= 1;
      if (dragDepth.current <= 0) setDragging(false);
    },
    onDrop(event: DragEvent) {
      if (!hasFiles(event)) return;
      event.preventDefault();
      dragDepth.current = 0;
      setDragging(false);
      uploadAndAttach(Array.from(event.dataTransfer.files));
    },
  };

  // --- render --------------------------------------------------------------------------

  const empty = !loading && !loadError && messages.length === 0;
  const aboutFiles = attachments.length > 0 || focus !== null;
  const subject = focus ? displayName(focus.filename) : chips[0] ? displayName(chips[0].name) : "";

  const myFiles = (documents ?? []).filter((d) => d.scope === "private" && d.status === "ready");
  const companyFiles = (documents ?? []).filter((d) => d.scope === "company" && d.status === "ready");

  return (
    <div className="chat-view" {...dropHandlers}>
      <div className="chat-scroll" ref={scroller} onScroll={onScroll}>
        <div className="chat-column">
          {loading && (
            <div className="chat-loading" aria-busy="true">
              <div className="skeleton-line short" />
              <div className="skeleton-line" />
              <div className="skeleton-line" />
            </div>
          )}
          {loadError && (
            <p className="chat-load-error" role="alert">
              {loadError}
            </p>
          )}

          {empty && (
            <div className="welcome">
              <div className="welcome-mark" aria-hidden="true">
                {aboutFiles ? <FileIcon size={24} /> : <SparkIcon size={26} />}
              </div>
              <h1>{aboutFiles ? `Ask about ${subject}` : greeting()}</h1>
              <p>
                {aboutFiles
                  ? "Answers quote the exact passages they come from."
                  : `Ask anything about the documents in your ${tenantId} workspace. Use + to attach your own files.`}
              </p>
              <div className="suggestions">
                {(aboutFiles ? FILE_SUGGESTIONS : companySuggestions(documents)).map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    className="suggestion"
                    disabled={chips.some((c) => c.state === "uploading" || c.state === "processing")}
                    onClick={() => void send(prompt, readyIds, focusId)}
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((message) => (
            <Message key={message.id} message={message} />
          ))}
        </div>
      </div>

      {!atBottom && (
        <button className="jump-button" type="button" aria-label="Scroll to the latest message" onClick={scrollToBottom}>
          <ArrowDownIcon size={16} />
        </button>
      )}

      <div className="chat-column composer-column">
        <Composer
          busy={busy}
          attachments={chips}
          focus={focus}
          myFiles={myFiles}
          companyFiles={companyFiles}
          attachedIds={new Set(attachments.map((a) => a.documentId).filter((id): id is string => id !== null))}
          maxAttachments={MAX_ATTACHMENTS}
          onSend={(text) => void send(text, readyIds, focusId)}
          onStop={() => abort.current?.abort()}
          onUploadFiles={uploadAndAttach}
          onToggleAttach={toggleAttach}
          onRemoveAttachment={(key) => setAttachments((all) => all.filter((a) => a.key !== key))}
          onFocus={(doc) => setFocusId(doc?.document_id ?? null)}
        />
      </div>

      {dragging && (
        <div className="drop-overlay" aria-hidden="true">
          <div className="drop-card">
            <FileIcon size={28} />
            <strong>Drop PDFs to attach</strong>
            <span>They're saved to My vault and only you can see them.</span>
          </div>
        </div>
      )}
    </div>
  );
}
