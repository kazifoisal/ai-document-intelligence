import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type ChangeEvent, type DragEvent } from "react";
import { ApiError } from "../api/client";
import { uploadDocumentWithProgress } from "../api/documents";
import { fetchRuntimeConfig } from "../api/system";
import { Badge } from "./StatusBadge";

const ALLOWED_EXTENSIONS = new Set([
  ".pdf",
  ".png",
  ".jpg",
  ".jpeg",
  ".tif",
  ".tiff",
  ".xlsx",
  ".xls",
  ".csv",
]);

interface UploadQueueItem {
  localId: string;
  file: File;
  status: "invalid" | "uploading" | "uploaded" | "error";
  progress: number;
  validationError: string | null;
  serverError: string | null;
  documentId: string | null;
  jobId: string | null;
  duplicateCount: number;
  mimeType: string | null;
}

interface UploadPageProps {
  onOpenDocument: (documentId: string) => void;
  onGoToDashboard: () => void;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function getExtension(filename: string): string {
  const dot = filename.lastIndexOf(".");
  return dot >= 0 ? filename.slice(dot).toLowerCase() : "";
}

function validateClientFile(file: File, maxUploadBytes: number): string | null {
  if (file.size === 0) {
    return "empty_file: File is empty (0 bytes)";
  }
  const ext = getExtension(file.name);
  if (!ALLOWED_EXTENSIONS.has(ext)) {
    return `unsupported_file_type: "${ext || "(no extension)"}" is not supported`;
  }
  if (file.size > maxUploadBytes) {
    const mb = Math.round(maxUploadBytes / (1024 * 1024));
    return `file_too_large: Exceeds ${mb} MB upload limit`;
  }
  return null;
}

let uploadRowSeq = 0;

export function UploadPage({ onOpenDocument, onGoToDashboard }: UploadPageProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const queryClient = useQueryClient();
  const [dragging, setDragging] = useState(false);
  const [items, setItems] = useState<UploadQueueItem[]>([]);

  const configQuery = useQuery({
    queryKey: ["runtime-config"],
    queryFn: () => fetchRuntimeConfig(),
    staleTime: 60_000,
    retry: false,
  });

  const configuredMaxMb = Number(configQuery.data?.settings?.max_upload_size_mb);
  const maxUploadMb =
    Number.isFinite(configuredMaxMb) && configuredMaxMb > 0 ? configuredMaxMb : 50;
  const maxUploadBytes = maxUploadMb * 1024 * 1024;

  async function startUpload(localId: string, file: File) {
    try {
      const response = await uploadDocumentWithProgress(file, (percent) => {
        setItems((prev) =>
          prev.map((row) =>
            row.localId === localId ? { ...row, progress: percent } : row,
          ),
        );
      });
      const firstJob = response.jobs[0];
      setItems((prev) =>
        prev.map((row) =>
          row.localId === localId
            ? {
                ...row,
                status: "uploaded",
                progress: 100,
                documentId: firstJob?.document.id ?? null,
                jobId: firstJob?.job_id ?? null,
                duplicateCount: firstJob?.duplicate_of.length ?? 0,
                mimeType: firstJob?.document.mime_type ?? null,
              }
            : row,
        ),
      );
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
      void queryClient.invalidateQueries({ queryKey: ["queue-stats"] });
      void queryClient.invalidateQueries({ queryKey: ["metrics"] });
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? `${err.code}: ${err.message}`
          : err instanceof Error
            ? err.message
            : "Upload failed";
      setItems((prev) =>
        prev.map((row) =>
          row.localId === localId
            ? { ...row, status: "error", serverError: msg }
            : row,
        ),
      );
    }
  }

  function enqueueFiles(fileList: FileList | null) {
    if (!fileList || fileList.length === 0) return;
    const files = Array.from(fileList);
    const created: UploadQueueItem[] = [];
    const toUpload: Array<{ localId: string; file: File }> = [];

    for (const file of files) {
      uploadRowSeq += 1;
      const localId = `upload-${uploadRowSeq}`;
      const validationError = validateClientFile(file, maxUploadBytes);
      if (validationError) {
        created.push({
          localId,
          file,
          status: "invalid",
          progress: 0,
          validationError,
          serverError: null,
          documentId: null,
          jobId: null,
          duplicateCount: 0,
          mimeType: null,
        });
      } else {
        created.push({
          localId,
          file,
          status: "uploading",
          progress: 0,
          validationError: null,
          serverError: null,
          documentId: null,
          jobId: null,
          duplicateCount: 0,
          mimeType: null,
        });
        toUpload.push({ localId, file });
      }
    }

    setItems((prev) => [...created, ...prev]);
    for (const entry of toUpload) {
      void startUpload(entry.localId, entry.file);
    }
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    enqueueFiles(event.dataTransfer.files);
  }

  function onInputChange(event: ChangeEvent<HTMLInputElement>) {
    enqueueFiles(event.target.files);
    event.target.value = "";
  }

  function retryUpload(item: UploadQueueItem) {
    const validationError = validateClientFile(item.file, maxUploadBytes);
    if (validationError) {
      setItems((prev) =>
        prev.map((row) =>
          row.localId === item.localId
            ? { ...row, status: "invalid", validationError, serverError: null }
            : row,
        ),
      );
      return;
    }
    setItems((prev) =>
      prev.map((row) =>
        row.localId === item.localId
          ? { ...row, status: "uploading", progress: 0, serverError: null }
          : row,
      ),
    );
    void startUpload(item.localId, item.file);
  }

  function removeItem(localId: string) {
    setItems((prev) => prev.filter((row) => row.localId !== localId));
  }

  function clearFinished() {
    setItems((prev) => prev.filter((row) => row.status === "uploading"));
  }

  const uploadedCount = items.filter((i) => i.status === "uploaded").length;
  const uploadingCount = items.filter((i) => i.status === "uploading").length;
  const invalidOrFailedCount = items.filter(
    (i) => i.status === "invalid" || i.status === "error",
  ).length;

  return (
    <section className="space-y-6">
      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-6">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold text-white">Multi-File Document Upload</h2>
            <p className="mt-1 text-xs text-slate-400">
              Drag and drop multiple invoices, scanned images, or spreadsheets (max {maxUploadMb}{" "}
              MB per file). Client validation runs before upload and magic bytes are verified by{" "}
              <code className="text-sky-300">POST /api/v1/documents</code>.
            </p>
          </div>
          <button
            type="button"
            onClick={onGoToDashboard}
            className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            View Dashboard
          </button>
        </div>

        <div
          role="button"
          tabIndex={0}
          aria-label="Dropzone for multi-file upload"
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          onClick={() => inputRef.current?.click()}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              inputRef.current?.click();
            }
          }}
          className={`flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-10 text-center transition ${
            dragging
              ? "border-sky-400 bg-sky-500/10"
              : "border-slate-700 bg-slate-950/60 hover:border-slate-500"
          }`}
        >
          <input
            ref={inputRef}
            type="file"
            multiple
            aria-label="Upload documents"
            accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.xlsx,.xls,.csv"
            onChange={onInputChange}
            className="hidden"
          />
          <p className="text-sm font-semibold text-slate-100">
            Drop one or more documents here, or click to select files
          </p>
          <p className="mt-1.5 text-xs text-slate-400">
            Accepted formats: PDF, PNG, JPEG, TIFF, XLSX, XLS, CSV · Multiple files supported
          </p>
        </div>
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-6">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold text-white">Upload Queue ({items.length})</h3>
            {uploadingCount > 0 && <Badge tone="sky" label={`${uploadingCount} uploading`} dot />}
            {uploadedCount > 0 && <Badge tone="emerald" label={`${uploadedCount} queued`} />}
            {invalidOrFailedCount > 0 && (
              <Badge tone="rose" label={`${invalidOrFailedCount} rejected`} />
            )}
          </div>
          {items.some((i) => i.status !== "uploading") && (
            <button
              type="button"
              onClick={clearFinished}
              className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs text-slate-300 hover:bg-slate-700"
            >
              Clear Finished
            </button>
          )}
        </div>

        {items.length === 0 ? (
          <p className="rounded-lg border border-dashed border-slate-800 py-10 text-center text-xs text-slate-400">
            No files queued yet. Drop PDFs, images, or spreadsheets above to start processing.
          </p>
        ) : (
          <ul className="space-y-3">
            {items.map((item) => (
              <li
                key={item.localId}
                className="rounded-lg border border-slate-800 bg-slate-950/60 p-4"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate text-sm font-medium text-white">
                        {item.file.name}
                      </span>
                      <span className="text-xs text-slate-400">
                        ({formatBytes(item.file.size)})
                      </span>
                      {item.status === "uploading" && (
                        <Badge tone="sky" label={`Uploading ${item.progress}%`} dot />
                      )}
                      {item.status === "uploaded" && <Badge tone="emerald" label="Queued" dot />}
                      {item.status === "invalid" && (
                        <Badge tone="rose" label="Client validation failed" />
                      )}
                      {item.status === "error" && <Badge tone="rose" label="Server rejected" />}
                    </div>

                    {item.jobId && (
                      <p className="font-mono text-[11px] text-slate-400">
                        Job ID: {item.jobId}
                        {item.mimeType ? ` · ${item.mimeType}` : ""}
                        {item.duplicateCount > 0 && (
                          <span className="ml-2 text-amber-300">
                            · Byte-identical to {item.duplicateCount} earlier upload(s)
                          </span>
                        )}
                      </p>
                    )}

                    {(item.validationError || item.serverError) && (
                      <p role="alert" className="text-xs text-rose-300">
                        {item.validationError || item.serverError}
                      </p>
                    )}
                  </div>

                  <div className="flex items-center gap-2">
                    {item.documentId && (
                      <button
                        type="button"
                        onClick={() => onOpenDocument(item.documentId as string)}
                        className="rounded border border-sky-500/40 bg-sky-500/15 px-2.5 py-1 text-xs font-medium text-sky-300 hover:bg-sky-500/25"
                      >
                        Inspect Document
                      </button>
                    )}
                    {item.status === "error" && (
                      <button
                        type="button"
                        onClick={() => retryUpload(item)}
                        className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs text-slate-200 hover:bg-slate-700"
                      >
                        Retry
                      </button>
                    )}
                    {item.status !== "uploading" && (
                      <button
                        type="button"
                        onClick={() => removeItem(item.localId)}
                        className="rounded border border-slate-800 px-2 py-1 text-xs text-slate-400 hover:text-slate-200"
                      >
                        Dismiss
                      </button>
                    )}
                  </div>
                </div>

                {(item.status === "uploading" || item.status === "uploaded") && (
                  <div className="mt-3">
                    <div
                      role="progressbar"
                      aria-label={`Upload progress for ${item.file.name}`}
                      aria-valuenow={item.progress}
                      aria-valuemin={0}
                      aria-valuemax={100}
                      className="h-2 w-full overflow-hidden rounded-full bg-slate-800"
                    >
                      <div
                        className={`h-full transition-all duration-150 ${
                          item.status === "uploaded" ? "bg-emerald-400" : "bg-sky-400"
                        }`}
                        style={{ width: `${item.progress}%` }}
                      />
                    </div>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
