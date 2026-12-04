import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { searchDocuments, type SearchParams } from "../api/search";
import type { DocumentStatus, SearchMode } from "../api/types";
import { frontendConfig } from "../config";
import { HighlightedSnippet } from "./HighlightedSnippet";
import { Badge } from "./StatusBadge";

const SEARCH_MODES: Array<{ id: SearchMode; label: string }> = [
  { id: "keyword", label: "Keyword" },
  { id: "semantic", label: "Semantic" },
  { id: "hybrid", label: "Hybrid" },
];

interface SearchPanelProps {
  onOpenDocument: (documentId: string) => void;
  onOpenInspector?: (documentId: string) => void;
}

export function SearchPanel({ onOpenDocument, onOpenInspector }: SearchPanelProps) {
  const [queryInput, setQueryInput] = useState("");
  const [mode, setMode] = useState<SearchMode>("hybrid");
  const [topK, setTopK] = useState(frontendConfig.searchDefaultTopK);
  const [showFilters, setShowFilters] = useState(false);

  const [status, setStatus] = useState<DocumentStatus | "">("");
  const [supplier, setSupplier] = useState("");
  const [invoiceNumber, setInvoiceNumber] = useState("");
  const [currency, setCurrency] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [minTotal, setMinTotal] = useState("");
  const [maxTotal, setMaxTotal] = useState("");

  const [submitted, setSubmitted] = useState<SearchParams | null>(null);

  const activeParams: SearchParams | null = submitted
    ? { ...submitted, mode, topK }
    : null;

  const { data, isLoading, isError, error, isFetching } = useQuery({
    queryKey: ["search", activeParams],
    queryFn: () => searchDocuments(activeParams as SearchParams),
    enabled: Boolean(activeParams?.q),
  });

  function runSearch(overrideMode?: SearchMode) {
    const trimmed = queryInput.trim();
    if (!trimmed) return;
    setSubmitted({
      q: trimmed,
      mode: overrideMode ?? mode,
      topK,
      status,
      supplier,
      invoiceNumber,
      currency,
      dateFrom,
      dateTo,
      minTotal,
      maxTotal,
    });
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    runSearch();
  }

  return (
    <section className="space-y-4 rounded-xl border border-slate-800 bg-slate-900/70 p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-white">Document Search</h2>
          <p className="mt-1 text-xs text-slate-400">
            Switch between PostgreSQL full-text (<code>keyword</code>), pgvector cosine similarity (
            <code>semantic</code>), and weighted Reciprocal Rank Fusion (<code>hybrid</code>).
          </p>
        </div>

        <button
          type="button"
          onClick={() => setShowFilters((v) => !v)}
          className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
        >
          {showFilters ? "Hide Filters" : "Structured Filters"}
        </button>
      </div>

      <form onSubmit={handleSubmit} className="space-y-3">
        <div className="flex flex-wrap items-center gap-3">
          <input
            type="search"
            aria-label="Search query"
            placeholder="e.g. electricity bill, ACME GmbH, INV-2026..."
            value={queryInput}
            onChange={(e) => setQueryInput(e.target.value)}
            className="min-w-60 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
          />

          <div
            role="group"
            aria-label="Search mode"
            className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5"
          >
            {SEARCH_MODES.map((opt) => (
              <button
                key={opt.id}
                type="button"
                aria-pressed={mode === opt.id}
                onClick={() => {
                  setMode(opt.id);
                  if (queryInput.trim() && submitted) {
                    runSearch(opt.id);
                  }
                }}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                  mode === opt.id
                    ? "bg-sky-500 font-semibold text-slate-950"
                    : "text-slate-300 hover:text-white"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <select
            aria-label="Top K results"
            value={topK}
            onChange={(e) => setTopK(Number(e.target.value))}
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
          >
            {[5, 10, 20, 50].map((k) => (
              <option key={k} value={k}>
                Top {k}
              </option>
            ))}
          </select>

          <button
            type="submit"
            disabled={isFetching || queryInput.trim().length === 0}
            className="rounded-lg bg-sky-500 px-4 py-2 text-xs font-semibold text-slate-950 transition hover:bg-sky-400 disabled:opacity-50"
          >
            {isFetching ? "Searching..." : "Search"}
          </button>
        </div>

        {showFilters && (
          <div className="grid gap-3 rounded-lg border border-slate-800 bg-slate-950/60 p-3 sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <label htmlFor="search-status" className="mb-1 block text-[11px] text-slate-400">
                Document Status
              </label>
              <select
                id="search-status"
                value={status}
                onChange={(e) => setStatus(e.target.value as DocumentStatus | "")}
                className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
              >
                <option value="">Any status</option>
                <option value="completed">completed</option>
                <option value="needs_review">needs_review</option>
                <option value="failed">failed</option>
                <option value="processing">processing</option>
                <option value="queued">queued</option>
              </select>
            </div>
            <div>
              <label htmlFor="search-supplier" className="mb-1 block text-[11px] text-slate-400">
                Supplier
              </label>
              <input
                id="search-supplier"
                type="text"
                value={supplier}
                onChange={(e) => setSupplier(e.target.value)}
                placeholder="Metro Grid..."
                className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
              />
            </div>
            <div>
              <label htmlFor="search-invoice" className="mb-1 block text-[11px] text-slate-400">
                Invoice #
              </label>
              <input
                id="search-invoice"
                type="text"
                value={invoiceNumber}
                onChange={(e) => setInvoiceNumber(e.target.value)}
                placeholder="INV-2026..."
                className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
              />
            </div>
            <div>
              <label htmlFor="search-currency" className="mb-1 block text-[11px] text-slate-400">
                Currency
              </label>
              <input
                id="search-currency"
                type="text"
                maxLength={3}
                value={currency}
                onChange={(e) => setCurrency(e.target.value)}
                placeholder="EUR / USD"
                className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 font-mono text-xs uppercase text-white"
              />
            </div>
            <div>
              <label htmlFor="search-date-from" className="mb-1 block text-[11px] text-slate-400">
                Date From
              </label>
              <input
                id="search-date-from"
                type="date"
                value={dateFrom}
                onChange={(e) => setDateFrom(e.target.value)}
                className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
              />
            </div>
            <div>
              <label htmlFor="search-date-to" className="mb-1 block text-[11px] text-slate-400">
                Date To
              </label>
              <input
                id="search-date-to"
                type="date"
                value={dateTo}
                onChange={(e) => setDateTo(e.target.value)}
                className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
              />
            </div>
            <div>
              <label htmlFor="search-min-total" className="mb-1 block text-[11px] text-slate-400">
                Min Total
              </label>
              <input
                id="search-min-total"
                type="number"
                step="0.01"
                value={minTotal}
                onChange={(e) => setMinTotal(e.target.value)}
                className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
              />
            </div>
            <div>
              <label htmlFor="search-max-total" className="mb-1 block text-[11px] text-slate-400">
                Max Total
              </label>
              <input
                id="search-max-total"
                type="number"
                step="0.01"
                value={maxTotal}
                onChange={(e) => setMaxTotal(e.target.value)}
                className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
              />
            </div>
          </div>
        )}
      </form>

      {isLoading && <p className="text-xs text-slate-400">Querying pgvector + PostgreSQL FTS...</p>}

      {isError && (
        <div role="alert" className="rounded-lg border border-rose-500/30 bg-rose-950/40 p-3 text-xs text-rose-200">
          {error instanceof Error ? error.message : "Search failed"}
        </div>
      )}

      {!submitted && !isLoading && (
        <p className="rounded-lg border border-dashed border-slate-800 py-8 text-center text-xs text-slate-400">
          Enter a query above to search across extracted document chunks. Semantic and Hybrid modes
          surface related invoices even without exact keywords.
        </p>
      )}

      {data && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2 text-xs text-slate-400">
            <span>
              {data.hits.length} hit(s) for <strong>&ldquo;{data.query}&rdquo;</strong> ({data.mode})
            </span>
            <span>
              RRF k={data.rrf_k} · semantic weight {data.semantic_weight} · keyword weight{" "}
              {data.keyword_weight}
            </span>
          </div>

          {data.hits.length === 0 ? (
            <p className="py-6 text-center text-xs text-slate-400">
              No matching chunks found for this query and filter set.
            </p>
          ) : (
            <ul className="space-y-3">
              {data.hits.map((hit) => (
                <li
                  key={`${hit.document_id}-${hit.chunk_index}`}
                  className="rounded-lg border border-slate-800 bg-slate-950/60 p-4"
                >
                  <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge tone="emerald" label={`rrf ${hit.score.toFixed(5)}`} />
                      {hit.semantic_score !== null && (
                        <Badge
                          tone="sky"
                          label={`sem ${hit.semantic_score.toFixed(3)}${hit.semantic_rank ? ` (#${hit.semantic_rank})` : ""}`}
                        />
                      )}
                      {hit.keyword_score !== null && (
                        <Badge
                          tone="amber"
                          label={`kw ${hit.keyword_score.toFixed(3)}${hit.keyword_rank ? ` (#${hit.keyword_rank})` : ""}`}
                        />
                      )}
                      {hit.page_number !== null && (
                        <span className="text-xs text-slate-400">Page {hit.page_number}</span>
                      )}
                      <span className="font-mono text-[11px] text-slate-500">
                        chunk #{hit.chunk_index}
                      </span>
                    </div>

                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => onOpenDocument(hit.document_id)}
                        className="rounded border border-sky-500/40 bg-sky-500/15 px-2.5 py-1 text-xs font-medium text-sky-300 hover:bg-sky-500/25"
                      >
                        Open Document
                      </button>
                      {onOpenInspector && (
                        <button
                          type="button"
                          onClick={() => onOpenInspector(hit.document_id)}
                          className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs text-slate-300 hover:bg-slate-700"
                        >
                          Inspect
                        </button>
                      )}
                    </div>
                  </div>

                  <div className="rounded-lg border border-slate-800/80 bg-slate-900/90 p-3 text-xs leading-relaxed text-slate-200">
                    <HighlightedSnippet snippet={hit.snippet || hit.chunk_text} />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
