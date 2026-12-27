import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { App } from "./App";
import { AuthProvider } from "./auth";
import { lastDays } from "./components/ClicksChart";

const link = {
  id: "1", slug: "abc", long_url: "https://example.com/page", title: "Docs",
  short_url: "http://localhost:8001/abc", is_custom_alias: false, click_count: 3,
  expires_at: new Date(Date.now() + 3_600_000 * 5).toISOString(), created_at: new Date().toISOString(),
};
const json = (status: number, body: unknown, headers = {}) =>
  new Response(JSON.stringify(body), { status, headers });
let routes: Record<string, () => Response>;

beforeEach(() => {
  localStorage.clear();
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  routes = {
    "POST /auth/login": () => json(200, { access_token: "a", refresh_token: "r" }),
    "POST /auth/logout": () => json(200, {}),
    "GET /auth/me": () => json(200, { id: "u", email: "a@b.co", username: "ada" }),
    "GET /urls/": () => json(200, { items: [], total: 0, page: 1, pages: 0 }),
  };
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const path = new URL(url).pathname.replace("/api/v1", "");
    return routes[`${init.method} ${path}`]();
  });
});
afterEach(cleanup);

const show = () => render(<MemoryRouter><AuthProvider><App /></AuthProvider></MemoryRouter>);
const signedIn = () =>
  localStorage.setItem("url-shortener.session", '{"access_token":"a","refresh_token":"r"}');

test("signs in, shows the empty state and signs out", async () => {
  const user = userEvent.setup();
  show();
  await user.type(screen.getByLabelText("Email"), "a@b.co");
  await user.type(screen.getByLabelText("Password"), "Secret123");
  await user.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByText("No links yet")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Sign out" }));
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
});

test("creates a link, lists it and deletes it after confirmation", async () => {
  const user = userEvent.setup();
  signedIn();
  show();
  await screen.findByText("No links yet");
  const listed = { items: [link], total: 1, page: 1, pages: 1 };
  routes["POST /urls/"] = () => {
    routes["GET /urls/"] = () => json(200, listed);
    return json(201, link);
  };
  await user.type(screen.getByLabelText("Destination URL"), "example.com/page");
  await user.click(screen.getByRole("button", { name: "Shorten" }));
  expect(await screen.findByText("in 4 hours")).toBeTruthy();

  routes["DELETE /urls/abc"] = () => {
    routes["GET /urls/"] = () => json(200, { items: [], total: 0, page: 1, pages: 0 });
    return json(200, {});
  };
  await user.click(screen.getByRole("button", { name: "Delete abc" }));
  await user.click(screen.getByRole("button", { name: "Delete link" }));
  expect(await screen.findByText("No links yet")).toBeTruthy();
});

test("a 429 shows the wait and disables submitting", async () => {
  const user = userEvent.setup();
  signedIn();
  show();
  await screen.findByText("No links yet");
  routes["POST /urls/"] = () => json(429, { error: "Slow down" }, { "Retry-After": "42" });
  await user.type(screen.getByLabelText("Destination URL"), "example.com");
  const submit = screen.getByRole<HTMLButtonElement>("button", { name: "Shorten" });
  await user.click(submit);
  expect(await screen.findByText("You can try again in 42s.")).toBeTruthy();
  await waitFor(() => expect(submit.disabled).toBe(true));
});

test("days without clicks are filled with zero", () => {
  const days = lastDays([{ date: "2026-01-02", clicks: 4 }], new Date("2026-01-03T10:00:00Z"));
  expect(days).toHaveLength(30);
  expect(days.slice(-3).map((day) => day.clicks)).toEqual([0, 4, 0]);
});
