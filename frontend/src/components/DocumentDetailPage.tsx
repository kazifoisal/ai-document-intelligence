import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError } from "../api/client";
import {
  deleteDocument,
  getDocumentDetail,
  getDocumentResult,
  patchDocumentResult,
  reprocessDocument,
} from "../api/documents";
import { subscribeDocumentEvents } from "../api/sse";
import {
  EXTRACTED_FIELDS,
  type DocumentResultResponse,
  type ExtractionDetailResponse,
  type FieldConfidence,
  type LineItem,
  type PatchExtractionRequest,
  type PatchResultResponse,
  type SseProgressPayload,
  type ValidationIssueResponse,
} from "../api/types";
import { frontendConfig } from "../config";
import { FilePreviewPane } from "./FilePreviewPane";
import { Badge, DocumentStatusBadge, SeverityBadge } from "./StatusBadge";

type ScalarFieldKey =
  | "invoice_number"
  | "invoice_date"
  | "supplier_name"
  | "customer_name"
  | "subtotal"
  | "tax"
  | "total"
  | "currency";

const SCALAR_FIELDS: Array<{ key: ScalarFieldKey; label: string; placeholder?: string }> = [
  { key: "invoice_number", label: "Invoice Number", placeholder: "INV-2026-0001" },
  { key: "invoice_date", label: "Invoice Date", placeholder: "YYYY-MM-DD" },
  { key: "supplier_name", label: "Supplier Name" },
  { key: "customer_name", label: "Customer Name" },
  { key: "subtotal", label: "Subtotal", placeholder: "100.00" },
  { key: "tax", label: "Tax", placeholder: "19.00" },
  { key: "total", label: "Total", placeholder: "119.00" },
  { key: "currency", label: "Currency (ISO 4217)", placeholder: "EUR" },
];

interface DraftState {
  scalars: Record<ScalarFieldKey, string>;
  lineItems: Array<{ description: string; quantity: string; unit_price: string; amount: string }>;
  correctionNote: string;
}

function buildDraft(ext: ExtractionDetailResponse): DraftState {
  return {
    scalars: {
      invoice_number: ext.invoice_number ?? "",
      invoice_date: ext.invoice_date ?? "",
      supplier_name: ext.supplier_name ?? "",
      customer_name: ext.customer_name ?? "",
      subtotal: ext.subtotal ?? "",
      tax: ext.tax ?? "",
      total: ext.total ?? "",
      currency: ext.currency ?? "",
    },
    lineItems: ext.line_items.map((item) => ({
      description: item.description ?? "",
      quantity: item.quantity ?? "",
      unit_price: item.unit_price ?? "",
      amount: item.amount ?? "",
    })),
    correctionNote: "",
  };
}

function confidenceTone(conf: number | undefined): "emerald" | "amber" | "rose" | "slate" {
  if (conf === undefined) return "slate";
  if (conf >= 0.85) return "emerald";
  if (conf >= 0.7) return "amber";
  return "rose";
}

function normalizeFieldKey(fieldName: string | null): string | null {
  if (!fieldName) return null;
  const trimmed = fieldName.trim().toLowerCase();
  if (trimmed.startsWith("line_items")) return "line_items";
  return trimmed;
}

interface DocumentDetailPageProps {
  documentId: string;
  onBack: () => void;
  onDeleted: () => void;
  onOpenInspector: (documentId: string) => void;
}

export function DocumentDetailPage({
  documentId,
  onBack,
  onDeleted,
  onOpenInspector,
}: DocumentDetailPageProps) {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<DraftState | null>(null);
  const [highlightedField, setHighlightedField] = useState<string | null>(null);
  const [revalidationBanner, setRevalidationBanner] = useState<PatchResultResponse | null>(null);
  const [liveProgress, setLiveProgress] = useState<SseProgressPayload | null>(null);
  const fieldRefs = useRef<Record<string, HTMLDivElement | null>>({});

  useEffect(() => {
    setEditing(false);
    setDraft(null);
    setHighlightedField(null);
    setRevalidationBanner(null);
    setLiveProgress(null);
  }, [documentId]);

  const detailQuery = useQuery({
    queryKey: ["document-detail", documentId],
    queryFn: () => getDocumentDetail(documentId),
    refetchInterval: (q) => {
      const s = q.state.data?.status;
      return s === "queued" || s === "processing" ? frontendConfig.documentsPollIntervalMs : false;
    },
  });

  const resultQuery = useQuery({
    queryKey: ["document-result", documentId],
    queryFn: () => getDocumentResult(documentId),
    refetchInterval: () => {
      const s = detailQuery.data?.status;
      return s === "queued" || s === "processing" ? frontendConfig.documentsPollIntervalMs : false;
    },
  });

  const activeStatus = liveProgress?.status ?? detailQuery.data?.status;

  useEffect(() => {
    if (activeStatus !== "queued" && activeStatus !== "processing") return;
    const unsub = subscribeDocumentEvents(documentId, {
      onEvent: (entry) => {
        if (entry.event === "progress") {
          setLiveProgress(entry.data as unknown as SseProgressPayload);
        } else if (entry.event === "complete") {
          void queryClient.invalidateQueries({ queryKey: ["document-detail", documentId] });
          void queryClient.invalidateQueries({ queryKey: ["document-result", documentId] });
          void queryClient.invalidateQueries({ queryKey: ["documents"] });
        }
      },
    });
    return unsub;
  }, [activeStatus, documentId, queryClient]);

  const patchMutation = useMutation({
    mutationFn: (payload: PatchExtractionRequest) => patchDocumentResult(documentId, payload),
    onSuccess: (res) => {
      setEditing(false);
      setDraft(null);
      setRevalidationBanner(res);
      queryClient.setQueryData<DocumentResultResponse>(
        ["document-result", documentId],
        (prev) => {
          if (!prev) return prev;
          return {
            ...prev,
            document: { ...prev.document, status: res.document_status },
            extraction: {
              ...res.extraction,
              raw_llm_prompt: prev.extraction?.raw_llm_prompt ?? null,
              raw_llm_output: prev.extraction?.raw_llm_output ?? null,
            },
            validation_issues: res.issues,
          };
        },
      );
      void queryClient.invalidateQueries({ queryKey: ["document-detail", documentId] });
      void queryClient.invalidateQueries({ queryKey: ["document-history", documentId] });
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
  });

  const reprocessMutation = useMutation({
    mutationFn: () => reprocessDocument(documentId),
    onSuccess: () => {
      setRevalidationBanner(null);
      setLiveProgress(null);
      void queryClient.invalidateQueries({ queryKey: ["document-detail", documentId] });
      void queryClient.invalidateQueries({ queryKey: ["document-result", documentId] });
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: () => deleteDocument(documentId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
      onDeleted();
    },
  });

  if (detailQuery.isLoading && !detailQuery.data) {
    return (
      <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-8 text-center text-xs text-slate-400">
        Loading document details...
      </section>
    );
  }

  if (detailQuery.isError || !detailQuery.data) {
    return (
      <section role="alert" className="space-y-3 rounded-xl border border-rose-500/30 bg-rose-950/30 p-6 text-xs text-rose-200">
        <p>{detailQuery.error instanceof Error ? detailQuery.error.message : "Document not found"}</p>
        <button
          type="button"
          onClick={onBack}
          className="rounded border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-200"
        >
          Back to Dashboard
        </button>
      </section>
    );
  }

  const doc = detailQuery.data;
  const result = resultQuery.data;
  const extraction = result?.extraction ?? null;
  const issues = result?.validation_issues ?? [];
  const unresolvedIssues = issues.filter((i) => !i.resolved);

  const issuesByField = new Map<string, ValidationIssueResponse[]>();
  const unlinkedIssues: ValidationIssueResponse[] = [];
  for (const issue of issues) {
    const key = normalizeFieldKey(issue.field);
    if (key && EXTRACTED_FIELDS.includes(key as (typeof EXTRACTED_FIELDS)[number])) {
      const arr = issuesByField.get(key) ?? [];
      arr.push(issue);
      issuesByField.set(key, arr);
    } else {
      unlinkedIssues.push(issue);
    }
  }

  const currentStatus = liveProgress?.status ?? result?.document.status ?? doc.status;
  const progressPercent = liveProgress?.progress_percent ?? doc.progress_percent;
  const canEdit =
    Boolean(extraction) && (currentStatus === "completed" || currentStatus === "needs_review");
  const canReprocess =
    currentStatus === "failed" ||
    currentStatus === "completed" ||
    currentStatus === "needs_review";

  function jumpToField(fieldKey: string | null) {
    const normalized = normalizeFieldKey(fieldKey);
    if (!normalized) return;
    setHighlightedField(normalized);
    const el = fieldRefs.current[normalized];
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }

  function startEdit() {
    if (!extraction) return;
    setDraft(buildDraft(extraction));
    patchMutation.reset();
    setEditing(true);
  }

  function handleSave(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draft) return;

    const cleanOrNull = (v: string): string | null => {
      const trimmed = v.trim();
      return trimmed.length > 0 ? trimmed : null;
    };

    const lineItems: LineItem[] = draft.lineItems
      .filter(
        (r) =>
          r.description.trim() ||
          r.quantity.trim() ||
          r.unit_price.trim() ||
          r.amount.trim(),
      )
      .map((r) => ({
        description: cleanOrNull(r.description),
        quantity: cleanOrNull(r.quantity),
        unit_price: cleanOrNull(r.unit_price),
        amount: cleanOrNull(r.amount),
      }));

    const fieldConfidences: Record<string, FieldConfidence> = {};
    for (const key of EXTRACTED_FIELDS) {
      const isEmpty =
        key === "line_items"
          ? lineItems.length === 0
          : cleanOrNull(draft.scalars[key]) === null;
      fieldConfidences[key] = {
        confidence: isEmpty ? 0.0 : 1.0,
        reason: isEmpty ? "cleared during manual review" : "verified during manual review",
      };
    }

    const payload: PatchExtractionRequest = {
      invoice_number: cleanOrNull(draft.scalars.invoice_number),
      invoice_date: cleanOrNull(draft.scalars.invoice_date),
      supplier_name: cleanOrNull(draft.scalars.supplier_name),
      customer_name: cleanOrNull(draft.scalars.customer_name),
      subtotal: cleanOrNull(draft.scalars.subtotal),
      tax: cleanOrNull(draft.scalars.tax),
      total: cleanOrNull(draft.scalars.total),
      currency: cleanOrNull(draft.scalars.currency),
      line_items: lineItems,
      field_confidences: fieldConfidences,
      correction_note: cleanOrNull(draft.correctionNote),
    };

    patchMutation.mutate(payload);
  }

  const patchErrorText =
    patchMutation.error instanceof ApiError
      ? `${patchMutation.error.code}: ${patchMutation.error.message}`
      : patchMutation.error instanceof Error
        ? patchMutation.error.message
        : null;

  return (
    <section className="space-y-5">
      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 space-y-1.5">
            <button
              type="button"
              onClick={onBack}
              className="text-xs font-medium text-sky-400 hover:text-sky-300"
            >
              &larr; Back to Dashboard
            </button>
            <div className="flex flex-wrap items-center gap-2.5">
              <h2 className="truncate text-xl font-semibold text-white">
                {doc.original_filename}
              </h2>
              <DocumentStatusBadge status={currentStatus} />
              {doc.is_dead_letter && <Badge tone="rose" label="DEAD LETTER" />}
            </div>
            <p className="font-mono text-[11px] text-slate-400">
              {doc.id} · {doc.mime_type} · {doc.size_bytes} B · sha256:{doc.sha256.slice(0, 12)}
              {doc.page_count !== null ? ` · ${doc.page_count} page(s)` : ""}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {canEdit && !editing && (
              <button
                type="button"
                onClick={startEdit}
                className="rounded-lg bg-sky-500 px-3 py-1.5 text-xs font-semibold text-slate-950 hover:bg-sky-400"
              >
                Edit Fields
              </button>
            )}
            {canReprocess && (
              <button
                type="button"
                onClick={() => reprocessMutation.mutate()}
                disabled={reprocessMutation.isPending}
                className={
                  currentStatus === "failed"
                    ? "rounded-lg bg-amber-500 px-3 py-1.5 text-xs font-semibold text-slate-950 hover:bg-amber-400 disabled:opacity-50"
                    : "rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
                }
              >
                {reprocessMutation.isPending ? "Reprocessing..." : "Reprocess"}
              </button>
            )}
            <button
              type="button"
              onClick={() => onOpenInspector(doc.id)}
              className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
            >
              Inspector
            </button>
            <button
              type="button"
              onClick={() => deleteMutation.mutate()}
              disabled={deleteMutation.isPending}
              className="rounded-lg border border-rose-800/70 bg-rose-950/40 px-3 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-900/40 disabled:opacity-50"
            >
              Delete
            </button>
          </div>
        </div>

        {(currentStatus === "queued" || currentStatus === "processing") && (
          <div className="mt-4 space-y-1.5">
            <div className="flex items-center justify-between text-xs text-sky-300">
              <span>Pipeline processing live...</span>
              <span className="font-mono">{progressPercent}%</span>
            </div>
            <div
              role="progressbar"
              aria-label="Document processing progress"
              aria-valuenow={progressPercent}
              aria-valuemin={0}
              aria-valuemax={100}
              className="h-2 w-full overflow-hidden rounded-full bg-slate-800"
            >
              <div
                className="h-full bg-sky-400 transition-all duration-300"
                style={{ width: `${progressPercent}%` }}
              />
            </div>
          </div>
        )}

        {doc.error_message && (
          <div role="alert" className="mt-4 rounded-lg border border-rose-500/30 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
            <strong>Failure reason:</strong> {doc.error_message}
          </div>
        )}
      </div>

      <div className="grid gap-6 lg:grid-cols-12">
        <div className="lg:col-span-5">
          <FilePreviewPane document={result?.document ?? doc} pages={result?.pages ?? []} />
        </div>

        <div className="space-y-4 lg:col-span-7">
          {revalidationBanner && (
            <div
              role="status"
              className="rounded-xl border border-emerald-500/40 bg-emerald-950/30 p-4 text-xs text-emerald-100"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="font-semibold">
                  Saved manual correction v{revalidationBanner.extraction.version} &amp; revalidated
                </p>
                <DocumentStatusBadge status={revalidationBanner.document_status} />
              </div>
              <p className="mt-1 text-emerald-200/80">
                Corrected by <strong>{revalidationBanner.corrected_by}</strong> · Remaining
                validation issues:{" "}
                <strong>{(revalidationBanner.issues ?? []).filter((i) => !i.resolved).length}</strong> open
                ({(revalidationBanner.issues ?? []).length} total).
              </p>
            </div>
          )}

          {resultQuery.isLoading && !result && (
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-6 text-xs text-slate-400">
              Loading extracted fields and validation results...
            </div>
          )}

          {resultQuery.isError && (
            <div role="alert" className="rounded-xl border border-rose-500/30 bg-rose-950/30 p-4 text-xs text-rose-200">
              {resultQuery.error instanceof Error
                ? resultQuery.error.message
                : "Failed to load extraction results"}
            </div>
          )}

          {issues.length > 0 && (
            <div className="rounded-xl border border-amber-500/30 bg-amber-950/20 p-4">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-amber-200">
                  Validation Summary ({unresolvedIssues.length} open / {issues.length} total)
                </h3>
              </div>
              <ul className="space-y-1.5 text-xs">
                {issues.map((issue) => (
                  <li
                    key={issue.id}
                    className={`flex flex-wrap items-center justify-between gap-2 rounded bg-slate-950/70 px-2.5 py-1.5 ${
                      issue.resolved ? "opacity-60" : ""
                    }`}
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <SeverityBadge severity={issue.severity} />
                      <code className="font-semibold text-white">{issue.rule_code}</code>
                      <span className="text-slate-300">{issue.message}</span>
                    </div>
                    {issue.field && (
                      <button
                        type="button"
                        onClick={() => jumpToField(issue.field)}
                        className="rounded border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 font-mono text-[11px] text-amber-200 hover:bg-amber-500/20"
                      >
                        Field: {issue.field}
                      </button>
                    )}
                  </li>
                ))}
              </ul>
              {unlinkedIssues.length > 0 && (
                <p className="mt-2 text-[11px] text-slate-400">
                  Document-level issues are also shown in Developer / Inspector &rarr; Validation
                  Issues.
                </p>
              )}
            </div>
          )}

          {!resultQuery.isLoading && !extraction && (
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-6 text-xs text-slate-400">
              No structured extraction is stored for this document yet.
            </div>
          )}

          {extraction && !editing && (
            <div className="space-y-4 rounded-xl border border-slate-800 bg-slate-900/70 p-5">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3 text-xs text-slate-400">
                <span>
                  Extraction <strong className="text-white">v{extraction.version}</strong> ·{" "}
                  {extraction.is_manual_correction
                    ? `Manual correction (${extraction.corrected_by ?? "reviewer"})`
                    : "LLM Extraction"}
                </span>
                <span>{new Date(extraction.created_at).toLocaleString()}</span>
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                {SCALAR_FIELDS.map(({ key, label }) => {
                  const rawVal = extraction[key];
                  const fc = extraction.field_confidences[key];
                  const confVal = fc?.confidence ?? 0;
                  const confPct = fc ? `${Math.round(confVal * 100)}%` : "n/a";
                  const fieldIssues = issuesByField.get(key) ?? [];
                  const hasOpenIssue = fieldIssues.some((i) => !i.resolved);
                  const isHighlighted = highlightedField === key;

                  return (
                    <div
                      key={key}
                      ref={(el) => {
                        fieldRefs.current[key] = el;
                      }}
                      className={`rounded-lg border p-3 transition ${
                        isHighlighted
                          ? "border-sky-400 bg-sky-950/30 ring-1 ring-sky-400"
                          : hasOpenIssue
                            ? "border-rose-500/40 bg-rose-950/15"
                            : "border-slate-800 bg-slate-950/60"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-medium text-slate-300">{label}</span>
                        <Badge tone={confidenceTone(fc?.confidence)} label={`conf ${confPct}`} />
                      </div>

                      {fc && (
                        <div className="mt-1.5 h-1 w-full overflow-hidden rounded-full bg-slate-800">
                          <div
                            className={`h-full ${
                              confVal >= 0.85
                                ? "bg-emerald-400"
                                : confVal >= 0.7
                                  ? "bg-amber-400"
                                  : "bg-rose-400"
                            }`}
                            style={{ width: `${Math.round(confVal * 100)}%` }}
                          />
                        </div>
                      )}

                      <p className="mt-2 font-mono text-sm text-white">
                        {rawVal !== null ? (
                          rawVal
                        ) : (
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 text-xs text-amber-300">
                            null
                          </span>
                        )}
                      </p>

                      {fc?.evidence && (
                        <p className="mt-1 truncate text-[11px] text-slate-400" title={fc.evidence}>
                          Evidence: &ldquo;{fc.evidence}&rdquo;
                        </p>
                      )}
                      {fc?.reason && (
                        <p className="mt-0.5 text-[11px] text-slate-500">Reason: {fc.reason}</p>
                      )}

                      {fieldIssues.map((issue) => (
                        <div
                          key={issue.id}
                          className="mt-2 flex flex-wrap items-center gap-1.5 rounded border border-rose-500/30 bg-rose-950/40 px-2 py-1 text-[11px] text-rose-200"
                        >
                          <SeverityBadge severity={issue.severity} />
                          <code className="font-semibold">{issue.rule_code}</code>
                          <span>{issue.message}</span>
                        </div>
                      ))}
                    </div>
                  );
                })}
              </div>

              <div
                ref={(el) => {
                  fieldRefs.current.line_items = el;
                }}
                className={`rounded-lg border p-4 ${
                  highlightedField === "line_items"
                    ? "border-sky-400 bg-sky-950/30"
                    : (issuesByField.get("line_items")?.some((i) => !i.resolved) ?? false)
                      ? "border-rose-500/40 bg-rose-950/15"
                      : "border-slate-800 bg-slate-950/60"
                }`}
              >
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-xs font-semibold text-slate-200">
                    Line Items ({extraction.line_items.length})
                  </span>
                  <Badge
                    tone={confidenceTone(extraction.field_confidences.line_items?.confidence)}
                    label={`conf ${Math.round((extraction.field_confidences.line_items?.confidence ?? 0) * 100)}%`}
                  />
                </div>

                {(issuesByField.get("line_items") ?? []).map((issue) => (
                  <div
                    key={issue.id}
                    className="mb-2 flex flex-wrap items-center gap-1.5 rounded border border-rose-500/30 bg-rose-950/40 px-2 py-1 text-[11px] text-rose-200"
                  >
                    <SeverityBadge severity={issue.severity} />
                    <code className="font-semibold">{issue.rule_code}</code>
                    <span>{issue.message}</span>
                  </div>
                ))}

                {extraction.line_items.length === 0 ? (
                  <p className="text-xs text-slate-400">No line items extracted.</p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-slate-800 text-slate-400">
                        <tr>
                          <th className="py-1.5 pr-3">Description</th>
                          <th className="py-1.5 pr-3">Qty</th>
                          <th className="py-1.5 pr-3">Unit Price</th>
                          <th className="py-1.5">Amount</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60 font-mono text-slate-200">
                        {extraction.line_items.map((item, idx) => (
                          <tr key={idx}>
                            <td className="py-1.5 pr-3 font-sans">{item.description ?? "—"}</td>
                            <td className="py-1.5 pr-3">{item.quantity ?? "—"}</td>
                            <td className="py-1.5 pr-3">{item.unit_price ?? "—"}</td>
                            <td className="py-1.5">{item.amount ?? "—"}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </div>
          )}

          {editing && draft && (
            <form
              onSubmit={handleSave}
              className="space-y-4 rounded-xl border border-sky-500/40 bg-slate-900/80 p-5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                <div>
                  <h3 className="text-sm font-semibold text-white">
                    Inline Correction Mode (PATCH /api/v1/documents/{doc.id.slice(0, 8)}&hellip;/result)
                  </h3>
                  <p className="text-[11px] text-slate-400">
                    Leave a field blank to record null. Saving creates a new extraction version and
                    runs full validation immediately.
                  </p>
                </div>
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                {SCALAR_FIELDS.map(({ key, label, placeholder }) => (
                  <div key={key}>
                    <label
                      htmlFor={`edit-${key}`}
                      className="mb-1 block text-xs font-medium text-slate-300"
                    >
                      {label}
                    </label>
                    <input
                      id={`edit-${key}`}
                      type="text"
                      placeholder={placeholder}
                      value={draft.scalars[key]}
                      onChange={(e) => {
                        const val = e.target.value;
                        setDraft((prev) =>
                          prev
                            ? { ...prev, scalars: { ...prev.scalars, [key]: val } }
                            : prev,
                        );
                      }}
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-white placeholder-slate-600 focus:border-sky-500 focus:outline-none"
                    />
                  </div>
                ))}
              </div>

              <div className="space-y-2 rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-slate-200">
                    Line Items ({draft.lineItems.length})
                  </span>
                  <button
                    type="button"
                    onClick={() =>
                      setDraft((prev) =>
                        prev
                          ? {
                              ...prev,
                              lineItems: [
                                ...prev.lineItems,
                                { description: "", quantity: "", unit_price: "", amount: "" },
                              ],
                            }
                          : prev,
                      )
                    }
                    className="rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] text-sky-300 hover:bg-slate-700"
                  >
                    + Add Line Item
                  </button>
                </div>

                {draft.lineItems.map((row, idx) => (
                  <div key={idx} className="grid gap-2 sm:grid-cols-12">
                    <input
                      aria-label={`Line item ${idx + 1} description`}
                      placeholder="Description"
                      value={row.description}
                      onChange={(e) => {
                        const val = e.target.value;
                        setDraft((prev) =>
                          prev
                            ? {
                                ...prev,
                                lineItems: prev.lineItems.map((item, i) =>
                                  i === idx ? { ...item, description: val } : item,
                                ),
                              }
                            : prev,
                        );
                      }}
                      className="sm:col-span-5 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white"
                    />
                    <input
                      aria-label={`Line item ${idx + 1} quantity`}
                      placeholder="Qty"
                      value={row.quantity}
                      onChange={(e) => {
                        const val = e.target.value;
                        setDraft((prev) =>
                          prev
                            ? {
                                ...prev,
                                lineItems: prev.lineItems.map((item, i) =>
                                  i === idx ? { ...item, quantity: val } : item,
                                ),
                              }
                            : prev,
                        );
                      }}
                      className="sm:col-span-2 rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-xs text-white"
                    />
                    <input
                      aria-label={`Line item ${idx + 1} unit price`}
                      placeholder="Unit Price"
                      value={row.unit_price}
                      onChange={(e) => {
                        const val = e.target.value;
                        setDraft((prev) =>
                          prev
                            ? {
                                ...prev,
                                lineItems: prev.lineItems.map((item, i) =>
                                  i === idx ? { ...item, unit_price: val } : item,
                                ),
                              }
                            : prev,
                        );
                      }}
                      className="sm:col-span-2 rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-xs text-white"
                    />
                    <input
                      aria-label={`Line item ${idx + 1} amount`}
                      placeholder="Amount"
                      value={row.amount}
                      onChange={(e) => {
                        const val = e.target.value;
                        setDraft((prev) =>
                          prev
                            ? {
                                ...prev,
                                lineItems: prev.lineItems.map((item, i) =>
                                  i === idx ? { ...item, amount: val } : item,
                                ),
                              }
                            : prev,
                        );
                      }}
                      className="sm:col-span-2 rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-xs text-white"
                    />
                    <button
                      type="button"
                      aria-label={`Remove line item ${idx + 1}`}
                      onClick={() =>
                        setDraft((prev) =>
                          prev
                            ? {
                                ...prev,
                                lineItems: prev.lineItems.filter((_, i) => i !== idx),
                              }
                            : prev,
                        )
                      }
                      className="sm:col-span-1 rounded border border-rose-800/60 bg-rose-950/40 px-2 py-1 text-xs text-rose-300"
                    >
                      &times;
                    </button>
                  </div>
                ))}
              </div>

              <div>
                <label
                  htmlFor="edit-correction-note"
                  className="mb-1 block text-xs font-medium text-slate-300"
                >
                  Correction Note (audit trail)
                </label>
                <input
                  id="edit-correction-note"
                  type="text"
                  placeholder="Verified against signed PDF page 1"
                  value={draft.correctionNote}
                  onChange={(e) =>
                    setDraft((prev) =>
                      prev ? { ...prev, correctionNote: e.target.value } : prev,
                    )
                  }
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white placeholder-slate-600 focus:border-sky-500 focus:outline-none"
                />
              </div>

              {patchErrorText && (
                <div role="alert" className="rounded-lg border border-rose-500/30 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
                  {patchErrorText}
                </div>
              )}

              <div className="flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setEditing(false);
                    setDraft(null);
                  }}
                  className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-700"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={patchMutation.isPending}
                  className="rounded-lg bg-emerald-500 px-4 py-1.5 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
                >
                  {patchMutation.isPending ? "Saving & Revalidating..." : "Save & Revalidate"}
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    </section>
  );
}
