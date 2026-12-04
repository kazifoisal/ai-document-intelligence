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
const FAILED_DOC_ID = "44444444-4444-4444-4444-444444444444";
const PROC_DOC_ID = "55555555-5555-5555-5555-555555555555";
const EXT_ID = "22222222-2222-2222-2222-222222222222";
const ISSUE_ID = "33333333-3333-3333-3333-333333333333";

const DOC_NEEDS_REVIEW = {
  id: DOC_ID,
  original_filename: "invoice_001.pdf",
  mime_type: "application/pdf",
  size_bytes: 2048,
  sha256: "a".repeat(64),
  status: "needs_review",
  page_count: 1,
  error_message: null,
  created_at: "2026-12-04T00:00:00Z",
  updated_at: "2026-12-04T00:01:00Z",
};

const DOC_FAILED = {
  id: FAILED_DOC_ID,
  original_filename: "corrupted_scan.pdf",
  mime_type: "application/pdf",
  size_bytes: 512,
  sha256: "b".repeat(64),
  status: "failed",
  page_count: null,
  error_message: "corrupted_file: invalid PDF header",
  created_at: "2026-12-04T00:02:00Z",
  updated_at: "2026-12-04T00:02:05Z",
};

const DOC_PROCESSING = {
  id: PROC_DOC_ID,
  original_filename: "live_stream_invoice.pdf",
  mime_type: "application/pdf",
  size_bytes: 1500,
  sha256: "c".repeat(64),
  status: "processing",
  page_count: 1,
  error_message: null,
  created_at: "2026-12-04T00:03:00Z",
  updated_at: "2026-12-04T00:03:01Z",
};

const EXTRACTION_V1 = {
  id: EXT_ID,
  document_id: DOC_ID,
  version: 1,
  invoice_number: "INV-2026-0042",
  invoice_date: "2026-11-15",
  supplier_name: "ACME GmbH",
  customer_name: "Globex Ltd",
  subtotal: "100.0000",
  tax: "19.0000",
  total: "125.0000",
  currency: "EUR",
  line_items: [
    { description: "Widget A", quantity: "2", unit_price: "50.00", amount: "100.00" },
  ],
  field_confidences: {
    invoice_number: { confidence: 0.96, reason: null, evidence: "INV-2026-0042" },
    invoice_date: { confidence: 0.94, reason: null, evidence: "2026-11-15" },
    supplier_name: { confidence: 0.95, reason: null, evidence: "ACME GmbH" },
    customer_name: { confidence: 0.91, reason: null, evidence: "Globex Ltd" },
    subtotal: { confidence: 0.94, reason: null, evidence: "100.00" },
    tax: { confidence: 0.93, reason: null, evidence: "19.00" },
    total: { confidence: 0.62, reason: "Low OCR contrast", evidence: "125.00" },
    currency: { confidence: 0.99, reason: null, evidence: "EUR" },
    line_items: { confidence: 0.92, reason: null, evidence: null },
  },
  is_manual_correction: false,
  corrected_by: null,
  raw_llm_prompt: "System prompt [REDACTED]",
  raw_llm_output: "{\"invoice_number\": \"INV-2026-0042\"}",
  created_at: "2026-12-04T00:01:00Z",
};

function renderAuthenticatedApp() {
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

function sseResponse(frames: string[]) {
  const encoder = new TextEncoder();
  const stream = new ReadableStream({
    start(controller) {
      for (const frame of frames) {
        controller.enqueue(encoder.encode(frame));
      }
      controller.close();
    },
  });
  return Promise.resolve(
    new Response(stream, {
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
    }),
  );
}

describe("Upload, Dashboard (SSE + Reprocess), and Split Detail Edit", () => {
  beforeEach(() => {
    clearStoredToken();
    vi.stubGlobal("URL", {
      createObjectURL: vi.fn(() => "blob:mock-preview-url"),
      revokeObjectURL: vi.fn(),
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    clearStoredToken();
  });

  it("validates multiple dropped/selected files locally and tracks XHR upload progress + duplicates", async () => {
    let xhrAttempt = 0;

    class MockXHR {
      status = 202;
      responseText = "";
      upload: { onprogress: ((e: ProgressEvent) => void) | null } = { onprogress: null };
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      onabort: (() => void) | null = null;
      open() {}
      setRequestHeader() {}
      getResponseHeader() {
        return null;
      }
      send() {
        xhrAttempt += 1;
        if (this.upload.onprogress) {
          this.upload.onprogress({
            lengthComputable: true,
            loaded: 60,
            total: 100,
          } as ProgressEvent);
        }
        if (xhrAttempt === 1) {
          this.status = 202;
          this.responseText = JSON.stringify({
            jobs: [
              {
                job_id: "celery-job-901",
                document: DOC_NEEDS_REVIEW,
                duplicate_of: ["00000000-0000-0000-0000-000000000000"],
              },
            ],
            total_uploaded: 1,
          });
        } else {
          this.status = 415;
          this.responseText = JSON.stringify({
            code: "unsupported_file_type",
            message: "bad magic bytes",
          });
        }
        if (this.onload) this.onload();
      }
    }

    vi.stubGlobal("XMLHttpRequest", MockXHR);

    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/v1/health")) return jsonResponse(V1_HEALTH_OK);
      if (url.endsWith("/api/v1/auth/me")) {
        return jsonResponse({ id: "u-1", username: "admin", is_active: true, created_at: "2026-12-04T00:00:00Z" });
      }
      if (url.includes("/api/v1/documents?")) {
        return jsonResponse({ items: [], total: 0, limit: 20, offset: 0 });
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
          settings: { max_upload_size_mb: 25 },
        });
      }
      return jsonResponse({});
    });

    renderAuthenticatedApp();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Upload" })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));

    const input = await screen.findByLabelText("Upload documents");
    const goodFile = new File(["%PDF-1.7"], "valid.pdf", { type: "application/pdf" });
    const emptyFile = new File([], "empty.pdf", { type: "application/pdf" });
    const badExt = new File(["MZ"], "malware.exe", { type: "application/octet-stream" });
    const spoofedPdf = new File(["MZ"], "spoofed.pdf", { type: "application/pdf" });

    fireEvent.change(input, {
      target: { files: [goodFile, emptyFile, badExt, spoofedPdf] },
    });

    await waitFor(() => {
      expect(screen.getByText(/Job ID: celery-job-901/i)).toBeInTheDocument();
    });
    expect(screen.getByRole("progressbar", { name: /valid\.pdf/i })).toHaveAttribute(
      "aria-valuenow",
      "100",
    );
    expect(screen.getByText(/Byte-identical to 1 earlier upload/i)).toBeInTheDocument();
    expect(screen.getByText(/empty_file: File is empty/i)).toBeInTheDocument();
    expect(screen.getByText(/unsupported_file_type: "\.exe" is not supported/i)).toBeInTheDocument();
    expect(screen.getByText(/unsupported_file_type: bad magic bytes/i)).toBeInTheDocument();
    // Invalid local files were rejected client-side; only the 2 valid extensions triggered XHR
    expect(xhrAttempt).toBe(2);
  });

  it("renders live SSE status on Dashboard, triggers Reprocess on failed job, and edits extraction in Split View via PATCH", async () => {
    let reprocessed = false;
    let patchPayload: Record<string, unknown> | null = null;
    let lastFilterUrl = "";

    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (url.endsWith("/api/v1/health")) return jsonResponse(V1_HEALTH_OK);
      if (url.endsWith("/api/v1/auth/me")) {
        return jsonResponse({ id: "u-1", username: "reviewer", is_active: true, created_at: "2026-12-04T00:00:00Z" });
      }
      if (url.includes("/api/v1/documents?")) {
        lastFilterUrl = url;
        if (url.includes("supplier=ACME")) {
          return jsonResponse({ items: [DOC_NEEDS_REVIEW], total: 1, limit: 20, offset: 0 });
        }
        return jsonResponse({
          items: [
            DOC_PROCESSING,
            reprocessed ? { ...DOC_FAILED, status: "queued", error_message: null } : DOC_FAILED,
            DOC_NEEDS_REVIEW,
          ],
          total: 3,
          limit: 20,
          offset: 0,
        });
      }
      if (url.endsWith(`/api/v1/documents/${PROC_DOC_ID}/events`)) {
        return sseResponse([
          `event: stage\ndata: ${JSON.stringify({ document_id: PROC_DOC_ID, history_id: "h-1", stage: "llm_extraction", status: "started", attempt: 1, duration_ms: null, error: null, details: {} })}\n\n`,
          `event: progress\ndata: ${JSON.stringify({ document_id: PROC_DOC_ID, status: "processing", progress_percent: 60, is_dead_letter: false, stages: [{ stage: "llm_extraction", status: "started" }] })}\n\n`,
        ]);
      }
      if (url.endsWith(`/api/v1/documents/${FAILED_DOC_ID}/reprocess`) && method === "POST") {
        reprocessed = true;
        return jsonResponse(
          { document: { ...DOC_FAILED, status: "queued", error_message: null }, job_id: "reproc-1" },
          202,
        );
      }
      if (url.endsWith(`/api/v1/documents/${DOC_ID}`) && method === "GET") {
        return jsonResponse({
          ...DOC_NEEDS_REVIEW,
          progress_percent: 100,
          is_dead_letter: false,
          stages: [],
        });
      }
      if (url.endsWith(`/api/v1/documents/${DOC_ID}/file`)) {
        return Promise.resolve(
          new Response(new Blob(["%PDF-1.7 fake"], { type: "application/pdf" }), {
            status: 200,
            headers: { "Content-Type": "application/pdf" },
          }),
        );
      }
      if (url.endsWith(`/api/v1/documents/${DOC_ID}/result`) && method === "GET") {
        return jsonResponse({
          document: DOC_NEEDS_REVIEW,
          extraction: EXTRACTION_V1,
          validation_issues: [
            {
              id: ISSUE_ID,
              document_id: DOC_ID,
              extraction_id: EXT_ID,
              rule_code: "TOTAL_MISMATCH",
              severity: "error",
              field: "total",
              message: "subtotal + tax != total (119.00 != 125.00)",
              resolved: false,
              created_at: "2026-12-04T00:01:00Z",
            },
          ],
          pages: [
            {
              page_number: 1,
              extraction_method: "digital",
              ocr_confidence: null,
              extracted_text: "INV-2026-0042 ACME GmbH Total 125.00 EUR",
            },
          ],
          total_pages: 1,
        });
      }
      if (url.endsWith(`/api/v1/documents/${DOC_ID}/result`) && method === "PATCH") {
        patchPayload = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        return jsonResponse({
          extraction: {
            ...EXTRACTION_V1,
            version: 2,
            total: "119.0000",
            is_manual_correction: true,
            corrected_by: "reviewer",
          },
          document_status: "completed",
          issues: [],
          corrected_by: "reviewer",
          corrected_at: "2026-12-04T00:05:00Z",
        });
      }
      return jsonResponse({});
    });

    renderAuthenticatedApp();

    // Dashboard loads real docs & SSE progress badge on processing doc
    await waitFor(() => {
      expect(screen.getByText("corrupted_scan.pdf")).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(screen.getByText(/60% · llm_extraction/)).toBeInTheDocument();
    });
    expect(screen.getByText("Showing 1–3 of 3")).toBeInTheDocument();

    // Reprocess button on failed job
    const reprocessButtons = screen.getAllByRole("button", { name: "Reprocess" });
    fireEvent.click(reprocessButtons[0]);
    await waitFor(() => {
      expect(screen.getByText(/Requeued corrupted_scan\.pdf \(job reproc-1\)/)).toBeInTheDocument();
    });

    // Supplier filter updates query string
    fireEvent.change(screen.getByLabelText("Supplier"), { target: { value: "ACME" } });
    await waitFor(() => {
      expect(lastFilterUrl).toContain("supplier=ACME");
      expect(screen.getByText("Showing 1–1 of 1")).toBeInTheDocument();
    });

    // Open Split Detail View
    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    await waitFor(() => {
      expect(screen.getByTitle("Original PDF preview: invoice_001.pdf")).toBeInTheDocument();
    });
    expect(screen.getByText("INV-2026-0042")).toBeInTheDocument();
    expect(screen.getAllByText("TOTAL_MISMATCH").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("Widget A")).toBeInTheDocument();

    // Inline Edit Mode -> PATCH /api/v1/documents/{id}/result -> Instant Revalidation Banner
    fireEvent.click(screen.getByRole("button", { name: "Edit Fields" }));
    fireEvent.change(screen.getByLabelText("Total"), { target: { value: "119.00" } });
    fireEvent.change(screen.getByLabelText("Correction Note (audit trail)"), {
      target: { value: "Fixed OCR digit 5->9" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save & Revalidate" }));

    await waitFor(() => {
      expect(patchPayload).not.toBeNull();
      expect(screen.getByText(/Saved manual correction v2 & revalidated/)).toBeInTheDocument();
    });
    expect(patchPayload?.["total"]).toBe("119.00");
    expect(patchPayload?.["correction_note"]).toBe("Fixed OCR digit 5->9");
    expect(screen.getByText(/Remaining validation issues:/)).toBeInTheDocument();
  });
});
