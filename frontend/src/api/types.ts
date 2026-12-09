export type DocumentStatus =
  | "queued"
  | "processing"
  | "completed"
  | "failed"
  | "needs_review";

export type ExtractionMethod = "digital" | "ocr" | "spreadsheet";

export type IssueSeverity = "error" | "warning" | "info";

export type StageStatus =
  | "pending"
  | "started"
  | "succeeded"
  | "failed"
  | "retrying"
  | "skipped";

export type SearchMode = "hybrid" | "semantic" | "keyword";

export const EXTRACTED_FIELDS = [
  "invoice_number",
  "invoice_date",
  "supplier_name",
  "customer_name",
  "subtotal",
  "tax",
  "total",
  "currency",
  "line_items",
] as const;

export type ExtractedFieldName = (typeof EXTRACTED_FIELDS)[number];

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
}

export interface RegisterRequest {
  username: string;
  email: string;
  password: string;
  full_name?: string;
}

export interface UserResponse {
  id: string;
  username: string;
  email?: string | null;
  full_name?: string | null;
  role?: "admin" | "user" | string;
  is_active: boolean;
  created_at: string;
}

export interface DocumentResponse {
  id: string;
  owner_id?: string | null;
  original_filename: string;
  mime_type: string;
  size_bytes: number;
  sha256: string;
  status: DocumentStatus;
  page_count: number | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface StageProgressResponse {
  stage: string;
  status: StageStatus | string;
  attempt: number | null;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  error: string | null;
  details: Record<string, unknown>;
}

export interface DocumentDetailResponse extends DocumentResponse {
  progress_percent: number;
  is_dead_letter: boolean;
  stages: StageProgressResponse[];
}

export interface UploadedJobItem {
  job_id: string;
  document: DocumentResponse;
  duplicate_of: string[];
}

export interface MultiUploadResponse {
  jobs: UploadedJobItem[];
  total_uploaded: number;
}

export interface DocumentFilteredListResponse {
  items: DocumentResponse[];
  total: number;
  limit: number;
  offset: number;
}

export interface PageResponse {
  page_number: number;
  extraction_method: ExtractionMethod;
  ocr_confidence: number | null;
  extracted_text: string;
}

export interface LineItem {
  description: string | null;
  quantity: string | null;
  unit_price: string | null;
  amount: string | null;
}

export interface FieldConfidence {
  confidence: number;
  reason: string | null;
  evidence?: string | null;
}

export interface ExtractionResponse {
  id: string;
  document_id: string;
  version: number;
  invoice_number: string | null;
  invoice_date: string | null;
  supplier_name: string | null;
  customer_name: string | null;
  subtotal: string | null;
  tax: string | null;
  total: string | null;
  currency: string | null;
  line_items: LineItem[];
  field_confidences: Record<string, FieldConfidence>;
  is_manual_correction: boolean;
  corrected_by: string | null;
  created_at: string;
}

export interface ExtractionDetailResponse extends ExtractionResponse {
  raw_llm_prompt: string | null;
  raw_llm_output: string | null;
}

export interface ValidationIssueResponse {
  id: string;
  document_id: string;
  extraction_id: string | null;
  rule_code: string;
  severity: IssueSeverity;
  field: string | null;
  message: string;
  resolved: boolean;
  created_at: string;
}

export interface DocumentResultResponse {
  document: DocumentResponse;
  extraction: ExtractionDetailResponse | null;
  validation_issues: ValidationIssueResponse[];
  pages: PageResponse[];
  total_pages: number;
}

export interface PatchExtractionRequest {
  invoice_number?: string | null;
  invoice_date?: string | null;
  supplier_name?: string | null;
  customer_name?: string | null;
  subtotal?: string | null;
  tax?: string | null;
  total?: string | null;
  currency?: string | null;
  line_items?: LineItem[] | null;
  field_confidences?: Record<string, FieldConfidence> | null;
  correction_note?: string | null;
}

export interface PatchResultResponse {
  extraction: ExtractionResponse;
  document_status: DocumentStatus;
  issues: ValidationIssueResponse[];
  corrected_by: string;
  corrected_at: string;
}

export interface ReprocessJobResponse {
  document: DocumentResponse;
  job_id: string;
}

export interface ReprocessFailedResponse {
  requeued: ReprocessJobResponse[];
  total_requeued: number;
}

export interface HistoryResponse {
  id: string;
  stage: string;
  status: StageStatus;
  attempt: number;
  started_at: string;
  finished_at: string | null;
  duration_ms: number | null;
  error: string | null;
  details: Record<string, unknown>;
}

export interface SearchHitResponse {
  document_id: string;
  chunk_index: number;
  page_number: number | null;
  score: number;
  semantic_score: number | null;
  keyword_score: number | null;
  semantic_rank: number | null;
  keyword_rank: number | null;
  snippet: string;
  chunk_text: string;
}

export interface SearchResponse {
  query: string;
  mode: SearchMode;
  top_k: number;
  semantic_weight: number;
  keyword_weight: number;
  rrf_k: number;
  hits: SearchHitResponse[];
}

export interface DatabaseHealthCheck {
  status: "ok" | "error";
  latency_ms: number;
  pgvector_installed: boolean;
  error: string | null;
}

export interface RedisHealthCheck {
  status: "ok" | "error";
  latency_ms: number;
  error: string | null;
}

export interface WorkerHealthCheck {
  status: "ok" | "error";
  latency_ms: number;
  workers_online: number;
  workers: string[];
  error: string | null;
}

export interface LlmHealthCheck {
  status: "ok" | "not_configured" | "error";
  provider: string;
  model: string;
  configured: boolean;
  probe_mode: "config" | "live";
  latency_ms: number | null;
  error: string | null;
}

export interface V1HealthResponse {
  status: "ok" | "degraded";
  service: string;
  version: string;
  environment: string;
  checks: {
    database: DatabaseHealthCheck;
    redis: RedisHealthCheck;
    worker: WorkerHealthCheck;
    llm: LlmHealthCheck;
  };
}

export interface QueueStatsResponse {
  broker_ok: boolean;
  queued_tasks: number;
  dead_letter_tasks: number;
  dead_letter_queue_name: string;
  active_tasks: number;
  reserved_tasks: number;
  scheduled_tasks: number;
  workers_online: number;
  workers: string[];
  error: string | null;
}

export interface StageMetricResponse {
  stage: string;
  runs: number;
  succeeded: intOrNumber;
  failed: number;
  retrying: number;
  avg_duration_ms: number | null;
  p95_duration_ms: number | null;
}

type intOrNumber = number;

export interface RuleIssueCountResponse {
  rule_code: string;
  total: number;
  unresolved: number;
}

export interface MetricsResponse {
  documents_total: number;
  documents_by_status: Record<string, number>;
  dead_letter_documents: number;
  total_pages: number;
  total_extractions: number;
  manual_corrections: number;
  stages: StageMetricResponse[];
  validation_issues: RuleIssueCountResponse[];
}

export interface RuntimeConfigResponse {
  app_name: string;
  app_version: string;
  app_env: string;
  debug: boolean;
  log_level: string;
  log_format: string;
  api_port: number;
  api_key_configured: boolean;
  gemini_configured: boolean;
  llm_provider: string;
  gemini_model: string;
  gemini_use_vertexai: boolean;
  settings: Record<string, unknown>;
}

export type SseEventType = "stage" | "progress" | "complete" | "timeout" | "error";

export interface SseStagePayload {
  document_id: string;
  history_id: string;
  stage: string;
  status: string;
  attempt: number;
  duration_ms: number | null;
  error: string | null;
  details: Record<string, unknown>;
}

export interface SseProgressPayload {
  document_id: string;
  status: DocumentStatus;
  progress_percent: number;
  is_dead_letter: boolean;
  stages: StageProgressResponse[];
}

export interface SseCompletePayload {
  document_id: string;
  status: DocumentStatus;
  progress_percent: number;
  is_dead_letter: boolean;
  error_message: string | null;
}

export interface SseLogEntry {
  id: string;
  receivedAt: string;
  event: SseEventType;
  documentId: string;
  data: Record<string, unknown>;
}
