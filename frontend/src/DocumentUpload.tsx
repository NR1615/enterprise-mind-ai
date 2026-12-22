import { useState } from "react";
import { API_URL, getAccessToken } from "./api";

type UploadScope = "private" | "company";

type UploadResponse = {
  document_id: string;
  object_key: string;
  upload_url: string;
  fields: Record<string, string>;
};

type Props = {
  isAdmin: boolean;
  // Called once the file is in S3; the library then shows it as Processing.
  onUploaded?: () => void;
};

export default function DocumentUpload({ isAdmin, onUploaded }: Props) {
  const [file, setFile] = useState<File | null>(null);
  const [scope, setScope] = useState<UploadScope>("private");
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState("");

  async function handleUpload() {
    if (!file) {
      setMessage("Please select a PDF file.");
      return;
    }

    if (
      file.type !== "application/pdf" ||
      !file.name.toLowerCase().endsWith(".pdf")
    ) {
      setMessage("Only PDF files are supported.");
      return;
    }

    if (file.size === 0 || file.size > 9 * 1024 * 1024) {
      setMessage("PDF must be between 1 byte and 9 MB.");
      return;
    }

    if (scope === "company" && !isAdmin) {
      setMessage("Only admins can upload company documents.");
      return;
    }

    setLoading(true);
    setMessage("");

    try {
      const token = await getAccessToken();

      // Ask FastAPI for a short-lived S3 upload authorization
      const response = await fetch(
        `${API_URL}/api/documents/upload-url`,
        {
          method: "POST",
          headers: {
            Authorization: `Bearer ${token}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            filename: file.name,
            content_type: "application/pdf",
            size_bytes: file.size,
            scope,
          }),
        }
      );

      if (!response.ok) {
        const error = await response.json().catch(() => null);
        throw new Error(
          error?.detail ?? `Upload authorization failed: ${response.status}`
        );
      }

      const upload: UploadResponse = await response.json();

      // Upload directly from the browser to S3
      const formData = new FormData();

      Object.entries(upload.fields).forEach(([key, value]) => {
        formData.append(key, value);
      });

      formData.append("file", file);

      const s3Response = await fetch(upload.upload_url, {
        method: "POST",
        body: formData,
      });

      if (!s3Response.ok) {
        throw new Error(`S3 upload failed: ${s3Response.status}`);
      }

      setMessage("Uploaded. It will be searchable once processing finishes.");
      setFile(null);
      onUploaded?.();
    } catch (error) {
      setMessage(
        error instanceof Error
          ? error.message
          : "Upload failed."
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="upload-card">
      <h2>Upload PDF</h2>

      <p>
        {scope === "company"
          ? "Upload a document to company knowledge."
          : "Upload a document to your private workspace. Only you can search it."}
      </p>

      {isAdmin && (
        <>
          <label htmlFor="document-scope">Document visibility</label>

          <select
            id="document-scope"
            value={scope}
            onChange={(event) => {
              setScope(event.target.value as UploadScope);
              setMessage("");
            }}
            disabled={loading}
          >
            <option value="private">My private documents</option>
            <option value="company">Company knowledge (everyone in your company)</option>
          </select>
        </>
      )}

      <input
        type="file"
        accept=".pdf,application/pdf"
        disabled={loading}
        onChange={(event) => {
          setFile(event.target.files?.[0] ?? null);
          setMessage("");
        }}
      />

      <button
        type="button"
        onClick={handleUpload}
        disabled={loading || !file}
      >
        {loading ? "Uploading..." : "Upload"}
      </button>

      {message && <p className="status" role="status">{message}</p>}
    </section>
  );
}
