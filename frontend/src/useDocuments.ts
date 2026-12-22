import { useCallback, useEffect, useState } from "react";
import { fetchDocuments, type LibraryDocument } from "./api";

const POLL_MS = 3000;

/**
 * The user's documents, shared by the sidebar and the chat composer.
 * Polls only while something is still processing, then stops.
 */
export function useDocuments(enabled: boolean) {
  const [documents, setDocuments] = useState<LibraryDocument[] | null>(null);
  const [error, setError] = useState("");
  // When the list was last fetched; ages are measured from here so rendering stays pure.
  const [checkedAt, setCheckedAt] = useState(0);

  const reload = useCallback(async () => {
    try {
      setDocuments(await fetchDocuments());
      setCheckedAt(Date.now());
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load documents.");
    }
  }, []);

  useEffect(() => {
    if (enabled) void reload();
  }, [enabled, reload]);

  const processing = documents?.some((doc) => doc.status === "processing") ?? false;
  useEffect(() => {
    if (!enabled || !processing) return;
    const timer = window.setTimeout(() => void reload(), POLL_MS);
    return () => window.clearTimeout(timer);
  }, [enabled, documents, processing, reload]);

  return { documents, error, checkedAt, reload };
}
