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
