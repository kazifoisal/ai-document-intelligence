import { apiFetch } from "./client";
import type { DocumentStatus, SearchMode, SearchResponse } from "./types";

export interface SearchParams {
  q: string;
  mode: SearchMode;
  topK: number;
  documentId?: string;
  status?: DocumentStatus | "";
  supplier?: string;
  invoiceNumber?: string;
  dateFrom?: string;
  dateTo?: string;
  minTotal?: string;
  maxTotal?: string;
  currency?: string;
}

export async function searchDocuments(
  params: SearchParams,
): Promise<SearchResponse> {
  const qs = new URLSearchParams({
    q: params.q,
    mode: params.mode,
    top_k: String(params.topK),
  });
  if (params.documentId?.trim()) {
    qs.set("document_id", params.documentId.trim());
  }
  if (params.status) {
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
  if (params.currency?.trim()) {
    qs.set("currency", params.currency.trim().toUpperCase());
  }
  return apiFetch<SearchResponse>(`/api/v1/search?${qs.toString()}`);
}
