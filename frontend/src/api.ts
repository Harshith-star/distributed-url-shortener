/** Typed client for the existing FastAPI endpoints. */

const API_URL = (import.meta.env.VITE_API_URL ?? "http://localhost:8001").replace(/\/$/, "");
const STORAGE_KEY = "url-shortener.session";

export interface User {
  id: string;
  email: string;
  username: string;
}

export interface ShortUrl {
  id: string;
  slug: string;
  long_url: string;
  title: string | null;
  short_url: string;
  is_custom_alias: boolean;
  click_count: number;
  expires_at: string | null;
  created_at: string;
}

export interface UrlPage {
  items: ShortUrl[];
  total: number;
  page: number;
  pages: number;
}

export interface NewUrl {
  long_url: string;
  custom_alias?: string;
  title?: string;
  expires_at?: string;
}

export interface Analytics {
  slug: string;
  total_clicks: number;
  unique_visitors: number;
  clicks_by_date: { date: string; clicks: number }[];
  clicks_by_country: { country_code: string | null; clicks: number }[];
  clicks_by_browser: { browser: string | null; clicks: number }[];
  clicks_by_os: { os: string | null; clicks: number }[];
  clicks_by_device: { device_type: string | null; clicks: number }[];
}

interface Tokens {
  access_token: string;
  refresh_token: string;
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly retryAfter: number | null = null,
    /** Validation messages by field name. */
    readonly fields: Record<string, string> = {},
  ) {
    super(message);
  }
}

// ── Session ──────────────────────────────────────────────────────────────────
// The API returns tokens in the body rather than in cookies, so they are kept
// in localStorage. Reading storage each time keeps several tabs in step.

let onSessionLost = () => {};

export function setSessionLostHandler(handler: () => void) {
  onSessionLost = handler;
}

function readTokens(): Tokens | null {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "null");
  } catch {
    return null;
  }
}

function saveTokens({ access_token, refresh_token }: Tokens) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify({ access_token, refresh_token }));
}

export const hasSession = () => readTokens() !== null;
export const clearSession = () => localStorage.removeItem(STORAGE_KEY);

// ── Transport ────────────────────────────────────────────────────────────────

async function send(method: string, path: string, body?: unknown, token?: string) {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (token) headers.Authorization = `Bearer ${token}`;
  try {
    return await fetch(`${API_URL}/api/v1${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError("Can't reach the server. Check your connection and try again.", 0);
  }
}

async function toError(response: Response): Promise<ApiError> {
  const body = await response.json().catch(() => ({}));
  const fields: Record<string, string> = {};
  for (const { field, message } of body.details ?? []) {
    const name = String(field).split(".").pop()!;
    fields[name] = String(message).replace(/^Value error, /, "");
  }
  const message =
    body.error ??
    (typeof body.detail === "string" ? body.detail : "Something went wrong. Please try again.");
  const retryAfter = Number(response.headers.get("Retry-After")) || null;
  return new ApiError(message, response.status, retryAfter, fields);
}

async function parse<T>(response: Response): Promise<T> {
  if (!response.ok) throw await toError(response);
  return response.json();
}

let refreshing: Promise<string> | null = null;

/** Parallel requests that all hit an expired token share a single refresh. */
function refreshAccessToken(refreshToken: string): Promise<string> {
  refreshing ??= send("POST", "/auth/refresh", { refresh_token: refreshToken })
    .then((response) => parse<Tokens>(response))
    .then((tokens) => {
      saveTokens(tokens);
      return tokens.access_token;
    })
    .finally(() => {
      refreshing = null;
    });
  return refreshing;
}

function endSession() {
  clearSession();
  onSessionLost();
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const tokens = readTokens();
  let response = await send(method, path, body, tokens?.access_token);

  if (response.status === 401 && tokens) {
    let accessToken: string;
    try {
      accessToken = await refreshAccessToken(tokens.refresh_token);
    } catch (error) {
      // Being rate limited or offline is temporary; only a rejected refresh
      // token means the session is over.
      if (error instanceof ApiError && error.status === 401) endSession();
      throw error;
    }
    response = await send(method, path, body, accessToken);
    if (response.status === 401) endSession();
  }
  return parse<T>(response);
}

// ── Endpoints ────────────────────────────────────────────────────────────────

export const api = {
  register: (data: { email: string; username: string; password: string }) =>
    send("POST", "/auth/register", data).then((response) => parse<User>(response)),

  async login(email: string, password: string) {
    saveTokens(await parse<Tokens>(await send("POST", "/auth/login", { email, password })));
  },

  /** Always ends the local session, even if the server can't be reached. */
  async logout() {
    const tokens = readTokens();
    clearSession();
    if (tokens) {
      await send(
        "POST",
        "/auth/logout",
        { refresh_token: tokens.refresh_token },
        tokens.access_token,
      ).catch(() => {});
    }
  },

  me: () => request<User>("GET", "/auth/me"),
  listUrls: (page: number) => request<UrlPage>("GET", `/urls/?page=${page}&size=20`),
  getUrl: (slug: string) => request<ShortUrl>("GET", `/urls/${encodeURIComponent(slug)}`),
  createUrl: (data: NewUrl) => request<ShortUrl>("POST", "/urls/", data),
  deleteUrl: (slug: string) => request<unknown>("DELETE", `/urls/${encodeURIComponent(slug)}`),
  analytics: (slug: string) =>
    request<Analytics>("GET", `/analytics/${encodeURIComponent(slug)}`),
};
