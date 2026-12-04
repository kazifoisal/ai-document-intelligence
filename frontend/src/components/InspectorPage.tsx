import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { getDocumentResult, listDocuments, listHistory } from "../api/documents";
import { fetchHealth } from "../api/health";
import { subscribeDocumentEvents } from "../api/sse";
import { fetchMetrics, fetchQueueStats, fetchRuntimeConfig } from "../api/system";
import type { SseLogEntry } from "../api/types";
import { frontendConfig } from "../config";
import {
  Badge,
  HealthStatusBadge,
  MethodBadge,
  SeverityBadge,
  StageStatusBadge,
} from "./StatusBadge";

type RawViewTab = "pages" | "llm" | "json" | "validation";

interface InspectorPageProps {
  selectedDocId: string | null;
  onSelectDocId: (documentId: string | null) => void;
  onOpenDetail: (documentId: string) => void;
}

export function InspectorPage({
  selectedDocId,
  onSelectDocId,
  onOpenDetail,
}: InspectorPageProps) {
  const [rawTab, setRawTab] = useState<RawViewTab>("pages");
  const [configFilter, setConfigFilter] = useState("");
  const [streamDocId, setStreamDocId] = useState(selectedDocId ?? "");
  const [streaming, setStreaming] = useState(false);
  const [streamError, setStreamError] = useState<string | null>(null);
  const [logEntries, setLogEntries] = useState<SseLogEntry[]>([]);

  useEffect(() => {
    if (selectedDocId) {
      setStreamDocId(selectedDocId);
    }
  }, [selectedDocId]);

  const healthQuery = useQuery({
    queryKey: ["system-health"],
    queryFn: () => fetchHealth(),
    refetchInterval: frontendConfig.healthPollIntervalMs,
    retry: false,
  });

  const queueQuery = useQuery({
    queryKey: ["queue-stats"],
    queryFn: () => fetchQueueStats(),
    refetchInterval: frontendConfig.healthPollIntervalMs,
    retry: false,
  });

  const metricsQuery = useQuery({
    queryKey: ["metrics"],
    queryFn: () => fetchMetrics(),
    refetchInterval: frontendConfig.healthPollIntervalMs,
    retry: false,
  });

  const configQuery = useQuery({
    queryKey: ["runtime-config"],
    queryFn: () => fetchRuntimeConfig(),
    retry: false,
  });

  const docsQuery = useQuery({
    queryKey: ["inspector-documents"],
    queryFn: () => listDocuments({ limit: 50, offset: 0 }),
  });

  const activeDocId = selectedDocId || docsQuery.data?.items?.[0]?.id || null;

  useEffect(() => {
    if (activeDocId) {
      setStreamDocId((prev) => (prev.trim() ? prev : activeDocId));
    }
  }, [activeDocId]);

  const historyQuery = useQuery({
    queryKey: ["document-history", activeDocId],
    queryFn: () => listHistory(activeDocId as string),
    enabled: Boolean(activeDocId),
  });

  const resultQuery = useQuery({
    queryKey: ["document-result", activeDocId, "inspector"],
    queryFn: () => getDocumentResult(activeDocId as string, { pagesLimit: 50, pagesOffset: 0 }),
    enabled: Boolean(activeDocId),
  });

  useEffect(() => {
    if (!streaming || !streamDocId.trim()) return;
    setStreamError(null);
    const targetId = streamDocId.trim();
    const unsub = subscribeDocumentEvents(targetId, {
      onEvent: (entry) => {
        setLogEntries((prev) => [entry, ...prev].slice(0, 100));
        if (entry.event === "complete" || entry.event === "timeout") {
          setStreaming(false);
          void historyQuery.refetch();
          void resultQuery.refetch();
        }
      },
      onError: (err) => {
        setStreamError(err.message);
        setStreaming(false);
      },
      onClose: () => {
        setStreaming(false);
      },
    });
    return unsub;
  }, [streaming, streamDocId]);

  const health = healthQuery.data;
  const queue = queueQuery.data;
  const metrics = metricsQuery.data;
  const runtimeConfig = configQuery.data;
  const historyRows = historyQuery.data ?? [];
  const docResult = resultQuery.data;
  const docsList = docsQuery.data?.items ?? [];

  const filteredConfigEntries = runtimeConfig
    ? Object.entries(runtimeConfig.settings).filter(([key]) =>
        key.toLowerCase().includes(configFilter.trim().toLowerCase()),
      )
    : [];

  return (
    <section className="space-y-6">
      {/* System Status Panel */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
          <div>
            <h2 className="text-lg font-semibold text-white">Developer / System Inspector</h2>
            <p className="text-xs text-slate-400">
              Live backend readiness, Celery queue &amp; worker telemetry, stage timeline, raw OCR
              &amp; LLM audit payloads, filtered SSE logs, and runtime settings.
            </p>
          </div>
          <button
            type="button"
            onClick={() => {
              void healthQuery.refetch();
              void queueQuery.refetch();
              void metricsQuery.refetch();
              void configQuery.refetch();
            }}
            className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            Refresh All
          </button>
        </div>

        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-200">API Service</span>
              <HealthStatusBadge
                ok={Boolean(health && !healthQuery.isError)}
                label={healthQuery.isError ? "UNREACHABLE" : (health?.status ?? "loading").toUpperCase()}
              />
            </div>
            <p className="mt-1.5 text-xs text-slate-400">
              {health ? `${health.environment} · v${health.version}` : "Checking..."}
            </p>
            {metrics && (
              <p className="mt-1 font-mono text-[11px] text-slate-400">
                Docs: {metrics.documents_total} · DLQ: {metrics.dead_letter_documents} · Manual:{" "}
                {metrics.manual_corrections}
              </p>
            )}
          </div>

          <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-200">PostgreSQL + pgvector</span>
              <HealthStatusBadge
                ok={health?.checks.database.status === "ok"}
                label={(health?.checks.database.status ?? "loading").toUpperCase()}
              />
            </div>
            <p className="mt-1.5 text-xs text-slate-400">
              {health
                ? `Latency ${health.checks.database.latency_ms} ms · pgvector ${health.checks.database.pgvector_installed ? "ok" : "missing"}`
                : "Checking..."}
            </p>
            {health?.checks.database.error && (
              <p className="mt-1 text-[11px] text-rose-300">{health.checks.database.error}</p>
            )}
          </div>

          <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-200">Redis Broker</span>
              <HealthStatusBadge
                ok={health?.checks.redis.status === "ok"}
                label={(health?.checks.redis.status ?? "loading").toUpperCase()}
              />
            </div>
            <p className="mt-1.5 text-xs text-slate-400">
              {health ? `Latency ${health.checks.redis.latency_ms} ms` : "Checking..."}
            </p>
            {health?.checks.redis.error && (
              <p className="mt-1 text-[11px] text-rose-300">{health.checks.redis.error}</p>
            )}
          </div>

          <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-200">Celery Workers</span>
              <HealthStatusBadge
                ok={health?.checks.worker.status === "ok"}
                label={
                  health
                    ? `${health.checks.worker.workers_online} ONLINE`
                    : "LOADING"
                }
              />
            </div>
            <p className="mt-1.5 truncate text-xs text-slate-400">
              {health?.checks.worker.workers.length
                ? health.checks.worker.workers.join(", ")
                : health?.checks.worker.error || "No workers reporting"}
            </p>
          </div>

          <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-200">LLM Provider</span>
              <HealthStatusBadge
                ok={health?.checks.llm.status === "ok"}
                label={(health?.checks.llm.status ?? "loading").toUpperCase()}
              />
            </div>
            <p className="mt-1.5 text-xs text-slate-400">
              {health
                ? `${health.checks.llm.provider} · ${health.checks.llm.model} (${health.checks.llm.probe_mode})`
                : "Checking..."}
            </p>
            {health?.checks.llm.error && (
              <p className="mt-1 text-[11px] text-rose-300">{health.checks.llm.error}</p>
            )}
          </div>

          <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-200">Queue Telemetry</span>
              <Badge
                tone={queue?.broker_ok ? "emerald" : "rose"}
                label={queue ? `Queued ${queue.queued_tasks}` : "Loading"}
              />
            </div>
            <p className="mt-1.5 font-mono text-[11px] text-slate-400">
              {queue
                ? `Active ${queue.active_tasks} · Reserved ${queue.reserved_tasks} · DLQ ${queue.dead_letter_tasks}`
                : "Querying /api/v1/queue/stats..."}
            </p>
            {queue?.error && <p className="mt-1 text-[11px] text-rose-300">{queue.error}</p>}
          </div>
        </div>
      </div>

      {/* Document selector + Timeline + Raw View Tabs */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-4">
          <div className="flex flex-wrap items-center gap-3">
            <label htmlFor="inspector-doc-select" className="text-xs font-semibold text-slate-200">
              Inspected Document
            </label>
            <select
              id="inspector-doc-select"
              value={activeDocId ?? ""}
              onChange={(e) => {
                const next = e.target.value || null;
                onSelectDocId(next);
                if (next) setStreamDocId(next);
              }}
              className="max-w-md rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
            >
              {docsList.length === 0 && <option value="">No documents available</option>}
              {docsList.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.original_filename} ({d.status}) — {d.id.slice(0, 8)}
                </option>
              ))}
            </select>
          </div>

          {activeDocId && (
            <button
              type="button"
              onClick={() => onOpenDetail(activeDocId)}
              className="rounded border border-sky-500/40 bg-sky-500/15 px-3 py-1 text-xs font-medium text-sky-300 hover:bg-sky-500/25"
            >
              Open Split Detail View
            </button>
          )}
        </div>

        {!activeDocId ? (
          <p className="py-6 text-center text-xs text-slate-400">
            Upload or select a document to inspect its stage timeline and raw artifacts.
          </p>
        ) : (
          <div className="grid gap-6 lg:grid-cols-12">
            {/* Document Timeline */}
            <div className="space-y-3 lg:col-span-5">
              <h3 className="text-sm font-semibold text-white">Document Processing Timeline</h3>

              {historyQuery.isLoading && (
                <p className="text-xs text-slate-400">Loading stage history...</p>
              )}

              {historyQuery.isError && (
                <div role="alert" className="rounded border border-rose-500/30 bg-rose-950/40 p-3 text-xs text-rose-200">
                  {historyQuery.error instanceof Error ? historyQuery.error.message : "Failed to load history"}
                </div>
              )}

              {!historyQuery.isLoading && historyRows.length === 0 && (
                <p className="rounded border border-slate-800 bg-slate-950/60 p-3 text-xs text-slate-400">
                  No pipeline stages recorded yet.
                </p>
              )}

              <ol className="space-y-2">
                {historyRows.map((row) => (
                  <li
                    key={row.id}
                    className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <code className="font-semibold text-white">{row.stage}</code>
                        <span className="text-[11px] text-slate-400">attempt #{row.attempt}</span>
                        <StageStatusBadge status={row.status} />
                      </div>
                      <span className="font-mono text-[11px] text-slate-300">
                        {row.duration_ms !== null ? `${row.duration_ms} ms` : "running..."}
                      </span>
                    </div>
                    <p className="mt-1 text-[11px] text-slate-500">
                      {new Date(row.started_at).toLocaleString()}
                      {row.finished_at ? ` -> ${new Date(row.finished_at).toLocaleString()}` : ""}
                    </p>
                    {row.error && (
                      <p className="mt-1.5 rounded bg-rose-950/60 px-2 py-1 font-mono text-[11px] text-rose-300">
                        {row.error}
                      </p>
                    )}
                    {Object.keys(row.details).length > 0 && (
                      <pre className="mt-2 overflow-x-auto rounded bg-slate-900 p-2 font-mono text-[11px] text-slate-300">
                        {JSON.stringify(row.details, null, 2)}
                      </pre>
                    )}
                  </li>
                ))}
              </ol>
            </div>

            {/* Raw View Tabs */}
            <div className="space-y-3 lg:col-span-7">
              <div
                role="tablist"
                aria-label="Raw inspection tabs"
                className="flex flex-wrap gap-1 border-b border-slate-800 pb-2"
              >
                {(
                  [
                    ["pages", "Raw Pages"],
                    ["llm", "LLM Prompt & Response"],
                    ["json", "Structured JSON"],
                    ["validation", "Validation Issues"],
                  ] as Array<[RawViewTab, string]>
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    role="tab"
                    aria-selected={rawTab === key}
                    onClick={() => setRawTab(key)}
                    className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                      rawTab === key
                        ? "bg-sky-500 text-slate-950"
                        : "text-slate-300 hover:bg-slate-800"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>

              {resultQuery.isLoading && (
                <p className="text-xs text-slate-400">Loading document artifacts...</p>
              )}

              {resultQuery.isError && (
                <div role="alert" className="rounded border border-rose-500/30 bg-rose-950/40 p-3 text-xs text-rose-200">
                  {resultQuery.error instanceof Error ? resultQuery.error.message : "Failed to load document result"}
                </div>
              )}

              {docResult && rawTab === "pages" && (
                <div className="space-y-3">
                  {docResult.pages.length === 0 ? (
                    <p className="text-xs text-slate-400">No extracted pages recorded yet.</p>
                  ) : (
                    docResult.pages.map((page) => (
                      <article
                        key={page.page_number}
                        className="rounded-lg border border-slate-800 bg-slate-950/60 p-3"
                      >
                        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                          <span className="text-xs font-semibold text-white">
                            Page {page.page_number}
                          </span>
                          <div className="flex items-center gap-2 text-xs text-slate-400">
                            <MethodBadge method={page.extraction_method} />
                            {page.ocr_confidence !== null && (
                              <span className="font-mono">
                                OCR conf: {(page.ocr_confidence * 100).toFixed(1)}%
                              </span>
                            )}
                          </div>
                        </div>
                        <pre className="max-h-56 overflow-auto whitespace-pre-wrap rounded bg-slate-900 p-2.5 font-mono text-[11px] text-slate-200">
                          {page.extracted_text || "(blank page)"}
                        </pre>
                      </article>
                    ))
                  )}
                </div>
              )}

              {docResult && rawTab === "llm" && (
                <div className="space-y-3 text-xs">
                  {!docResult.extraction ? (
                    <p className="text-slate-400">No LLM extraction recorded yet.</p>
                  ) : (
                    <>
                      <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                        <p className="mb-1.5 font-semibold text-slate-300">
                          Redacted LLM Prompt
                        </p>
                        <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded bg-slate-900 p-2.5 font-mono text-[11px] text-slate-200">
                          {docResult.extraction.raw_llm_prompt ?? "null"}
                        </pre>
                      </div>
                      <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                        <p className="mb-1.5 font-semibold text-slate-300">
                          Redacted LLM Raw Response
                        </p>
                        <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded bg-slate-900 p-2.5 font-mono text-[11px] text-slate-200">
                          {docResult.extraction.raw_llm_output ?? "null"}
                        </pre>
                      </div>
                    </>
                  )}
                </div>
              )}

              {docResult && rawTab === "json" && (
                <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                  <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded bg-slate-900 p-3 font-mono text-[11px] text-slate-200">
                    {docResult.extraction
                      ? JSON.stringify(docResult.extraction, null, 2)
                      : "null"}
                  </pre>
                </div>
              )}

              {docResult && rawTab === "validation" && (
                <div className="space-y-2">
                  {docResult.validation_issues.length === 0 ? (
                    <p className="text-xs text-slate-400">No validation issues recorded.</p>
                  ) : (
                    docResult.validation_issues.map((issue) => (
                      <div
                        key={issue.id}
                        className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs"
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          <SeverityBadge severity={issue.severity} />
                          <code className="font-semibold text-white">{issue.rule_code}</code>
                          {issue.field && (
                            <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] text-slate-300">
                              {issue.field}
                            </span>
                          )}
                          <Badge
                            tone={issue.resolved ? "emerald" : "slate"}
                            label={issue.resolved ? "resolved" : "open"}
                          />
                        </div>
                        <p className="mt-1 text-slate-300">{issue.message}</p>
                      </div>
                    ))
                  )}
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {/* Live Log Stream (SSE filtered by Document ID) */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-white">
              Live SSE Log Stream (Filtered by Document ID)
            </h3>
            <p className="text-xs text-slate-400">
              Streams live <code>stage</code>, <code>progress</code>, and <code>complete</code>{" "}
              events from <code>GET /api/v1/documents/&lt;id&gt;/events</code>.
            </p>
          </div>
          <Badge
            tone={streaming ? "sky" : "slate"}
            label={streaming ? "STREAMING" : "IDLE"}
            dot={streaming}
          />
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <label htmlFor="sse-doc-id" className="sr-only">
            Stream document ID
          </label>
          <input
            id="sse-doc-id"
            type="text"
            placeholder="Document UUID..."
            value={streamDocId}
            onChange={(e) => setStreamDocId(e.target.value)}
            className="min-w-72 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
          />
          {!streaming ? (
            <button
              type="button"
              disabled={!streamDocId.trim()}
              onClick={() => setStreaming(true)}
              className="rounded-lg bg-sky-500 px-3 py-1.5 text-xs font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-50"
            >
              Connect Stream
            </button>
          ) : (
            <button
              type="button"
              onClick={() => setStreaming(false)}
              className="rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-1.5 text-xs font-medium text-amber-200"
            >
              Disconnect
            </button>
          )}
          <button
            type="button"
            onClick={() => {
              setLogEntries([]);
              setStreamError(null);
            }}
            className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-700"
          >
            Clear
          </button>
        </div>

        {streamError && (
          <div role="alert" className="rounded border border-rose-500/30 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
            Stream error: {streamError}
          </div>
        )}

        <div className="max-h-64 overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-[11px]">
          {logEntries.length === 0 ? (
            <p className="text-slate-500">
              No SSE events captured yet. Select a document ID and click Connect Stream.
            </p>
          ) : (
            <ul className="space-y-1.5">
              {logEntries.map((entry) => (
                <li key={entry.id} className="border-b border-slate-800/60 pb-1.5 text-slate-200">
                  <span className="text-slate-500">{entry.receivedAt}</span>{" "}
                  <span className="font-semibold text-sky-300">[{entry.event}]</span>{" "}
                  <span>{JSON.stringify(entry.data)}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      {/* Settings Viewer (/api/v1/config) */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-white">
              Active Runtime Settings (<code>/api/v1/config</code>)
            </h3>
            <p className="text-xs text-slate-400">
              Non-secret thresholds, batch sizes, weights, and model configuration from the server.
            </p>
          </div>
          <input
            type="search"
            aria-label="Filter runtime settings"
            placeholder="Filter setting key..."
            value={configFilter}
            onChange={(e) => setConfigFilter(e.target.value)}
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
          />
        </div>

        {configQuery.isLoading && <p className="text-xs text-slate-400">Loading config...</p>}

        {configQuery.isError && (
          <div role="alert" className="rounded border border-rose-500/30 bg-rose-950/40 p-3 text-xs text-rose-200">
            {configQuery.error instanceof Error ? configQuery.error.message : "Failed to load /api/v1/config"}
          </div>
        )}

        {runtimeConfig && (
          <div className="space-y-3">
            <div className="flex flex-wrap gap-2">
              <Badge tone="sky" label={`env: ${runtimeConfig.app_env}`} />
              <Badge tone="emerald" label={`model: ${runtimeConfig.gemini_model}`} />
              <Badge
                tone={runtimeConfig.gemini_configured ? "emerald" : "amber"}
                label={`gemini_configured: ${String(runtimeConfig.gemini_configured)}`}
              />
              <Badge
                tone={runtimeConfig.api_key_configured ? "emerald" : "slate"}
                label={`api_key_configured: ${String(runtimeConfig.api_key_configured)}`}
              />
            </div>

            <div className="max-h-72 overflow-auto rounded-lg border border-slate-800 bg-slate-950/60">
              <table className="w-full text-left font-mono text-[11px]">
                <thead className="border-b border-slate-800 bg-slate-950 text-slate-400">
                  <tr>
                    <th className="px-3 py-2">Setting Key</th>
                    <th className="px-3 py-2">Active Value</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {filteredConfigEntries.map(([key, val]) => (
                    <tr key={key}>
                      <td className="px-3 py-1.5 text-sky-300">{key}</td>
                      <td className="px-3 py-1.5 text-slate-200">{JSON.stringify(val)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
