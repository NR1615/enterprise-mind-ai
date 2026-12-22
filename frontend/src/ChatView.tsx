import { useCallback, useEffect, useLayoutEffect, useRef, useState, type DragEvent } from "react";
import {
  checkUpload,
  getConversation,
  streamChat,
  uploadDocument,
  type LibraryDocument,
  type Scope,
} from "./api";
import Composer, { type Upload } from "./Composer";
import { ArrowDownIcon, FileIcon, SparkIcon } from "./icons";
import Message, { type ChatMessage } from "./Message";
import { useToast } from "./toasts";

type Props = {
  // The saved conversation to open, or null for a new chat. Fixed for the
  // life of this component: the parent remounts it to switch chats.
  initialId: string | null;
  tenantId: string;
  isAdmin: boolean;
  documents: LibraryDocument[] | null;
  onConversationStarted: (id: string, title: string) => void;
  onTitle: (id: string, title: string) => void;
  onActivity: (id: string) => void;
  onUploaded: () => void;
};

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

/** "attention-is-all-you-need.pdf" → "attention is all you need"; random IDs give null. */
function readableName(filename: string): string | null {
  const name = filename.replace(/\.pdf$/i, "");
  if (/^[0-9a-f-]{32,36}$/i.test(name)) return null;
  return name.replace(/[-_]+/g, " ").trim() || null;
}

function suggestions(documents: LibraryDocument[] | null): string[] {
  const names = (documents ?? [])
    .filter((doc) => doc.status === "ready")
    .map((doc) => readableName(doc.filename))
    .filter((name): name is string => name !== null)
    .slice(0, 3);
  const prompts = names.map((name) => `Summarize the key ideas in "${name}"`);
  if (names.length >= 2) prompts.push(`How do "${names[0]}" and "${names[1]}" differ?`);
  prompts.push("What topics do my documents cover?");
  return prompts.slice(0, 4);
}

export default function ChatView({
  initialId,
  tenantId,
  isAdmin,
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
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [dragging, setDragging] = useState(false);
  const [atBottom, setAtBottom] = useState(true);

  const conversationId = useRef<string | null>(initialId);
  const abort = useRef<AbortController | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const dragDepth = useRef(0);

  // Open a saved conversation.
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
    async (text: string) => {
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
        await streamChat(text, conversationId.current, controller.signal, (event) => {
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
        });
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

  // --- uploads ---------------------------------------------------------------------

  const changeUpload = (id: string, change: Partial<Upload>) =>
    setUploads((all) => all.map((u) => (u.id === id ? { ...u, ...change } : u)));

  async function startUpload(upload: Upload, scope: Scope) {
    changeUpload(upload.id, { state: "uploading", progress: 0 });
    try {
      await uploadDocument(upload.file, scope, (progress) => changeUpload(upload.id, { progress }));
      changeUpload(upload.id, { state: "done", progress: 1 });
      onUploaded();
      notify(`${upload.file.name} uploaded. It's searchable once processing finishes.`, "success");
      window.setTimeout(() => setUploads((all) => all.filter((u) => u.id !== upload.id)), 6000);
    } catch (err) {
      changeUpload(upload.id, {
        state: "error",
        error: err instanceof Error ? err.message : "Upload failed.",
      });
    }
  }

  function addFiles(files: File[]) {
    for (const file of files) {
      const problem = checkUpload(file);
      const upload: Upload = {
        id: localId(),
        file,
        progress: 0,
        state: problem ? "error" : isAdmin ? "choosing" : "uploading",
        error: problem ?? undefined,
      };
      setUploads((all) => [...all, upload]);
      // Everyone can keep a private file; only admins are asked whether to share it.
      if (!problem && !isAdmin) void startUpload(upload, "private");
    }
  }

  function chooseScope(id: string, scope: Scope) {
    const upload = uploads.find((u) => u.id === id);
    if (upload) void startUpload(upload, scope);
  }

  // --- drag and drop ---------------------------------------------------------------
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
      addFiles(Array.from(event.dataTransfer.files));
    },
  };

  // --- render ----------------------------------------------------------------------

  const empty = !loading && !loadError && messages.length === 0;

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
                <SparkIcon size={26} />
              </div>
              <h1>{greeting()}</h1>
              <p>Ask anything about the documents in your {tenantId} workspace. Every answer cites its sources.</p>
              <div className="suggestions">
                {suggestions(documents).map((prompt) => (
                  <button key={prompt} type="button" className="suggestion" onClick={() => void send(prompt)}>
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
          uploads={uploads}
          isAdmin={isAdmin}
          tenantId={tenantId}
          onSend={(text) => void send(text)}
          onStop={() => abort.current?.abort()}
          onFiles={addFiles}
          onChooseScope={chooseScope}
          onDismissUpload={(id) => setUploads((all) => all.filter((u) => u.id !== id))}
        />
      </div>

      {dragging && (
        <div className="drop-overlay" aria-hidden="true">
          <div className="drop-card">
            <FileIcon size={28} />
            <strong>Drop PDFs to upload</strong>
            <span>{isAdmin ? "You'll choose who can see each one." : "They'll be private to you."}</span>
          </div>
        </div>
      )}
    </div>
  );
}
