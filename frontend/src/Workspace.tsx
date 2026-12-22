import { useCallback, useEffect, useState } from "react";
import ChatView from "./ChatView";
import { MenuIcon, PlusIcon } from "./icons";
import Sidebar from "./Sidebar";
import { useToast } from "./toasts";
import { useConversations } from "./useConversations";
import { useDocuments } from "./useDocuments";

type Props = {
  tenantId: string;
  isAdmin: boolean;
  email: string | null;
  onSignOut: () => void;
};

/**
 * The signed-in app: sidebar + one chat.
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

  const newChat = useCallback(() => {
    setActiveId(null);
    setChatKey(`new-${Date.now()}`);
    setDrawerOpen(false);
  }, []);

  function openChat(id: string) {
    if (id !== activeId) {
      setActiveId(id);
      setChatKey(id);
    }
    setDrawerOpen(false);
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
  const title = active?.title ?? "New chat";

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
        onNewChat={newChat}
        onRename={(id, t) => void rename(id, t)}
        onDelete={(id) => void remove(id)}
        documents={library.documents}
        documentsError={library.error}
        documentsCheckedAt={library.checkedAt}
        onRetryDocuments={() => void library.reload()}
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
          <button className="icon-button menu-button" type="button" aria-label="New chat" onClick={newChat}>
            <PlusIcon />
          </button>
        </header>

        <ChatView
          key={chatKey}
          initialId={chatKey.startsWith("new-") ? null : chatKey}
          tenantId={tenantId}
          isAdmin={isAdmin}
          documents={library.documents}
          onConversationStarted={onConversationStarted}
          onTitle={onTitle}
          onActivity={onActivity}
          onUploaded={() => void library.reload()}
        />
      </main>
    </div>
  );
}
