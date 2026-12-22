import { useEffect, useState } from "react";
import "./App.css";
import { API_URL, getAccessToken, getUserEmail } from "./api";
import { getCurrentUser, signInWithRedirect, signOut } from "aws-amplify/auth";
import { Hub } from "aws-amplify/utils";
import { ToastProvider } from "./toasts";
import Workspace from "./Workspace";

type Profile = {
  user_id: string;
  username: string | null;
  groups: string[];
  tenant_id: string | null;
};

/** Sign-in and session state. Everything after sign-in lives in Workspace. */
export default function App() {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [email, setEmail] = useState<string | null>(null);
  const [authenticated, setAuthenticated] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  async function loadProfile() {
    try {
      setLoading(true);
      setError("");

      await getCurrentUser();
      setAuthenticated(true);

      const token = await getAccessToken();
      const response = await fetch(`${API_URL}/auth/me`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!response.ok) {
        throw new Error(`API authentication failed: ${response.status}`);
      }

      setProfile((await response.json()) as Profile);
      setEmail(await getUserEmail());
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
    const unsubscribe = Hub.listen("auth", ({ payload }) => {
      if (payload.event === "signInWithRedirect") void loadProfile();
      if (payload.event === "signInWithRedirect_failure") {
        setLoading(false);
        setError("Cognito sign-in failed.");
      }
      if (payload.event === "signedOut") {
        setProfile(null);
        setAuthenticated(false);
      }
    });

    void loadProfile();
    return unsubscribe;
  }, []);

  async function handleLogin() {
    try {
      setError("");
      await signInWithRedirect();
    } catch (err) {
      if (err instanceof Error && err.name === "UserAlreadyAuthenticatedException") {
        await loadProfile();
        return;
      }
      const detail = err instanceof Error ? `${err.name}: ${err.message}` : String(err);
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

  const isAdmin = profile?.groups.some((group) => group.toLowerCase() === "admins") ?? false;

  if (loading) {
    return (
      <div className="splash" aria-busy="true">
        <span className="brand-mark large" aria-hidden="true">
          E
        </span>
        <span className="splash-text">Checking your session…</span>
      </div>
    );
  }

  if (profile?.tenant_id) {
    return (
      <ToastProvider>
        <Workspace tenantId={profile.tenant_id} isAdmin={isAdmin} email={email} onSignOut={handleLogout} />
      </ToastProvider>
    );
  }

  return (
    <div className="landing">
      <div className="landing-card">
        <span className="brand-mark large" aria-hidden="true">
          E
        </span>

        {profile ? (
          <>
            <h1>No company yet</h1>
            <p>
              Your account isn't assigned to a company, so there are no documents to search. Ask your
              administrator to add you.
            </p>
            <button className="secondary-button" onClick={handleLogout}>
              Sign out
            </button>
          </>
        ) : authenticated ? (
          <>
            <h1>Couldn't load your profile</h1>
            <p>You're signed in, but the API didn't respond as expected.</p>
            <div className="landing-actions">
              <button className="primary-button" onClick={() => void loadProfile()}>
                Try again
              </button>
              <button className="secondary-button" onClick={handleLogout}>
                Sign out
              </button>
            </div>
          </>
        ) : (
          <>
            <h1>EnterpriseMind</h1>
            <p>Answers from your company's documents, with a source for every claim.</p>
            <button className="primary-button" onClick={handleLogin}>
              Sign in
            </button>
            <ul className="landing-points">
              <li>
                <strong>Private by design.</strong> You only ever search your company's documents and
                your own.
              </li>
              <li>
                <strong>Cited answers.</strong> Open any citation to read the exact passage.
              </li>
              <li>
                <strong>Drop in a PDF.</strong> It's searchable seconds later.
              </li>
            </ul>
          </>
        )}

        {error && (
          <p className="landing-error" role="alert">
            {error}
          </p>
        )}
      </div>
    </div>
  );
}
