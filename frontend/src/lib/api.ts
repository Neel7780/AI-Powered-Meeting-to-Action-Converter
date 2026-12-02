import { supabase } from './supabase';

// Vite forwards same-origin /api requests to the configured backend in development.
const API_BASE_URL = import.meta.env.DEV
  ? ''
  : (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');

/**
 * Helper to build full API endpoint URL.
 */
export function getApiUrl(path: string): string {
  const cleanPath = path.startsWith('/') ? path : `/${path}`;
  return `${API_BASE_URL}${cleanPath}`;
}

let sessionRefresh: ReturnType<typeof supabase.auth.refreshSession> | undefined;

async function refreshAccessToken(rejectedToken: string, userId: string) {
  const current = (await supabase.auth.getSession()).data.session;
  if (current?.user.id !== userId) return;
  if (current?.access_token && current.access_token !== rejectedToken) return current.access_token;
  sessionRefresh ??= supabase.auth.refreshSession().finally(() => { sessionRefresh = undefined; });
  const refreshed = (await sessionRefresh).data.session;
  return refreshed?.user.id === userId ? refreshed.access_token : undefined;
}

/** Authenticated JSON requests, shared by external integration settings. */
export async function requestApi<T>(path: string, options: RequestInit = {}): Promise<T> {
  const { data: { session } } = await supabase.auth.getSession();
  const headers = new Headers(options.headers || {});
  if (!headers.has('Content-Type') && !(options.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json');
  }
  if (session?.access_token) headers.set('Authorization', `Bearer ${session.access_token}`);
  const send = () => fetch(getApiUrl(path), { cache: 'no-store', ...options, headers });
  let res = await send();
  if (res.status === 401 && session?.access_token && !(options.body instanceof ReadableStream)) {
    const token = await refreshAccessToken(session.access_token, session.user.id);
    if (token && token !== session.access_token) {
      headers.set('Authorization', `Bearer ${token}`);
      res = await send();
    }
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === 'string' ? data.detail : `HTTP ${res.status}`);
  }
  return data as T;
}
