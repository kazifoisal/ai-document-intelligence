import {
  ApiError,
  apiFetch,
  apiFetchBlob,
  buildApiUrl,
  getAuthHeaders,
  notifyUnauthorized,
  parseApiErrorResponse,
} from "./client";
import type {
  DocumentDetailResponse,
  DocumentFilteredListResponse,
  DocumentResultResponse,
  DocumentStatus,
  HistoryResponse,
  MultiUploadResponse,
  PatchExtractionRequest,
  PatchResultResponse,
  ReprocessFailedResponse,
  ReprocessJobResponse,
} from "./types";

export function uploadDocumentWithProgress(
  file: File,
  onProgress?: (percent: number) => void,
): Promise<MultiUploadResponse> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", buildApiUrl("/api/v1/documents"));
    xhr.setRequestHeader("Accept", "application/json");
    const authHeaders = getAuthHeaders();
    if (authHeaders.Authorization) {
      xhr.setRequestHeader("Authorization", authHeaders.Authorization);
    }

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0 && onProgress) {
        onProgress(Math.min(100, Math.round((event.loaded / event.total) * 100)));
      }
    };

    xhr.onload = () => {
      let body: unknown = null;
      if (xhr.responseText) {
        try {
          body = JSON.parse(xhr.responseText);
        } catch {
          body = { detail: xhr.responseText };
        }
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        if (onProgress) onProgress(100);
        resolve(body as MultiUploadResponse);
        return;
      }
      if (xhr.status === 401) {
        notifyUnauthorized();
      }
      reject(
        parseApiErrorResponse(
          xhr.status,
          body,
          xhr.getResponseHeader("Retry-After"),
        ),
      );
    };

    xhr.onerror = () => {
      reject(new ApiError(0, "network_error", "Network error while uploading file"));
    };

    xhr.onabort = () => {
      reject(new ApiError(0, "upload_aborted", "Upload cancelled"));
    };

    const form = new FormData();
    form.append("files", file);
    xhr.send(form);
  });
}

export interface ListDocumentsParams {
  status?: DocumentStatus | "all";
  supplier?: string;
  invoiceNumber?: string;
  dateFrom?: string;
  dateTo?: string;
  minTotal?: string;
  maxTotal?: string;
  limit: number;
  offset: number;
}

export async function listDocuments(
  params: ListDocumentsParams,
): Promise<DocumentFilteredListResponse> {
  const qs = new URLSearchParams({
    limit: String(params.limit),
    offset: String(params.offset),
  });
  if (params.status && params.status !== "all") {
    qs.set("status", params.status);
  }
  if (params.supplier?.trim()) {
    qs.set("supplier", params.supplier.trim());
  }
  if (params.invoiceNumber?.trim()) {
    qs.set("invoice_number", params.invoiceNumber.trim());
  }
  if (params.dateFrom?.trim()) {
    qs.set("date_from", params.dateFrom.trim());
  }
  if (params.dateTo?.trim()) {
    qs.set("date_to", params.dateTo.trim());
  }
  if (params.minTotal?.trim()) {
    qs.set("min_total", params.minTotal.trim());
  }
  if (params.maxTotal?.trim()) {
    qs.set("max_total", params.maxTotal.trim());
  }
  return apiFetch<DocumentFilteredListResponse>(`/api/v1/documents?${qs.toString()}`);
}

export async function getDocumentDetail(
  documentId: string,
): Promise<DocumentDetailResponse> {
  return apiFetch<DocumentDetailResponse>(`/api/v1/documents/${documentId}`);
}

export async function getDocumentResult(
  documentId: string,
  params: { pagesLimit?: number; pagesOffset?: number } = {},
): Promise<DocumentResultResponse> {
  const qs = new URLSearchParams();
  if (params.pagesLimit !== undefined) {
    qs.set("pages_limit", String(params.pagesLimit));
  }
  if (params.pagesOffset !== undefined) {
    qs.set("pages_offset", String(params.pagesOffset));
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<DocumentResultResponse>(
    `/api/v1/documents/${documentId}/result${suffix}`,
  );
}

export async function patchDocumentResult(
  documentId: string,
  payload: PatchExtractionRequest,
): Promise<PatchResultResponse> {
  return apiFetch<PatchResultResponse>(`/api/v1/documents/${documentId}/result`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function reprocessDocument(
  documentId: string,
): Promise<ReprocessJobResponse> {
  return apiFetch<ReprocessJobResponse>(
    `/api/v1/documents/${documentId}/reprocess`,
    { method: "POST" },
  );
}

export async function reprocessFailedDocuments(
  limit?: number,
): Promise<ReprocessFailedResponse> {
  const suffix = limit !== undefined ? `?limit=${encodeURIComponent(String(limit))}` : "";
  return apiFetch<ReprocessFailedResponse>(
    `/api/v1/documents/reprocess-failed${suffix}`,
    { method: "POST" },
  );
}

export async function deleteDocument(documentId: string): Promise<void> {
  return apiFetch<void>(`/api/v1/documents/${documentId}`, {
    method: "DELETE",
  });
}

export async function listHistory(
  documentId: string,
): Promise<HistoryResponse[]> {
  return apiFetch<HistoryResponse[]>(`/api/v1/documents/${documentId}/history`);
}

export async function fetchDocumentFile(
  documentId: string,
  signal?: AbortSignal,
): Promise<{ blob: Blob; contentType: string }> {
  return apiFetchBlob(`/api/v1/documents/${documentId}/file`, signal);
}
