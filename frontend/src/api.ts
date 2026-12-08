const API_URL = import.meta.env.VITE_API_URL ?? "http://localhost:8000";
const TOKEN_KEY = "contribpilot_token";

export type Json = Record<string, any>;

export function saveTokenFromUrl(): void {
  const match = window.location.hash.match(/token=([^&]+)/);
  if (match) {
    sessionStorage.setItem(TOKEN_KEY, match[1]);
    window.history.replaceState(null, "", window.location.pathname);
  }
}

export function signedIn(): boolean {
  return sessionStorage.getItem(TOKEN_KEY) !== null;
}

export function signIn(): void {
  window.location.href = `${API_URL}/auth/login`;
}

export function signOut(): void {
  sessionStorage.removeItem(TOKEN_KEY);
  window.location.reload();
}

export async function api<T = any>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${sessionStorage.getItem(TOKEN_KEY) ?? ""}`,
      ...options.headers,
    },
  });
  if (response.status === 401) {
    signOut();
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail ?? `Request failed (${response.status})`);
  }
  return response.json();
}

export function post<T = any>(path: string, body: Json = {}): Promise<T> {
  return api<T>(path, { method: "POST", body: JSON.stringify(body) });
}
