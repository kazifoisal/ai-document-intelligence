import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { clearStoredToken } from "../api/client";

function renderApp() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  );
}

const V1_HEALTH_OK = {
  status: "ok",
  service: "AI-Powered Document Intelligence System",
  version: "0.1.0",
  environment: "development",
  checks: {
    database: {
      status: "ok",
      latency_ms: 1.8,
      pgvector_installed: true,
      error: null,
    },
    redis: {
      status: "ok",
      latency_ms: 0.7,
      error: null,
    },
    worker: {
      status: "ok",
      latency_ms: 12.4,
      workers_online: 2,
      workers: ["celery@worker-1", "celery@worker-2"],
      error: null,
    },
    llm: {
      status: "ok",
      provider: "gemini",
      model: "gemini-3.5-flash-lite",
      configured: true,
      probe_mode: "config",
      latency_ms: null,
      error: null,
    },
  },
};

describe("App authentication and /api/v1 health shell", () => {
  beforeEach(() => {
    clearStoredToken();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    clearStoredToken();
  });

  it("renders live PostgreSQL, Redis, Celery worker, and LLM checks from /api/v1/health", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(JSON.stringify(V1_HEALTH_OK), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    renderApp();

    await waitFor(() => {
      expect(screen.getByText("pgvector: installed")).toBeInTheDocument();
    });
    expect(screen.getByText("Latency: 1.8 ms")).toBeInTheDocument();
    expect(screen.getByText("Latency: 0.7 ms")).toBeInTheDocument();
    expect(screen.getByText("Online: 2")).toBeInTheDocument();
    expect(screen.getByText("gemini · gemini-3.5-flash-lite")).toBeInTheDocument();
  });

  it("renders explicit error banner when API is unreachable", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValueOnce(new Error("Network down"));

    renderApp();

    await waitFor(() => {
      expect(screen.getByText("Unable to reach backend API")).toBeInTheDocument();
    });
    expect(screen.getByText("Network down")).toBeInTheDocument();
  });

  it("logs in via /api/v1/auth/token and opens Dashboard workspace", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/v1/health")) {
        return Promise.resolve(
          new Response(JSON.stringify(V1_HEALTH_OK), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      if (url.endsWith("/api/v1/auth/token")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              access_token: "jwt-token-123",
              token_type: "bearer",
              expires_in: 3600,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      if (url.endsWith("/api/v1/auth/me")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: "u-1",
              username: "admin",
              is_active: true,
              created_at: "2026-12-04T00:00:00Z",
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      if (url.includes("/api/v1/documents?")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ items: [], total: 0, limit: 20, offset: 0 }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });

    renderApp();

    fireEvent.change(screen.getByLabelText(/Username/i), {
      target: { value: "admin" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "super-secret-password" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Sign In" }));

    await waitFor(() => {
      expect(screen.getByText("Documents Dashboard")).toBeInTheDocument();
    });
    expect(screen.getByText("admin")).toBeInTheDocument();
  });
});
