import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../api/client";
import { fetchDocumentFile } from "../api/documents";
import type { DocumentResponse, PageResponse } from "../api/types";

interface FilePreviewPaneProps {
  document: DocumentResponse;
  pages: PageResponse[];
}

function parseCsvRows(text: string, maxRows = 50): string[][] {
  const lines = text.split(/\r?\n/).filter((l) => l.length > 0).slice(0, maxRows);
  return lines.map((line) => {
    const cells: string[] = [];
    let current = "";
    let inQuotes = false;
    const delimiter = line.includes(";") && !line.includes(",") ? ";" : ",";
    for (let i = 0; i < line.length; i += 1) {
      const ch = line[i];
      if (ch === '"') {
        inQuotes = !inQuotes;
      } else if (ch === delimiter && !inQuotes) {
        cells.push(current.trim());
        current = "";
      } else {
        current += ch;
      }
    }
    cells.push(current.trim());
    return cells;
  });
}

export function FilePreviewPane({ document, pages }: FilePreviewPaneProps) {
  const [blobUrl, setBlobUrl] = useState<string | null>(null);
  const [csvRows, setCsvRows] = useState<string[][] | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [zoom, setZoom] = useState(100);
  const [reloadSeq, setReloadSeq] = useState(0);

  const loadPreview = useCallback(
    async (signal: AbortSignal): Promise<string | null> => {
      setLoading(true);
      setErrorMsg(null);
      setCsvRows(null);
      try {
        const { blob } = await fetchDocumentFile(document.id, signal);
        if (signal.aborted) return null;

        if (document.mime_type === "text/csv" || document.original_filename.toLowerCase().endsWith(".csv")) {
          const text = typeof blob.text === "function" ? await blob.text() : "";
          if (!signal.aborted) {
            setCsvRows(parseCsvRows(text));
          }
        }

        if (typeof URL.createObjectURL === "function") {
          const created = URL.createObjectURL(blob);
          setBlobUrl(created);
          setLoading(false);
          return created;
        }
        setBlobUrl(null);
        setLoading(false);
        return null;
      } catch (err) {
        if (signal.aborted || (err instanceof DOMException && err.name === "AbortError")) {
          return null;
        }
        const msg =
          err instanceof ApiError
            ? `${err.code}: ${err.message}`
            : err instanceof Error
              ? err.message
              : "Failed to load file preview";
        setErrorMsg(msg);
        setLoading(false);
        return null;
      }
    },
    [document.id, document.mime_type, document.original_filename],
  );

  useEffect(() => {
    const controller = new AbortController();
    let createdUrl: string | null = null;
    void loadPreview(controller.signal).then((url) => {
      createdUrl = url;
    });
    return () => {
      controller.abort();
      if (createdUrl && typeof URL.revokeObjectURL === "function") {
        URL.revokeObjectURL(createdUrl);
      }
      setBlobUrl(null);
    };
  }, [loadPreview, reloadSeq]);

  const isPdf = document.mime_type === "application/pdf";
  const isRenderableImage =
    document.mime_type === "image/png" || document.mime_type === "image/jpeg";
  const isCsv =
    document.mime_type === "text/csv" ||
    document.original_filename.toLowerCase().endsWith(".csv");

  return (
    <div className="flex flex-col rounded-xl border border-slate-800 bg-slate-900/70 p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
        <div>
          <h3 className="text-sm font-semibold text-white">Original Document Preview</h3>
          <p className="text-[11px] text-slate-400">
            {document.mime_type} · {(document.size_bytes / 1024).toFixed(1)} KB
          </p>
        </div>

        <div className="flex items-center gap-2">
          {isRenderableImage && blobUrl && (
            <div className="flex items-center gap-1 rounded border border-slate-700 bg-slate-950 p-0.5 text-[11px]">
              {[75, 100, 150, 200].map((level) => (
                <button
                  key={level}
                  type="button"
                  onClick={() => setZoom(level)}
                  className={`rounded px-1.5 py-0.5 ${
                    zoom === level ? "bg-sky-500 font-semibold text-slate-950" : "text-slate-300"
                  }`}
                >
                  {level}%
                </button>
              ))}
            </div>
          )}

          {blobUrl && (
            <a
              href={blobUrl}
              download={document.original_filename}
              className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs font-medium text-slate-200 hover:bg-slate-700"
            >
              Download
            </a>
          )}
        </div>
      </div>

      {loading && (
        <div className="flex h-80 items-center justify-center rounded-lg border border-slate-800 bg-slate-950/60 text-xs text-slate-400">
          Loading original file preview...
        </div>
      )}

      {errorMsg && (
        <div role="alert" className="space-y-3 rounded-lg border border-rose-500/30 bg-rose-950/40 p-4 text-xs text-rose-200">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p>{errorMsg}</p>
            <button
              type="button"
              onClick={() => setReloadSeq((s) => s + 1)}
              className="rounded border border-rose-500/40 px-2.5 py-1 text-xs text-rose-100 hover:bg-rose-900/40"
            >
              Retry Preview
            </button>
          </div>
          {pages.length > 0 && (
            <div className="space-y-1.5 border-t border-rose-500/20 pt-3 text-slate-300">
              <p className="text-[11px] font-medium text-slate-400">
                Extracted text fallback (Page {pages[0].page_number}):
              </p>
              <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded bg-slate-950/80 p-3 font-mono text-[11px] text-slate-200">
                {pages[0].extracted_text}
              </pre>
            </div>
          )}
        </div>
      )}

      {!loading && !errorMsg && isPdf && blobUrl && (
        <iframe
          title={`Original PDF preview: ${document.original_filename}`}
          src={blobUrl}
          className="h-[640px] w-full rounded-lg border border-slate-800 bg-white"
        />
      )}

      {!loading && !errorMsg && isRenderableImage && blobUrl && (
        <div className="max-h-[640px] overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-2">
          <img
            src={blobUrl}
            alt={`Original document ${document.original_filename}`}
            style={{ width: `${zoom}%` }}
            className="h-auto max-w-none rounded"
          />
        </div>
      )}

      {!loading && !errorMsg && isCsv && csvRows && (
        <div className="max-h-[640px] overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-2">
          {csvRows.length === 0 ? (
            <p className="p-4 text-xs text-slate-400">CSV file is empty.</p>
          ) : (
            <table className="w-full text-left font-mono text-[11px] text-slate-200">
              <tbody>
                {csvRows.map((row, rowIdx) => (
                  <tr
                    key={rowIdx}
                    className={rowIdx === 0 ? "border-b border-slate-700 font-semibold text-sky-300" : "border-b border-slate-800/60"}
                  >
                    {row.map((cell, cellIdx) => (
                      <td key={cellIdx} className="px-2 py-1">
                        {cell || "—"}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}

      {!loading && !errorMsg && !isPdf && !isRenderableImage && !(isCsv && csvRows) && (
        <div className="space-y-3 rounded-lg border border-slate-800 bg-slate-950/60 p-4 text-xs text-slate-300">
          <p>
            Inline browser rendering is not supported for <code>{document.mime_type}</code>. Use{" "}
            <strong>Download</strong> above to open the original file, or inspect the extracted
            normalized text below.
          </p>
          {pages.length > 0 && (
            <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded bg-slate-900 p-3 font-mono text-[11px] text-slate-200">
              {pages[0].extracted_text}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}
