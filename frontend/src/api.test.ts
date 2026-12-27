import { beforeEach, expect, test, vi } from "vitest";
import { api, ApiError, hasSession, setSessionLostHandler } from "./api";

const KEY = "url-shortener.session";
const json = (status: number, body: unknown, headers = {}) =>
  new Response(JSON.stringify(body), { status, headers });
const session = (access: string) =>
  localStorage.setItem(KEY, JSON.stringify({ access_token: access, refresh_token: "r1" }));
const fetchMock = vi.fn<(url: string, init: RequestInit) => Promise<Response>>();

beforeEach(() => {
  localStorage.clear();
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

/** Server that accepts only the access token "new". */
function serve(refresh: () => Response) {
  fetchMock.mockImplementation(async (url, init) => {
    if (url.endsWith("/auth/refresh")) return refresh();
    const authorized = (init.headers as Record<string, string>).Authorization === "Bearer new";
    return authorized ? json(200, { id: "1" }) : json(401, { detail: "Expired" });
  });
}

test("parallel requests with an expired token share one refresh and are retried", async () => {
  session("old");
  serve(() => json(200, { access_token: "new", refresh_token: "r2" }));
  await Promise.all([api.me(), api.listUrls(1), api.getUrl("a")]);
  expect(fetchMock.mock.calls.filter(([url]) => url.endsWith("/auth/refresh"))).toHaveLength(1);
  expect(JSON.parse(localStorage.getItem(KEY)!).refresh_token).toBe("r2");
});

test("a rejected refresh token ends the session", async () => {
  const lost = vi.fn();
  setSessionLostHandler(lost);
  session("old");
  serve(() => json(401, { error: "Token has been revoked" }));
  await expect(api.me()).rejects.toMatchObject({ status: 401 });
  expect(lost).toHaveBeenCalledOnce();
  expect(hasSession()).toBe(false);
});

test.each([429, 503])("a temporary %i on refresh keeps the session", async (status) => {
  session("old");
  serve(() => json(status, { error: "Wait" }, { "Retry-After": "7" }));
  await expect(api.me()).rejects.toMatchObject({ status, retryAfter: 7 });
  expect(hasSession()).toBe(true);
});

test("validation errors are mapped to field names", async () => {
  const details = [{ field: "body.password", message: "Value error, Needs a digit" }];
  fetchMock.mockResolvedValue(json(422, { error: "Validation error", details }));
  const error = await api.register({ email: "", username: "", password: "" }).catch((e) => e);
  expect(error).toBeInstanceOf(ApiError);
  expect(error.fields).toEqual({ password: "Needs a digit" });
});

test("logout clears the session even when the server is unreachable", async () => {
  session("new");
  fetchMock.mockRejectedValue(new TypeError("offline"));
  await api.logout();
  expect(hasSession()).toBe(false);
});
