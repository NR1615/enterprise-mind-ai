import type { LibraryDocument } from "./api";

export function StatusPill({ status }: { status: LibraryDocument["status"] }) {
  if (status === "ready") return <span className="pill ready">Ready</span>;
  if (status === "failed") return <span className="pill failed">Failed</span>;
  return (
    <span className="pill processing">
      <span className="spinner" aria-hidden="true" />
      Processing
    </span>
  );
}
