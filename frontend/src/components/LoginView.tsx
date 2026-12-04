import { useState, type FormEvent } from "react";
import type { V1HealthResponse } from "../api/types";
import { loginWithPassword } from "../api/auth";
import { ApiError } from "../api/client";
import { HealthStatusBadge } from "./StatusBadge";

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
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAuthError(null);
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
          Sign In to Workspace
        </h1>
        <p className="text-sm text-slate-400">
          Authenticate with JWT bearer credentials to upload documents, inspect OCR &amp; LLM
          extractions, review validation issues, and run hybrid search.
        </p>
      </header>

      <div className="grid gap-6 md:grid-cols-2">
        <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-6 shadow-lg">
          <h2 className="mb-4 text-base font-medium text-slate-100">JWT Authentication</h2>
          <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
            <div>
              <label htmlFor="login-username" className="mb-1 block text-xs font-medium text-slate-300">
                Username
              </label>
              <input
                id="login-username"
                name="username"
                type="text"
                autoComplete="username"
                required
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="admin"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="login-password" className="mb-1 block text-xs font-medium text-slate-300">
                Password
              </label>
              <input
                id="login-password"
                name="password"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
              />
            </div>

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
              {submitting ? "Signing in..." : "Sign In"}
            </button>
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
