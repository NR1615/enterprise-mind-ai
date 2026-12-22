import { useCallback, useEffect, useState } from "react";
import type { LibraryDocument } from "./api";
import ChatView from "./ChatView";
import { MenuIcon, PlusIcon } from "./icons";
import Sidebar from "./Sidebar";
import { useToast } from "./toasts";
import { useConversations } from "./useConversations";
import { useDocuments } from "./useDocuments";
import VaultsPage from "./VaultsPage";

// What a new chat starts with, when it is opened from a vault.
type Seed = { attachments: string[]; focus: string | null };
const NO_SEED: Seed = { attachments: [], focus: null };

type Props = {
  tenantId: string;
  isAdmin: boolean;
  email: string | null;
  onSignOut: () => void;
};

/**
 * The signed-in app: sidebar + one chat, or the Vaults page.
 *
 * `activeId` is the open conversation. `chatKey` decides when ChatView is
 * remounted: picking a chat or pressing New chat changes it, but a new chat
 * that just got its ID from the server keeps it, so the answer being
 * streamed isn't thrown away.
 */
export default function Workspace({ tenantId, isAdmin, email, onSignOut }: Props) {
  const notify = useToast();
  const history = useConversations();
  const library = useDocuments(true);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [chatKey, setChatKey] = useState("new-0");
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [view, setView] = useState<"chat" | "vaults">("chat");
  const [seed, setSeed] = useState<Seed>(NO_SEED);

  const newChat = useCallback((start: Seed = NO_SEED) => {
    setActiveId(null);
    setSeed(start);
    setChatKey(`new-${Date.now()}`);
    setView("chat");
    setDrawerOpen(false);
  }, []);

  function openChat(id: string) {
    // Coming back from Vaults always remounts, so the chat reloads from the server.
    if (id !== activeId || view === "vaults") {
      setActiveId(id);
      setChatKey(id);
    }
    setView("chat");
    setDrawerOpen(false);
  }

  function openVaults() {
    setView("vaults");
    setDrawerOpen(false);
  }

  // "Ask" in a vault: a personal file is attached to a new chat, a company
  // file becomes its focus (the search is narrowed to that document).
  function askAbout(doc: LibraryDocument) {
    newChat(
      doc.scope === "private"
        ? { attachments: [doc.document_id], focus: null }
        : { attachments: [], focus: doc.document_id }
    );
  }

  // ⇧⌘O (Ctrl+Shift+O on Windows and Linux) starts a new chat, as in ChatGPT.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.shiftKey && event.key.toLowerCase() === "o") {
        event.preventDefault();
        newChat();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [newChat]);

  const active = history.conversations?.find((c) => c.id === activeId);
  const title = view === "vaults" ? "Vaults" : (active?.title ?? "New chat");

  useEffect(() => {
    document.title = `${title} · EnterpriseMind`;
  }, [title]);

  const { upsert } = history;
  const onConversationStarted = useCallback(
    (id: string, startTitle: string) => {
      setActiveId(id); // chatKey stays: keep streaming into the same view
      upsert(id, { title: startTitle });
    },
    [upsert]
  );
  const onTitle = useCallback((id: string, newTitle: string) => upsert(id, { title: newTitle }), [upsert]);
  const onActivity = useCallback((id: string) => upsert(id, {}), [upsert]);

  async function rename(id: string, newTitle: string) {
    try {
      await history.rename(id, newTitle);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Could not rename the chat.", "error");
    }
  }

  async function remove(id: string) {
    if (id === activeId) newChat();
    try {
      await history.remove(id);
      notify("Chat deleted.");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Could not delete the chat.", "error");
    }
  }

  return (
    <div className="workspace">
      <Sidebar
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        conversations={history.conversations}
        conversationsError={history.error}
        activeId={activeId}
        onSelect={openChat}
        onNewChat={() => newChat()}
        onOpenVaults={openVaults}
        vaultsActive={view === "vaults"}
        onRename={(id, t) => void rename(id, t)}
        onDelete={(id) => void remove(id)}
        vaultCounts={
          library.documents
            ? {
                private: library.documents.filter((d) => d.scope === "private").length,
                company: library.documents.filter((d) => d.scope === "company").length,
              }
            : null
        }
        email={email}
        tenantId={tenantId}
        isAdmin={isAdmin}
        onSignOut={onSignOut}
      />

      <main className="main">
        <header className="chat-header">
          <button className="icon-button menu-button" type="button" aria-label="Open menu" onClick={() => setDrawerOpen(true)}>
            <MenuIcon />
          </button>
          <h1 className="chat-title" title={title}>
            {title}
          </h1>
          <button className="icon-button menu-button" type="button" aria-label="New chat" onClick={() => newChat()}>
            <PlusIcon />
          </button>
        </header>

        {view === "vaults" ? (
          <VaultsPage
            documents={library.documents}
            error={library.error}
            checkedAt={library.checkedAt}
            tenantId={tenantId}
            isAdmin={isAdmin}
            onChanged={() => void library.reload()}
            onAsk={askAbout}
          />
        ) : (
          // Coming back from Vaults remounts the chat; it reloads from the server.
          <ChatView
            key={chatKey}
            initialId={chatKey.startsWith("new-") ? null : chatKey}
            initialAttachments={seed.attachments}
            initialFocus={seed.focus}
            tenantId={tenantId}
            documents={library.documents}
            onConversationStarted={onConversationStarted}
            onTitle={onTitle}
            onActivity={onActivity}
            onUploaded={() => void library.reload()}
          />
        )}
      </main>
    </div>
  );
}
