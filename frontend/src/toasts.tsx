// Short pop-up notifications ("Chat deleted", "Upload failed") that disappear on their own.
import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import { CloseIcon } from "./icons";

type Tone = "info" | "success" | "error";
type Toast = { id: number; tone: Tone; text: string };
type Notify = (text: string, tone?: Tone) => void;

const ToastContext = createContext<Notify>(() => {});

const VISIBLE_MS = { info: 4000, success: 4000, error: 7000 };

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);

  const dismiss = useCallback((id: number) => {
    setToasts((all) => all.filter((t) => t.id !== id));
  }, []);

  const notify = useCallback<Notify>(
    (text, tone = "info") => {
      const id = Date.now() + Math.random();
      setToasts((all) => [...all.slice(-3), { id, tone, text }]); // at most 4 on screen
      window.setTimeout(() => dismiss(id), VISIBLE_MS[tone]);
    },
    [dismiss]
  );

  return (
    <ToastContext.Provider value={notify}>
      {children}
      {/* Errors interrupt screen readers; the rest wait their turn. */}
      <div className="toasts" aria-live="polite">
        {toasts.map((toast) => (
          <div
            key={toast.id}
            className={`toast ${toast.tone}`}
            role={toast.tone === "error" ? "alert" : "status"}
          >
            <span>{toast.text}</span>
            <button
              className="icon-button small"
              type="button"
              aria-label="Dismiss"
              onClick={() => dismiss(toast.id)}
            >
              <CloseIcon size={14} />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useToast(): Notify {
  return useContext(ToastContext);
}
