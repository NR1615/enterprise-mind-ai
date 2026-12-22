
import { useEffect, useState } from "react";
import "./App.css";
import Chatbot from "./Chatbot";
import DocumentLibrary from "./DocumentLibrary";
import DocumentUpload from "./DocumentUpload";
import { API_URL, getAccessToken } from "./api";
import { useDocuments } from "./useDocuments";
import {
  getCurrentUser,
  signInWithRedirect,
  signOut,
} from "aws-amplify/auth";
import { Hub } from "aws-amplify/utils";

type Profile = {
  user_id: string;
  username: string | null;
  groups: string[];
  tenant_id: string | null;
};

export default function App() {
  const [profile, setProfile] =
    useState<Profile | null>(null);

  const [authenticated, setAuthenticated] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [uploadOpen, setUploadOpen] = useState(false);
  // Changing the key makes React mount a fresh Chatbot, which clears the conversation.
  const [chatKey, setChatKey] = useState(0);
  // Bumped after an upload so the document library reloads straight away.

  async function loadProfile() {
    try {
      setLoading(true);
      setError("");

      await getCurrentUser();
      setAuthenticated(true);

      const token = await getAccessToken();

      const response = await fetch(
        `${API_URL}/auth/me`,
        {
          headers: {
            Authorization: `Bearer ${token}`,
          },
        }
      );

      if (!response.ok) {
        throw new Error(
          `API authentication failed: ${response.status}`
        );
      }

      const data: Profile = await response.json();
      setProfile(data);
    } catch (err) {
      setProfile(null);

      if (err instanceof Error && err.name === "UserUnAuthenticatedException") {
        setAuthenticated(false);
      } else if (err instanceof Error) {
        setError(err.message);
      }
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    const unsubscribe = Hub.listen(
      "auth",
      ({ payload }) => {
        if (payload.event === "signInWithRedirect") {
          void loadProfile();
        }

        if (
          payload.event ===
          "signInWithRedirect_failure"
        ) {
          setLoading(false);
          setError("Cognito sign-in failed.");
        }

        if (payload.event === "signedOut") {
          setProfile(null);
          setAuthenticated(false);
        }
      }
    );

    void loadProfile();

    return unsubscribe;
  }, []);

  async function handleLogin() {
    try {
      setError("");
      await signInWithRedirect();
    } catch (err) {
      if (
        err instanceof Error &&
        err.name === "UserAlreadyAuthenticatedException"
      ) {
        await loadProfile();
        return;
      }

      const detail =
        err instanceof Error ? `${err.name}: ${err.message}` : String(err);
      setError(`Unable to start Cognito login. ${detail}`);
    }
  }

  async function handleLogout() {
    try {
      await signOut();
      setProfile(null);
      setAuthenticated(false);
    } catch {
      setError("Sign out failed.");
    }
  }

  const library = useDocuments(Boolean(profile?.tenant_id));

  const isAdmin =
    profile?.groups.some(
      (group) => group.toLowerCase() === "admins"
    ) ?? false;

  return (
    <main className="app-shell">
      <div className="workspace-shell">
        <aside className="sidebar" aria-label="Application sidebar">
          <div className="brand-row">
            <div className="brand-mark">E</div>
            <div className="brand-text">
              <span className="brand-name">EnterpriseMind</span>
              {profile?.tenant_id && (
                <span className="brand-workspace">Workspace: {profile.tenant_id}</span>
              )}
            </div>
          </div>

          {profile?.tenant_id && (
            <DocumentLibrary
              documents={library.documents}
              error={library.error}
              checkedAt={library.checkedAt}
              onRetry={() => void library.reload()}
            />
          )}
        </aside>

        <section className="chat-panel">
          <header className="topbar">
            <div className="topbar-left">
              <h1>Chat</h1>
            </div>

            {profile && (
              <div className="topbar-actions">
                {profile.tenant_id && (
                  <button
                    className="secondary"
                    type="button"
                    onClick={() => setUploadOpen(true)}
                  >
                    Upload
                  </button>
                )}
                <button
                  className="secondary"
                  type="button"
                  onClick={() => setChatKey((key) => key + 1)}
                >
                  New chat
                </button>
                <button className="logout-button" onClick={handleLogout}>
                  Sign out
                </button>
              </div>
            )}
          </header>

          {uploadOpen && profile?.tenant_id && (
            <div
              className="upload-modal-backdrop"
              onClick={() => setUploadOpen(false)}
            >
              <div
                className="upload-modal"
                onClick={(event) => event.stopPropagation()}
              >
                <div className="upload-modal-header">
                  <h3>Upload document</h3>
                  <button
                    className="secondary small"
                    type="button"
                    onClick={() => setUploadOpen(false)}
                  >
                    Close
                  </button>
                </div>
                <DocumentUpload
                  isAdmin={isAdmin}
                  onUploaded={() => {
                    setUploadOpen(false);
                    void library.reload();
                  }}
                />
              </div>
            </div>
          )}

          {loading ? (
            <div className="state-card">
              <p>Checking your login session...</p>
            </div>
          ) : profile && !profile.tenant_id ? (
            <div className="state-card">
              <p>
                Your account isn't assigned to a company yet, so there are no
                documents to search. Ask your administrator to add you.
              </p>
            </div>
          ) : profile ? (
            <Chatbot key={chatKey} />
          ) : authenticated ? (
            <div className="state-card">
              <p>Signed in, but unable to load your profile.</p>
              <div className="inline-actions">
                <button onClick={() => void loadProfile()}>
                  Retry profile
                </button>
                <button className="secondary" onClick={handleLogout}>
                  Sign out
                </button>
              </div>
            </div>
          ) : (
            <div className="state-card login-card">
              <h2>Welcome back</h2>
              <p>Sign in to search company knowledge and ask questions.</p>
              <button onClick={handleLogin}>Sign in with Cognito</button>
            </div>
          )}

          {error && <p className="error-banner">{error}</p>}
        </section>
      </div>
    </main>
  );
}
