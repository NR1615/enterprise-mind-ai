import { fetchAuthSession } from "aws-amplify/auth";

export const API_URL = import.meta.env.VITE_API_URL ?? "http://127.0.0.1:8000";

/** Return the current Cognito access token, or throw if the session has expired. */
export async function getAccessToken(): Promise<string> {
  const session = await fetchAuthSession();
  const token = session.tokens?.accessToken?.toString();

  if (!token) {
    throw new Error("Your session expired. Please sign in again.");
  }

  return token;
}

async function errorDetail(response: Response, fallback: string): Promise<string> {
  const body = await response.json().catch(() => null);
  return typeof body?.detail === "string" ? body.detail : `${fallback} (${response.status})`;
}

// --- documents ------------------------------------------------------------------

export type DocumentStatus = "processing" | "ready" | "failed";
export type Scope = "private" | "company";

export type LibraryDocument = {
  document_id: string;
  filename: string;
  scope: Scope;
  size_bytes: number;
  uploaded_at: string;
  status: DocumentStatus;
  detail: string | null;
};

export async function fetchDocuments(): Promise<LibraryDocument[]> {
  const token = await getAccessToken();
  const response = await fetch(`${API_URL}/api/documents`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!response.ok) throw new Error(await errorDetail(response, "Could not load documents"));

  const data: unknown = await response.json();
  const list = (data as { documents?: unknown })?.documents;
  if (!Array.isArray(list)) throw new Error("Unexpected response from the server.");
  return list as LibraryDocument[];
}

/** Delete a file from a vault: anyone from their own, admins from the company vault. */
export async function deleteDocument(vault: Scope, documentId: string): Promise<void> {
  const token = await getAccessToken();
  const response = await fetch(
    `${API_URL}/api/documents/${vault}/${encodeURIComponent(documentId)}`,
    { method: "DELETE", headers: { Authorization: `Bearer ${token}` } }
  );
  if (!response.ok) throw new Error(await errorDetail(response, "Could not delete the file"));
}

export const MAX_UPLOAD_BYTES = 9 * 1024 * 1024;

/** Check a file before asking the server for anything. Returns an error message, or null. */
export function checkUpload(file: File): string | null {
  if (file.type !== "application/pdf" || !file.name.toLowerCase().endsWith(".pdf")) {
    return "Only PDF files are supported.";
  }
  if (file.size === 0 || file.size > MAX_UPLOAD_BYTES) {
    return "PDFs must be under 9 MB.";
  }
  return null;
}

/**
 * Upload a PDF in two steps: the API signs an upload for one exact S3 key,
 * then the browser sends the file straight to S3 (it never passes through
 * the API). Uses XMLHttpRequest because fetch can't report upload progress.
 */
export async function uploadDocument(
  file: File,
  scope: Scope,
  onProgress: (fraction: number) => void
): Promise<string> {
  const token = await getAccessToken();
  const response = await fetch(`${API_URL}/api/documents/upload-url`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({
      filename: file.name,
      content_type: "application/pdf",
      size_bytes: file.size,
      scope,
    }),
  });
  if (!response.ok) throw new Error(await errorDetail(response, "Upload was not authorized"));

  const upload: { document_id: string; upload_url: string; fields: Record<string, string> } =
    await response.json();

  const form = new FormData();
  Object.entries(upload.fields).forEach(([key, value]) => form.append(key, value));
  form.append("file", file); // S3 requires the file to be the last field

  await new Promise<void>((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", upload.upload_url);
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total);
    };
    request.onload = () =>
      request.status >= 200 && request.status < 300
        ? resolve()
        : reject(new Error(`Upload to storage failed (${request.status})`));
    request.onerror = () => reject(new Error("Network error during upload."));
    request.send(form);
  });

  return upload.document_id;
}

// --- account ----------------------------------------------------------------------

/** The signed-in user's email, from the ID token (display only; the API trusts the access token). */
export async function getUserEmail(): Promise<string | null> {
  const session = await fetchAuthSession();
  const email = session.tokens?.idToken?.payload?.email;
  return typeof email === "string" ? email : null;
}

// --- conversations --------------------------------------------------------------

export type Source = {
  citation: string;
  document_id: string;
  source: string;
  page: number;
  excerpt: string;
};

export type ConversationSummary = {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  attachments?: string[]; // personal files attached to this chat
};

export type StoredMessage = {
  role: "user" | "assistant";
  content: string;
  sources: Source[];
  created_at: string;
};

async function authorized(path: string, init: RequestInit = {}): Promise<Response> {
  const token = await getAccessToken();
  return fetch(`${API_URL}${path}`, {
    ...init,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...init.headers,
    },
  });
}

export async function listConversations(): Promise<ConversationSummary[]> {
  const response = await authorized("/api/conversations");
  if (!response.ok) throw new Error(await errorDetail(response, "Could not load your chats"));
  const data = (await response.json()) as { conversations?: unknown };
  if (!Array.isArray(data.conversations)) throw new Error("Unexpected response from the server.");
  return data.conversations as ConversationSummary[];
}

export async function getConversation(
  id: string
): Promise<ConversationSummary & { messages: StoredMessage[] }> {
  const response = await authorized(`/api/conversations/${encodeURIComponent(id)}`);
  if (!response.ok) throw new Error(await errorDetail(response, "Could not open this chat"));
  return response.json();
}

export async function renameConversation(id: string, title: string): Promise<void> {
  const response = await authorized(`/api/conversations/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify({ title }),
  });
  if (!response.ok) throw new Error(await errorDetail(response, "Could not rename the chat"));
}

export async function deleteConversation(id: string): Promise<void> {
  const response = await authorized(`/api/conversations/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
  if (!response.ok) throw new Error(await errorDetail(response, "Could not delete the chat"));
}

// --- chat -----------------------------------------------------------------------

export type StreamEvent =
  | { type: "conversation"; conversation_id: string; title: string; attachments: string[] }
  | { type: "sources"; sources: Source[] }
  | { type: "delta"; text: string }
  | { type: "title"; title: string }
  | { type: "done" }
  | { type: "error"; message: string };

/**
 * POST a question and read the answer as Server-Sent Events.
 *
 * The browser's EventSource can't send a POST body or an Authorization
 * header, so this reads the response stream with fetch instead. Each event
 * is a `data: {json}` line followed by a blank line.
 *
 * Earlier turns are not sent: the server loads them from the saved
 * conversation. Aborting `signal` is the Stop button.
 */
export type AskOptions = {
  conversationId: string | null;
  // The chat's attached personal files: the full set, which replaces the saved one.
  attachments: string[];
  // Optionally, answer from these company documents only.
  documentIds: string[];
};

export async function streamChat(
  message: string,
  options: AskOptions,
  signal: AbortSignal,
  onEvent: (event: StreamEvent) => void
): Promise<void> {
  const response = await authorized("/rag/chat/stream", {
    method: "POST",
    body: JSON.stringify({
      message,
      conversation_id: options.conversationId,
      attachments: options.attachments,
      document_ids: options.documentIds,
    }),
    signal,
  });
  if (!response.ok || !response.body) {
    throw new Error(await errorDetail(response, "The question could not be answered"));
  }

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;

    // A network chunk can end in the middle of an event: keep the tail for later.
    const events = buffer.split("\n\n");
    buffer = events.pop() ?? "";
    for (const raw of events) {
      const line = raw.split("\n").find((l) => l.startsWith("data: "));
      if (line) onEvent(JSON.parse(line.slice(6)) as StreamEvent);
    }
  }
}
