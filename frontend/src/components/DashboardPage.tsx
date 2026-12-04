import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { ApiError } from "../api/client";
import {
  deleteDocument,
  listDocuments,
  reprocessDocument,
  reprocessFailedDocuments,
} from "../api/documents";
import { subscribeDocumentEvents } from "../api/sse";
import type { DocumentResponse, DocumentStatus, SseProgressPayload } from "../api/types";
import { frontendConfig } from "../config";
import { Badge, DocumentStatusBadge } from "./StatusBadge";

const STATUS_FILTERS: Array<DocumentStatus | "all"> = [
  "all",
  "queued",
  "processing",
  "completed",
  "needs_review",
  "failed",
];

interface LiveRowProgress {
  status: DocumentStatus;
  progressPercent: number;
  currentStage: string | null;
}

interface DashboardPageProps {
  onOpenDocument: (documentId: string) => void;
  onOpenInspector: (documentId: string) => void;
  onGoToUpload: () => void;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function DashboardPage({
  onOpenDocument,
  onOpenInspector,
  onGoToUpload,
}: DashboardPageProps) {
  const queryClient = useQueryClient();
  const limit = frontendConfig.documentsPageSize;

  const [statusFilter, setStatusFilter] = useState<DocumentStatus | "all">("all");
  const [supplier, setSupplier] = useState("");
  const [invoiceNumber, setInvoiceNumber] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [minTotal, setMinTotal] = useState("");
  const [maxTotal, setMaxTotal] = useState("");
  const [offset, setOffset] = useState(0);
  const [liveProgress, setLiveProgress] = useState<Record<string, LiveRowProgress>>({});
  const [bannerMessage, setBannerMessage] = useState<string | null>(null);

  const rangeInvalid =
    (Boolean(dateFrom) && Boolean(dateTo) && dateFrom > dateTo) ||
    (Boolean(minTotal) &&
      Boolean(maxTotal) &&
      Number.isFinite(Number(minTotal)) &&
      Number.isFinite(Number(maxTotal)) &&
      Number(minTotal) > Number(maxTotal));

  const query = useQuery({
    queryKey: [
      "documents",
      statusFilter,
      supplier,
      invoiceNumber,
      dateFrom,
      dateTo,
      minTotal,
      maxTotal,
      limit,
      offset,
    ],
    queryFn: () =>
      listDocuments({
        status: statusFilter,
        supplier,
        invoiceNumber,
        dateFrom,
        dateTo,
        minTotal,
        maxTotal,
        limit,
        offset,
      }),
    enabled: !rangeInvalid,
    refetchInterval: (q) => {
      const items = q.state.data?.items ?? [];
      const hasActive = items.some((d) => d.status === "queued" || d.status === "processing");
      return hasActive ? frontendConfig.documentsPollIntervalMs : false;
    },
  });

  const items = query.data?.items ?? [];
  const total = query.data?.total ?? 0;

  // Bounded live SSE subscription for visible queued/processing documents (max 5 concurrent)
  const activeDocIds = useMemo(
    () =>
      items
        .filter((d) => d.status === "queued" || d.status === "processing")
        .slice(0, 5)
        .map((d) => d.id),
    [items],
  );
  const activeKey = activeDocIds.join(",");

  useEffect(() => {
    if (!activeKey) return;
    const ids = activeKey.split(",");
    const unsubs = ids.map((docId) =>
      subscribeDocumentEvents(docId, {
        onEvent: (entry) => {
          if (entry.event === "stage") {
            const stage = typeof entry.data.stage === "string" ? entry.data.stage : null;
            const stageStatus = typeof entry.data.status === "string" ? entry.data.status : "";
            setLiveProgress((prev) => ({
              ...prev,
              [docId]: {
                status: prev[docId]?.status ?? "processing",
                progressPercent: prev[docId]?.progressPercent ?? 20,
                currentStage: stage ? `${stage} (${stageStatus})` : prev[docId]?.currentStage ?? null,
              },
            }));
          } else if (entry.event === "progress") {
            const payload = entry.data as unknown as SseProgressPayload;
            const activeStage =
              payload.stages?.find((s) => s.status === "started" || s.status === "retrying")
                ?.stage ?? null;
            setLiveProgress((prev) => ({
              ...prev,
              [docId]: {
                status: payload.status,
                progressPercent: payload.progress_percent,
                currentStage: activeStage,
              },
            }));
          } else if (entry.event === "complete") {
            const finalStatus = entry.data.status as DocumentStatus;
            const pct =
              typeof entry.data.progress_percent === "number" ? entry.data.progress_percent : 100;
            setLiveProgress((prev) => ({
              ...prev,
              [docId]: {
                status: finalStatus,
                progressPercent: pct,
                currentStage: null,
              },
            }));
            void queryClient.invalidateQueries({ queryKey: ["documents"] });
            void queryClient.invalidateQueries({ queryKey: ["document-detail", docId] });
            void queryClient.invalidateQueries({ queryKey: ["document-result", docId] });
          }
        },
      }),
    );

    return () => {
      for (const unsub of unsubs) {
        unsub();
      }
    };
  }, [activeKey, queryClient]);

  const reprocessMutation = useMutation({
    mutationFn: (id: string) => reprocessDocument(id),
    onSuccess: (res) => {
      setBannerMessage(
        `Requeued ${res.document.original_filename} (job ${res.job_id}).`,
      );
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
      void queryClient.invalidateQueries({ queryKey: ["document-detail", res.document.id] });
    },
  });

  const reprocessFailedMutation = useMutation({
    mutationFn: () => reprocessFailedDocuments(),
    onSuccess: (res) => {
      setBannerMessage(`Requeued ${res.total_requeued} failed document(s).`);
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => deleteDocument(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
  });

  function resetFilters() {
    setStatusFilter("all");
    setSupplier("");
    setInvoiceNumber("");
    setDateFrom("");
    setDateTo("");
    setMinTotal("");
    setMaxTotal("");
    setOffset(0);
  }

  const mutationError =
    reprocessMutation.error || reprocessFailedMutation.error || deleteMutation.error;
  const mutationErrorText =
    mutationError instanceof ApiError
      ? `${mutationError.code}: ${mutationError.message}`
      : mutationError instanceof Error
        ? mutationError.message
        : null;

  return (
    <section className="space-y-5">
      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-4">
          <div>
            <h2 className="text-lg font-semibold text-white">Documents Dashboard</h2>
            <p className="mt-0.5 text-xs text-slate-400">
              Live SSE pipeline status, metadata &amp; amount filters, pagination, and one-click
              reprocessing for failed jobs.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => reprocessFailedMutation.mutate()}
              disabled={reprocessFailedMutation.isPending}
              className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs font-medium text-amber-200 hover:bg-amber-500/20 disabled:opacity-50"
            >
              {reprocessFailedMutation.isPending ? "Requeuing..." : "Reprocess Failed"}
            </button>
            <button
              type="button"
              onClick={() => void query.refetch()}
              disabled={query.isFetching}
              className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              {query.isFetching ? "Refreshing..." : "Refresh"}
            </button>
            <button
              type="button"
              onClick={onGoToUpload}
              className="rounded-lg bg-sky-500 px-3 py-1.5 text-xs font-semibold text-slate-950 hover:bg-sky-400"
            >
              + Upload
            </button>
          </div>
        </div>

        <div className="mt-4 space-y-3">
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Status filter">
            {STATUS_FILTERS.map((s) => (
              <button
                key={s}
                type="button"
                aria-pressed={statusFilter === s}
                onClick={() => {
                  setStatusFilter(s);
                  setOffset(0);
                }}
                className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
                  statusFilter === s
                    ? "bg-sky-500 text-slate-950"
                    : "bg-slate-950 text-slate-300 hover:bg-slate-800"
                }`}
              >
                {s}
              </button>
            ))}
          </div>

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-6">
            <div>
              <label htmlFor="filter-supplier" className="mb-1 block text-[11px] text-slate-400">
                Supplier
              </label>
              <input
                id="filter-supplier"
                type="text"
                placeholder="ACME..."
                value={supplier}
                onChange={(e) => {
                  setSupplier(e.target.value);
                  setOffset(0);
                }}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="filter-invoice" className="mb-1 block text-[11px] text-slate-400">
                Invoice #
              </label>
              <input
                id="filter-invoice"
                type="text"
                placeholder="INV-2026..."
                value={invoiceNumber}
                onChange={(e) => {
                  setInvoiceNumber(e.target.value);
                  setOffset(0);
                }}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="filter-date-from" className="mb-1 block text-[11px] text-slate-400">
                Date From
              </label>
              <input
                id="filter-date-from"
                type="date"
                value={dateFrom}
                onChange={(e) => {
                  setDateFrom(e.target.value);
                  setOffset(0);
                }}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="filter-date-to" className="mb-1 block text-[11px] text-slate-400">
                Date To
              </label>
              <input
                id="filter-date-to"
                type="date"
                value={dateTo}
                onChange={(e) => {
                  setDateTo(e.target.value);
                  setOffset(0);
                }}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="filter-min-total" className="mb-1 block text-[11px] text-slate-400">
                Min Total
              </label>
              <input
                id="filter-min-total"
                type="number"
                step="0.01"
                placeholder="0.00"
                value={minTotal}
                onChange={(e) => {
                  setMinTotal(e.target.value);
                  setOffset(0);
                }}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
              />
            </div>

            <div className="flex items-end gap-2">
              <div className="flex-1">
                <label htmlFor="filter-max-total" className="mb-1 block text-[11px] text-slate-400">
                  Max Total
                </label>
                <input
                  id="filter-max-total"
                  type="number"
                  step="0.01"
                  placeholder="9999.00"
                  value={maxTotal}
                  onChange={(e) => {
                    setMaxTotal(e.target.value);
                    setOffset(0);
                  }}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                />
              </div>
              <button
                type="button"
                onClick={resetFilters}
                className="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-300 hover:bg-slate-700"
              >
                Reset
              </button>
            </div>
          </div>
        </div>

        {rangeInvalid && (
          <div
            role="alert"
            className="mt-3 rounded-lg border border-amber-500/30 bg-amber-950/30 px-3 py-2 text-xs text-amber-200"
          >
            Invalid filter range: ensure Date From &le; Date To and Min Total &le; Max Total.
          </div>
        )}

        {bannerMessage && (
          <div className="mt-3 flex items-center justify-between rounded-lg border border-emerald-500/30 bg-emerald-950/30 px-3 py-2 text-xs text-emerald-200">
            <span>{bannerMessage}</span>
            <button
              type="button"
              onClick={() => setBannerMessage(null)}
              className="text-emerald-300 underline"
            >
              Dismiss
            </button>
          </div>
        )}

        {mutationErrorText && (
          <div
            role="alert"
            className="mt-3 rounded-lg border border-rose-500/30 bg-rose-950/40 px-3 py-2 text-xs text-rose-200"
          >
            {mutationErrorText}
          </div>
        )}
      </div>

      <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900/70">
        {query.isLoading && (
          <p className="py-12 text-center text-xs text-slate-400">Loading documents...</p>
        )}

        {query.isError && (
          <div role="alert" className="m-4 rounded-lg border border-rose-500/30 bg-rose-950/40 p-4 text-xs text-rose-200">
            <p>{query.error instanceof Error ? query.error.message : "Failed to load documents"}</p>
            <button
              type="button"
              onClick={() => void query.refetch()}
              className="mt-2 rounded border border-rose-500/40 px-2.5 py-1 text-xs text-rose-100 hover:bg-rose-900/40"
            >
              Retry
            </button>
          </div>
        )}

        {!query.isLoading && !query.isError && items.length === 0 && (
          <div className="py-12 text-center text-xs text-slate-400">
            <p>No documents match the current filters.</p>
            <button
              type="button"
              onClick={onGoToUpload}
              className="mt-3 rounded-lg bg-sky-500 px-3 py-1.5 font-semibold text-slate-950 hover:bg-sky-400"
            >
              Upload Documents
            </button>
          </div>
        )}

        {!query.isLoading && !query.isError && items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-800 bg-slate-950/70 text-[11px] uppercase tracking-wider text-slate-400">
                <tr>
                  <th className="px-4 py-3">Document</th>
                  <th className="px-4 py-3">Pages</th>
                  <th className="px-4 py-3">Status (Live)</th>
                  <th className="px-4 py-3">Created</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80">
                {items.map((doc: DocumentResponse) => {
                  const live = liveProgress[doc.id];
                  const effectiveStatus = live?.status ?? doc.status;
                  const canReprocess =
                    effectiveStatus === "failed" ||
                    effectiveStatus === "completed" ||
                    effectiveStatus === "needs_review";
                  return (
                    <tr key={doc.id} className="transition hover:bg-slate-800/40">
                      <td className="px-4 py-3">
                        <button
                          type="button"
                          onClick={() => onOpenDocument(doc.id)}
                          className="text-left font-medium text-white hover:text-sky-300"
                        >
                          {doc.original_filename}
                        </button>
                        <p className="mt-0.5 text-[11px] text-slate-400">
                          {doc.mime_type} · {formatBytes(doc.size_bytes)}
                        </p>
                        {doc.error_message && (
                          <p className="mt-1 max-w-md truncate text-[11px] text-rose-300" title={doc.error_message}>
                            {doc.error_message}
                          </p>
                        )}
                      </td>

                      <td className="px-4 py-3 font-mono text-slate-300">
                        {doc.page_count ?? "—"}
                      </td>

                      <td className="px-4 py-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <DocumentStatusBadge status={effectiveStatus} />
                          {live &&
                            (effectiveStatus === "queued" || effectiveStatus === "processing") && (
                              <Badge
                                tone="sky"
                                label={`${live.progressPercent}%${live.currentStage ? ` · ${live.currentStage}` : ""}`}
                              />
                            )}
                        </div>
                      </td>

                      <td className="px-4 py-3 text-slate-400">
                        {new Date(doc.created_at).toLocaleString()}
                      </td>

                      <td className="px-4 py-3">
                        <div className="flex flex-wrap items-center justify-end gap-2">
                          <button
                            type="button"
                            onClick={() => onOpenDocument(doc.id)}
                            className="rounded border border-sky-500/40 bg-sky-500/15 px-2.5 py-1 text-xs font-medium text-sky-300 hover:bg-sky-500/25"
                          >
                            Open
                          </button>
                          {effectiveStatus === "failed" ? (
                            <button
                              type="button"
                              onClick={() => reprocessMutation.mutate(doc.id)}
                              disabled={reprocessMutation.isPending}
                              className="rounded bg-amber-500 px-2.5 py-1 text-xs font-semibold text-slate-950 hover:bg-amber-400 disabled:opacity-50"
                            >
                              Reprocess
                            </button>
                          ) : (
                            canReprocess && (
                              <button
                                type="button"
                                onClick={() => reprocessMutation.mutate(doc.id)}
                                disabled={reprocessMutation.isPending}
                                className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs text-slate-200 hover:bg-slate-700 disabled:opacity-50"
                              >
                                Reprocess
                              </button>
                            )
                          )}
                          <button
                            type="button"
                            onClick={() => onOpenInspector(doc.id)}
                            className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-300 hover:bg-slate-800"
                          >
                            Inspect
                          </button>
                          <button
                            type="button"
                            onClick={() => deleteMutation.mutate(doc.id)}
                            disabled={deleteMutation.isPending}
                            className="rounded border border-rose-900/60 bg-rose-950/30 px-2 py-1 text-xs text-rose-300 hover:bg-rose-900/40 disabled:opacity-50"
                          >
                            Delete
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 px-4 py-3 text-xs text-slate-400">
          <button
            type="button"
            disabled={offset === 0}
            onClick={() => setOffset((prev) => Math.max(0, prev - limit))}
            className="rounded border border-slate-700 px-3 py-1 text-slate-200 disabled:opacity-40"
          >
            Previous
          </button>
          <span>
            {total === 0
              ? "0 results"
              : `Showing ${offset + 1}–${Math.min(offset + items.length, total)} of ${total}`}
          </span>
          <button
            type="button"
            disabled={offset + items.length >= total}
            onClick={() => setOffset((prev) => prev + limit)}
            className="rounded border border-slate-700 px-3 py-1 text-slate-200 disabled:opacity-40"
          >
            Next
          </button>
        </div>
      </div>
    </section>
  );
}
