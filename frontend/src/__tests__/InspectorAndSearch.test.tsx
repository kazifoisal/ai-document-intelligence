import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { clearStoredToken, setStoredToken } from "../api/client";

const V1_HEALTH_OK = {
  status: "ok",
  service: "AI-Powered Document Intelligence System",
  version: "0.1.0",
  environment: "development",
  checks: {
    database: { status: "ok", latency_ms: 1.8, pgvector_installed: true, error: null },
    redis: { status: "ok", latency_ms: 0.7, error: null },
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

const DOC_ID = "11111111-1111-1111-1111-111111111111";

function renderApp() {
  setStoredToken("valid-jwt-token");
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  );
}

function jsonResponse(body: unknown, status = 200) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    }),
  );
}

describe("Search Page and Developer / Inspector Page", () => {
  beforeEach(() => {
    clearStoredToken();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    clearStoredToken();
  });

  it("toggles keyword/semantic/hybrid modes and renders XSS-safe highlighted snippets", async () => {
    const requestedModes: string[] = [];

    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/v1/health")) return jsonResponse(V1_HEALTH_OK);
      if (url.endsWith("/api/v1/auth/me")) {
        return jsonResponse({ id: "u-1", username: "admin", is_active: true, created_at: "2026-12-04T00:00:00Z" });
      }
      if (url.includes("/api/v1/documents?")) {
        return jsonResponse({ items: [], total: 0, limit: 20, offset: 0 });
      }
      if (url.includes("/api/v1/search?")) {
        const parsed = new URL(url, "http://localhost");
        const mode = parsed.searchParams.get("mode") || "hybrid";
        requestedModes.push(mode);
        return jsonResponse({
          query: parsed.searchParams.get("q"),
          mode,
          top_k: 10,
          semantic_weight: mode === "keyword" ? 0.0 : 0.7,
          keyword_weight: mode === "semantic" ? 0.0 : 0.3,
          rrf_k: 60,
          hits: [
            {
              document_id: DOC_ID,
              chunk_index: 0,
              page_number: 1,
              score: 0.01603,
              semantic_score: 0.892,
              keyword_score: 0.512,
              semantic_rank: 1,
              keyword_rank: 2,
              snippet:
                "&lt;script&gt;alert(1)&lt;/script&gt; Metro Grid <mark>kilowatt</mark> statement",
              chunk_text: "<script>alert(1)</script> Metro Grid kilowatt statement",
            },
          ],
        });
      }
      return jsonResponse({});
    });

    renderApp();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Search" })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    const queryInput = await screen.findByLabelText("Search query");
    fireEvent.change(queryInput, { target: { value: "kilowatt" } });

    const submitButtons = screen.getAllByRole("button", { name: "Search" });
    fireEvent.click(submitButtons[submitButtons.length - 1]);

    await waitFor(() => {
      expect(screen.getByText("rrf 0.01603")).toBeInTheDocument();
    });
    const highlighted = screen.getByText("kilowatt");
    expect(highlighted.tagName.toLowerCase()).toBe("mark");
    // Escaped script tag stays literal text, never an active DOM script node
    expect(document.querySelector("script")).toBeNull();
    expect(screen.getByText(/<script>alert\(1\)<\/script>/)).toBeInTheDocument();

    // Switch mode buttons (Semantic, then Keyword)
    fireEvent.click(screen.getByRole("button", { name: "Semantic" }));
    await waitFor(() => {
      expect(requestedModes).toContain("semantic");
    });
    fireEvent.click(screen.getByRole("button", { name: "Keyword" }));
    await waitFor(() => {
      expect(requestedModes).toContain("keyword");
    });
  });

  it("renders Inspector telemetry, timeline, raw view tabs, live SSE stream, and /api/v1/config viewer", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/v1/health")) return jsonResponse(V1_HEALTH_OK);
      if (url.endsWith("/api/v1/auth/me")) {
        return jsonResponse({ id: "u-1", username: "admin", is_active: true, created_at: "2026-12-04T00:00:00Z" });
      }
      if (url.endsWith("/api/v1/queue/stats")) {
        return jsonResponse({
          broker_ok: true,
          queued_tasks: 3,
          dead_letter_tasks: 1,
          dead_letter_queue_name: "docintel:dlq",
          active_tasks: 1,
          reserved_tasks: 0,
          scheduled_tasks: 0,
          workers_online: 2,
          workers: ["celery@worker-1", "celery@worker-2"],
          error: null,
        });
      }
      if (url.endsWith("/api/v1/metrics")) {
        return jsonResponse({
          documents_total: 18,
          documents_by_status: { completed: 15, needs_review: 2, failed: 1 },
          dead_letter_documents: 1,
          total_pages: 44,
          total_extractions: 20,
          manual_corrections: 2,
          stages: [],
          validation_issues: [],
        });
      }
      if (url.endsWith("/api/v1/config")) {
        return jsonResponse({
          app_name: "DocIntel",
          app_version: "0.1.0",
          app_env: "development",
          debug: false,
          log_level: "INFO",
          log_format: "json",
          api_port: 8000,
          api_key_configured: true,
          gemini_configured: true,
          llm_provider: "gemini",
          gemini_model: "gemini-3.5-flash-lite",
          gemini_use_vertexai: false,
          settings: {
            search_rrf_k: 60,
            ocr_dpi: 300,
          },
        });
      }
      if (url.includes("/api/v1/documents?")) {
        return jsonResponse({
          items: [
            {
              id: DOC_ID,
              original_filename: "inspector_target.pdf",
              mime_type: "application/pdf",
              size_bytes: 1024,
              sha256: "a".repeat(64),
              status: "completed",
              page_count: 1,
              error_message: null,
              created_at: "2026-12-04T00:00:00Z",
              updated_at: "2026-12-04T00:01:00Z",
            },
          ],
          total: 1,
          limit: 50,
          offset: 0,
        });
      }
      if (url.endsWith(`/api/v1/documents/${DOC_ID}/history`)) {
        return jsonResponse([
          {
            id: "hist-1",
            stage: "text_extraction",
            status: "succeeded",
            attempt: 1,
            started_at: "2026-12-04T00:00:10Z",
            finished_at: "2026-12-04T00:00:11Z",
            duration_ms: 485,
            error: null,
            details: { ocr_pages: 1 },
          },
        ]);
      }
      if (url.includes(`/api/v1/documents/${DOC_ID}/result`)) {
        return jsonResponse({
          document: {
            id: DOC_ID,
            original_filename: "inspector_target.pdf",
            mime_type: "application/pdf",
            size_bytes: 1024,
            sha256: "a".repeat(64),
            status: "completed",
            page_count: 1,
            error_message: null,
            created_at: "2026-12-04T00:00:00Z",
            updated_at: "2026-12-04T00:01:00Z",
          },
          extraction: {
            id: "ext-1",
            document_id: DOC_ID,
            version: 1,
            invoice_number: "INV-900",
            invoice_date: "2026-11-10",
            supplier_name: "GridCo",
            customer_name: "Acme",
            subtotal: "50.00",
            tax: "5.00",
            total: "55.00",
            currency: "USD",
            line_items: [],
            field_confidences: {},
            is_manual_correction: false,
            corrected_by: null,
            raw_llm_prompt: "Redacted prompt text",
            raw_llm_output: "{\"invoice_number\": \"INV-900\"}",
            created_at: "2026-12-04T00:01:00Z",
          },
          validation_issues: [
            {
              id: "iss-1",
              document_id: DOC_ID,
              extraction_id: "ext-1",
              rule_code: "TAX_RATE_SUSPICIOUS",
              severity: "warning",
              field: "tax",
              message: "Tax rate outside configured range",
              resolved: false,
              created_at: "2026-12-04T00:01:00Z",
            },
          ],
          pages: [
            {
              page_number: 1,
              extraction_method: "ocr",
              ocr_confidence: 0.884,
              extracted_text: "RAW OCR PAGE TEXT 900",
            },
          ],
          total_pages: 1,
        });
      }
      if (url.endsWith(`/api/v1/documents/${DOC_ID}/events`)) {
        const enc = new TextEncoder();
        const stream = new ReadableStream({
          start(controller) {
            controller.enqueue(
              enc.encode(
                `event: stage\ndata: ${JSON.stringify({ stage: "validation", status: "succeeded", duration_ms: 14 })}\n\n`,
              ),
            );
            controller.enqueue(
              enc.encode(
                `event: complete\ndata: ${JSON.stringify({ status: "completed", progress_percent: 100 })}\n\n`,
              ),
            );
            controller.close();
          },
        });
        return Promise.resolve(
          new Response(stream, { status: 200, headers: { "Content-Type": "text/event-stream" } }),
        );
      }
      return jsonResponse({});
    });

    renderApp();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Developer / Inspector" })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "Developer / Inspector" }));

    // Live system status & queue stats
    await waitFor(() => {
      expect(screen.getByText("2 ONLINE")).toBeInTheDocument();
      expect(screen.getByText("Queued 3")).toBeInTheDocument();
      expect(screen.getByText("search_rrf_k")).toBeInTheDocument();
    });

    // Document timeline + Raw Pages tab
    await waitFor(() => {
      expect(screen.getByText("text_extraction")).toBeInTheDocument();
      expect(screen.getByText("485 ms")).toBeInTheDocument();
      expect(screen.getByText("RAW OCR PAGE TEXT 900")).toBeInTheDocument();
      expect(screen.getByText("OCR conf: 88.4%")).toBeInTheDocument();
    });

    // Switch through Raw View tabs
    fireEvent.click(screen.getByRole("tab", { name: "LLM Prompt & Response" }));
    expect(screen.getByText("Redacted prompt text")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Structured JSON" }));
    expect(screen.getByText(/"invoice_number": "INV-900"/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Validation Issues" }));
    expect(screen.getByText("TAX_RATE_SUSPICIOUS")).toBeInTheDocument();

    // Live SSE log stream filtered by document ID
    fireEvent.click(screen.getByRole("button", { name: "Connect Stream" }));
    await waitFor(() => {
      expect(screen.getByText("[stage]")).toBeInTheDocument();
      expect(screen.getByText("[complete]")).toBeInTheDocument();
    });
  });
});
