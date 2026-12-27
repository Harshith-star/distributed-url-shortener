import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../api";
import { useAuth } from "../auth";
import { ErrorNotice, useRetryCountdown } from "../components/ErrorNotice";
import { Field } from "../components/Field";

export function AuthPage({ mode }: { mode: "login" | "register" }) {
  const registering = mode === "register";
  const { login } = useAuth();
  const [email, setEmail] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const wait = useRetryCountdown(error);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (registering) await api.register({ email, username, password });
      await login(email, password); // The router leaves this page once signed in
    } catch (cause) {
      setError(cause as ApiError);
      setBusy(false);
    }
  }

  const fields = error?.fields ?? {};
  return (
    <main className="auth">
      <div className="auth-box">
        <p className="wordmark">URL Shortener</p>
        <h1>{registering ? "Create your account" : "Sign in"}</h1>
        <form onSubmit={submit}>
          <Field
            label="Email"
            type="email"
            autoComplete="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            required
            error={fields.email}
          />
          {registering && (
            <Field
              label="Username"
              autoComplete="username"
              autoCapitalize="none"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              minLength={3}
              maxLength={50}
              pattern="[a-zA-Z0-9_\-]+"
              title="Letters, numbers, hyphens and underscores"
              required
              error={fields.username}
            />
          )}
          <Field
            label="Password"
            type="password"
            autoComplete={registering ? "new-password" : "current-password"}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            minLength={registering ? 8 : undefined}
            required
            hint={registering ? "At least 8 characters, with a capital letter and a number" : undefined}
            error={fields.password}
          />
          {Object.keys(fields).length === 0 && <ErrorNotice error={error} />}
          <button className="button button-primary button-block" disabled={busy || wait > 0}>
            {registering
              ? busy ? "Creating account…" : "Create account"
              : busy ? "Signing in…" : "Sign in"}
          </button>
        </form>
        <p className="muted">
          {registering ? "Already have an account? " : "New here? "}
          <Link to={registering ? "/login" : "/register"}>
            {registering ? "Sign in" : "Create an account"}
          </Link>
        </p>
      </div>
    </main>
  );
}
