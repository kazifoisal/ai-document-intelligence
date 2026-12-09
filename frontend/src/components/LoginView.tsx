import { useState, type FormEvent } from "react";
import type { V1HealthResponse } from "../api/types";
import { loginWithPassword, registerAccount } from "../api/auth";
import { ApiError } from "../api/client";
import { HealthStatusBadge } from "./StatusBadge";

type AuthMode = "signin" | "signup";

interface LoginViewProps {
  onSuccess: (token: string) => void;
  health?: V1HealthResponse;
  healthLoading: boolean;
  healthError: unknown;
  onRefreshHealth: () => void;
  healthFetching: boolean;
}

export function LoginView({
  onSuccess,
  health,
  healthLoading,
  healthError,
  onRefreshHealth,
  healthFetching,
}: LoginViewProps) {
  const [mode, setMode] = useState<AuthMode>("signin");
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);

  function switchMode(next: AuthMode) {
    setMode(next);
    setAuthError(null);
    setPassword("");
    setConfirmPassword("");
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAuthError(null);

    if (mode === "signup") {
      const cleanUser = username.trim();
      const cleanEmail = email.trim();
      if (!/^[A-Za-z0-9_.@-]{3,64}$/.test(cleanUser)) {
        setAuthError(
          "Username must be 3–64 characters using letters, numbers, _, ., @, or -.",
        );
        return;
      }
      if (password.length < 8) {
        setAuthError("Password must be at least 8 characters.");
        return;
      }
      if (password !== confirmPassword) {
        setAuthError("Passwords do not match.");
        return;
      }
      setSubmitting(true);
      try {
        const token = await registerAccount({
          username: cleanUser,
          email: cleanEmail,
          password,
          full_name: fullName.trim() || undefined,
        });
        onSuccess(token.access_token);
      } catch (err) {
        if (err instanceof ApiError) {
          setAuthError(err.message);
        } else {
          setAuthError(err instanceof Error ? err.message : "Sign-up failed");
        }
      } finally {
        setSubmitting(false);
      }
      return;
    }

    setSubmitting(true);
    try {
      const token = await loginWithPassword(username.trim(), password);
      onSuccess(token.access_token);
    } catch (err) {
      if (err instanceof ApiError) {
        setAuthError(err.message);
      } else {
        setAuthError(err instanceof Error ? err.message : "Sign-in failed");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-4xl flex-col justify-center gap-6 px-6 py-12">
      <header className="space-y-2">
        <p className="text-xs font-semibold uppercase tracking-widest text-sky-400">
          AI-Powered Document Intelligence System
        </p>
        <h1 className="text-3xl font-semibold tracking-tight text-white">
          {mode === "signin" ? "Sign In to Workspace" : "Create Your Workspace Account"}
        </h1>
        <p className="text-sm text-slate-400">
          {mode === "signin"
            ? "Authenticate with JWT bearer credentials to upload documents, inspect OCR & LLM extractions, review validation issues, and run hybrid search."
            : "Create an account for your own isolated document workspace with OCR, Gemini extraction, validation, and hybrid search."}
        </p>
      </header>

      <div className="grid gap-6 md:grid-cols-2">
        <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-6 shadow-lg">
          <div className="mb-5 flex items-center justify-between gap-3">
            <h2 className="text-base font-medium text-slate-100">
              {mode === "signin" ? "JWT Authentication" : "Account Registration"}
            </h2>
            <div
              role="tablist"
              aria-label="Authentication mode"
              className="inline-flex rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-xs"
            >
              <button
                type="button"
                role="tab"
                aria-selected={mode === "signin"}
                onClick={() => switchMode("signin")}
                className={`rounded-md px-3 py-1 font-medium transition ${
                  mode === "signin"
                    ? "bg-sky-500 text-slate-950"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Sign In
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={mode === "signup"}
                onClick={() => switchMode("signup")}
                className={`rounded-md px-3 py-1 font-medium transition ${
                  mode === "signup"
                    ? "bg-sky-500 text-slate-950"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Sign Up
              </button>
            </div>
          </div>

          <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
            {mode === "signup" && (
              <div>
                <label
                  htmlFor="signup-fullname"
                  className="mb-1 block text-xs font-medium text-slate-300"
                >
                  Full Name <span className="text-slate-500">(optional)</span>
                </label>
                <input
                  id="signup-fullname"
                  name="full_name"
                  type="text"
                  autoComplete="name"
                  maxLength={120}
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Jane Doe"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                />
              </div>
            )}

            <div>
              <label
                htmlFor="login-username"
                className="mb-1 block text-xs font-medium text-slate-300"
              >
                {mode === "signin" ? "Username or Email" : "Username"}
              </label>
              <input
                id="login-username"
                name="username"
                type="text"
                autoComplete="username"
                required
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder={mode === "signin" ? "admin or you@example.com" : "jane_doe"}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
              />
            </div>

            {mode === "signup" && (
              <div>
                <label
                  htmlFor="signup-email"
                  className="mb-1 block text-xs font-medium text-slate-300"
                >
                  Email
                </label>
                <input
                  id="signup-email"
                  name="email"
                  type="email"
                  autoComplete="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="jane@company.com"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                />
              </div>
            )}

            <div>
              <label
                htmlFor="login-password"
                className="mb-1 block text-xs font-medium text-slate-300"
              >
                Password
              </label>
              <input
                id="login-password"
                name="password"
                type="password"
                autoComplete={mode === "signin" ? "current-password" : "new-password"}
                required
                minLength={mode === "signup" ? 8 : undefined}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={mode === "signup" ? "At least 8 characters" : ""}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
              />
            </div>

            {mode === "signup" && (
              <div>
                <label
                  htmlFor="signup-confirm-password"
                  className="mb-1 block text-xs font-medium text-slate-300"
                >
                  Confirm Password
                </label>
                <input
                  id="signup-confirm-password"
                  name="confirm_password"
                  type="password"
                  autoComplete="new-password"
                  required
                  minLength={8}
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="Re-enter password"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                />
              </div>
            )}

            {authError && (
              <div
                role="alert"
                className="rounded-lg border border-rose-500/30 bg-rose-950/40 px-3 py-2 text-xs text-rose-200"
              >
                {authError}
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="w-full rounded-lg bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:bg-sky-400 disabled:opacity-50"
            >
              {submitting
                ? mode === "signin"
                  ? "Signing in..."
                  : "Creating account..."
                : mode === "signin"
                  ? "Sign In"
                  : "Create Account"}
            </button>

            <p className="pt-1 text-center text-xs text-slate-400">
              {mode === "signin" ? (
                <>
                  Don&apos;t have an account?{" "}
                  <button
                    type="button"
                    onClick={() => switchMode("signup")}
                    className="font-medium text-sky-400 hover:text-sky-300 hover:underline"
                  >
                    Sign up
                  </button>
                </>
              ) : (
                <>
                  Already have an account?{" "}
                  <button
                    type="button"
                    onClick={() => switchMode("signin")}
                    className="font-medium text-sky-400 hover:text-sky-300 hover:underline"
                  >
                    Sign in
                  </button>
                </>
              )}
            </p>
          </form>
        </section>

        <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-6 shadow-lg">
          <div className="mb-5 flex items-center justify-between">
            <h2 className="text-base font-medium text-slate-100">System Readiness</h2>
            <button
              type="button"
              onClick={onRefreshHealth}
              disabled={healthFetching}
              className="rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:bg-slate-700 disabled:opacity-50"
            >
              {healthFetching ? "Checking..." : "Refresh"}
            </button>
          </div>

          {healthLoading && (
            <p className="text-sm text-slate-400">Querying live backend health checks...</p>
          )}

          {Boolean(healthError) && (
            <div className="rounded-lg border border-rose-500/30 bg-rose-950/40 p-4 text-sm text-rose-200">
              <p className="font-medium">Unable to reach backend API</p>
              <p className="mt-1 text-xs text-rose-300">
                {healthError instanceof Error ? healthError.message : "Unknown network error"}
              </p>
            </div>
          )}

          {health && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-4">
                <div>
                  <p className="text-sm font-medium text-white">{health.service}</p>
                  <p className="text-xs text-slate-400">
                    v{health.version} · {health.environment}
                  </p>
                </div>
                <HealthStatusBadge ok={health.status === "ok"} label={health.status.toUpperCase()} />
              </div>

              <dl className="grid gap-3">
                <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                  <div className="flex items-center justify-between">
                    <dt className="text-xs font-medium text-slate-200">PostgreSQL 16</dt>
                    <HealthStatusBadge
                      ok={health.checks.database.status === "ok"}
                      label={health.checks.database.status.toUpperCase()}
                    />
                  </div>
                  <dd className="mt-1.5 flex flex-wrap gap-x-4 text-xs text-slate-400">
                    <span>Latency: {health.checks.database.latency_ms} ms</span>
                    <span>
                      pgvector: {health.checks.database.pgvector_installed ? "installed" : "missing"}
                    </span>
                    {health.checks.database.error && (
                      <span className="text-rose-300">Error: {health.checks.database.error}</span>
                    )}
                  </dd>
                </div>

                <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                  <div className="flex items-center justify-between">
                    <dt className="text-xs font-medium text-slate-200">Redis Broker</dt>
                    <HealthStatusBadge
                      ok={health.checks.redis.status === "ok"}
                      label={health.checks.redis.status.toUpperCase()}
                    />
                  </div>
                  <dd className="mt-1.5 text-xs text-slate-400">
                    <p>Latency: {health.checks.redis.latency_ms} ms</p>
                    {health.checks.redis.error && (
                      <p className="text-rose-300">Error: {health.checks.redis.error}</p>
                    )}
                  </dd>
                </div>

                <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                  <div className="flex items-center justify-between">
                    <dt className="text-xs font-medium text-slate-200">Celery Workers</dt>
                    <HealthStatusBadge
                      ok={health.checks.worker.status === "ok"}
                      label={health.checks.worker.status.toUpperCase()}
                    />
                  </div>
                  <dd className="mt-1.5 text-xs text-slate-400">
                    <p>Online: {health.checks.worker.workers_online}</p>
                    {health.checks.worker.error && (
                      <p className="text-rose-300">Error: {health.checks.worker.error}</p>
                    )}
                  </dd>
                </div>

                <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                  <div className="flex items-center justify-between">
                    <dt className="text-xs font-medium text-slate-200">LLM Provider</dt>
                    <HealthStatusBadge
                      ok={health.checks.llm.status === "ok"}
                      label={health.checks.llm.status.toUpperCase()}
                    />
                  </div>
                  <dd className="mt-1.5 flex flex-wrap gap-x-4 text-xs text-slate-400">
                    <span>
                      {health.checks.llm.provider} · {health.checks.llm.model}
                    </span>
                    {health.checks.llm.error && (
                      <span className="text-rose-300">Error: {health.checks.llm.error}</span>
                    )}
                  </dd>
                </div>
              </dl>
            </div>
          )}
        </section>
      </div>
    </main>
  );
}
