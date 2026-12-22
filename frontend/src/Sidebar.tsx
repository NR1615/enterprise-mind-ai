import { useState } from "react";
import type { ConversationSummary, LibraryDocument } from "./api";
import DocumentLibrary from "./DocumentLibrary";
import { ChevronIcon, CloseIcon, LogoutIcon, PencilIcon, PlusIcon, TrashIcon } from "./icons";

type Props = {
  open: boolean; // the drawer, on small screens
  onClose: () => void;
  conversations: ConversationSummary[] | null;
  conversationsError: string;
  activeId: string | null;
  onSelect: (id: string) => void;
  onNewChat: () => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
  documents: LibraryDocument[] | null;
  documentsError: string;
  documentsCheckedAt: number;
  onRetryDocuments: () => void;
  email: string | null;
  tenantId: string;
  isAdmin: boolean;
  onSignOut: () => void;
};

const DAY_MS = 24 * 60 * 60 * 1000;

/** Today, Yesterday, Previous 7 days, Previous 30 days, then by month, as in Claude and ChatGPT. */
function groupByDate(conversations: ConversationSummary[]) {
  const startOfToday = new Date();
  startOfToday.setHours(0, 0, 0, 0);
  const today = startOfToday.getTime();

  const groups = new Map<string, ConversationSummary[]>();
  for (const conversation of conversations) {
    const time = new Date(conversation.updated_at).getTime();
    const label =
      time >= today
        ? "Today"
        : time >= today - DAY_MS
          ? "Yesterday"
          : time >= today - 7 * DAY_MS
            ? "Previous 7 days"
            : time >= today - 30 * DAY_MS
              ? "Previous 30 days"
              : new Date(time).toLocaleDateString(undefined, { month: "long", year: "numeric" });
    groups.set(label, [...(groups.get(label) ?? []), conversation]);
  }
  return [...groups.entries()];
}

function ConversationRow({
  conversation,
  active,
  onSelect,
  onRename,
  onDelete,
}: {
  conversation: ConversationSummary;
  active: boolean;
  onSelect: () => void;
  onRename: (title: string) => void;
  onDelete: () => void;
}) {
  const [mode, setMode] = useState<"view" | "rename" | "confirm">("view");
  const [draft, setDraft] = useState(conversation.title);

  if (mode === "rename") {
    const save = () => {
      const title = draft.trim();
      if (title && title !== conversation.title) onRename(title);
      setMode("view");
    };
    return (
      <li className="chat-row editing">
        <input
          autoFocus
          value={draft}
          maxLength={80}
          aria-label="Chat title"
          onChange={(event) => setDraft(event.target.value)}
          onBlur={save}
          onKeyDown={(event) => {
            if (event.key === "Enter") save();
            if (event.key === "Escape") {
              setDraft(conversation.title);
              setMode("view");
            }
          }}
        />
      </li>
    );
  }

  if (mode === "confirm") {
    return (
      <li className="chat-row confirming">
        <span>Delete this chat?</span>
        <button type="button" className="danger-link" onClick={onDelete}>
          Delete
        </button>
        <button type="button" className="plain-link" onClick={() => setMode("view")}>
          Cancel
        </button>
      </li>
    );
  }

  return (
    <li className={`chat-row ${active ? "active" : ""}`}>
      <button
        type="button"
        className="chat-link"
        aria-current={active ? "page" : undefined}
        title={conversation.title}
        onClick={onSelect}
      >
        {conversation.title}
      </button>
      <span className="row-actions">
        <button
          type="button"
          className="icon-button small"
          aria-label={`Rename "${conversation.title}"`}
          onClick={() => {
            setDraft(conversation.title);
            setMode("rename");
          }}
        >
          <PencilIcon size={14} />
        </button>
        <button
          type="button"
          className="icon-button small"
          aria-label={`Delete "${conversation.title}"`}
          onClick={() => setMode("confirm")}
        >
          <TrashIcon size={14} />
        </button>
      </span>
    </li>
  );
}

export default function Sidebar(props: Props) {
  const [documentsOpen, setDocumentsOpen] = useState(true);
  const { conversations } = props;

  return (
    <>
      {props.open && <div className="drawer-backdrop" onClick={props.onClose} aria-hidden="true" />}
      <aside className={`sidebar ${props.open ? "open" : ""}`} aria-label="Chats and documents">
        <div className="sidebar-top">
          <div className="brand">
            <span className="brand-mark" aria-hidden="true">
              E
            </span>
            <span className="brand-name">EnterpriseMind</span>
          </div>
          <button className="icon-button drawer-close" type="button" aria-label="Close menu" onClick={props.onClose}>
            <CloseIcon />
          </button>
        </div>

        <button className="new-chat" type="button" onClick={props.onNewChat}>
          <PlusIcon size={16} />
          New chat
          <kbd>⇧⌘O</kbd>
        </button>

        <nav className="chat-history" aria-label="Chat history">
          {props.conversationsError && (
            <p className="sidebar-note error" role="alert">
              {props.conversationsError}
            </p>
          )}
          {conversations === null && !props.conversationsError && (
            <ul className="chat-list" aria-busy="true">
              {[0, 1, 2, 3].map((i) => (
                <li key={i} className="chat-row skeleton" />
              ))}
            </ul>
          )}
          {conversations?.length === 0 && (
            <p className="sidebar-note">Your chats will appear here.</p>
          )}
          {conversations &&
            groupByDate(conversations).map(([label, items]) => (
              <section key={label} className="chat-group">
                <h2 className="section-label">{label}</h2>
                <ul className="chat-list">
                  {items.map((conversation) => (
                    <ConversationRow
                      key={conversation.id}
                      conversation={conversation}
                      active={conversation.id === props.activeId}
                      onSelect={() => props.onSelect(conversation.id)}
                      onRename={(title) => props.onRename(conversation.id, title)}
                      onDelete={() => props.onDelete(conversation.id)}
                    />
                  ))}
                </ul>
              </section>
            ))}
        </nav>

        <div className={`documents-panel ${documentsOpen ? "open" : ""}`}>
          <button
            type="button"
            className="panel-toggle"
            aria-expanded={documentsOpen}
            onClick={() => setDocumentsOpen((open) => !open)}
          >
            <ChevronIcon size={14} className="chevron" />
            Documents
            {props.documents && <span className="count">{props.documents.length}</span>}
          </button>
          {documentsOpen && (
            <DocumentLibrary
              documents={props.documents}
              error={props.documentsError}
              checkedAt={props.documentsCheckedAt}
              onRetry={props.onRetryDocuments}
            />
          )}
        </div>

        <div className="account">
          <span className="account-avatar" aria-hidden="true">
            {(props.email ?? "?").charAt(0).toUpperCase()}
          </span>
          <span className="account-text">
            <span className="account-email" title={props.email ?? undefined}>
              {props.email ?? "Signed in"}
            </span>
            <span className="account-meta">
              {props.tenantId}
              {props.isAdmin && <span className="role-badge">Admin</span>}
            </span>
          </span>
          <button className="icon-button" type="button" aria-label="Sign out" title="Sign out" onClick={props.onSignOut}>
            <LogoutIcon />
          </button>
        </div>
      </aside>
    </>
  );
}
