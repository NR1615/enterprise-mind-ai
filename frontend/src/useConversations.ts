import { useCallback, useEffect, useState } from "react";
import {
  deleteConversation,
  listConversations,
  renameConversation,
  type ConversationSummary,
} from "./api";

/**
 * The chat history in the sidebar.
 *
 * Changes show at once (optimistic updates) and are rolled back if the
 * server refuses, which is what makes renaming and deleting feel instant.
 */
export function useConversations() {
  const [conversations, setConversations] = useState<ConversationSummary[] | null>(null);
  const [error, setError] = useState("");

  const reload = useCallback(async () => {
    try {
      setConversations(await listConversations());
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load your chats.");
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  /** Add a new chat, or move an existing one to the top with fresh details. */
  const upsert = useCallback((id: string, changes: Partial<ConversationSummary>) => {
    setConversations((all) => {
      const list = all ?? [];
      const now = new Date().toISOString();
      const existing = list.find((c) => c.id === id);
      const updated: ConversationSummary = {
        id,
        title: existing?.title ?? "New chat",
        created_at: existing?.created_at ?? now,
        ...changes,
        updated_at: changes.updated_at ?? now,
      };
      return [updated, ...list.filter((c) => c.id !== id)];
    });
  }, []);

  const rename = useCallback(
    async (id: string, title: string) => {
      const before = conversations;
      setConversations((all) => all?.map((c) => (c.id === id ? { ...c, title } : c)) ?? all);
      try {
        await renameConversation(id, title);
      } catch (err) {
        setConversations(before);
        throw err;
      }
    },
    [conversations]
  );

  const remove = useCallback(
    async (id: string) => {
      const before = conversations;
      setConversations((all) => all?.filter((c) => c.id !== id) ?? all);
      try {
        await deleteConversation(id);
      } catch (err) {
        setConversations(before);
        throw err;
      }
    },
    [conversations]
  );

  return { conversations, error, reload, upsert, rename, remove };
}
