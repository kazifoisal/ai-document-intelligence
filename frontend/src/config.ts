/**
 * Typed frontend runtime configuration loaded from Vite environment variables.
 * All defaults mirror .env.example.
 */
export interface FrontendConfig {
  apiBaseUrl: string;
  healthPollIntervalMs: number;
  documentsPollIntervalMs: number;
  documentsPageSize: number;
  pagesPageSize: number;
  searchDefaultTopK: number;
}

function parsePositiveInt(raw: string | undefined, fallback: number): number {
  if (!raw) return fallback;
  const parsed = Number.parseInt(raw, 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : fallback;
}

export const frontendConfig: FrontendConfig = {
  apiBaseUrl: (import.meta.env.VITE_API_BASE_URL || "/api").replace(/\/$/, ""),
  healthPollIntervalMs: parsePositiveInt(
    import.meta.env.VITE_HEALTH_POLL_INTERVAL_MS,
    15000,
  ),
  documentsPollIntervalMs: parsePositiveInt(
    import.meta.env.VITE_DOCUMENTS_POLL_INTERVAL_MS,
    3000,
  ),
  documentsPageSize: parsePositiveInt(
    import.meta.env.VITE_DOCUMENTS_PAGE_SIZE,
    20,
  ),
  pagesPageSize: parsePositiveInt(
    import.meta.env.VITE_PAGES_PAGE_SIZE,
    5,
  ),
  searchDefaultTopK: parsePositiveInt(
    import.meta.env.VITE_SEARCH_DEFAULT_TOP_K,
    10,
  ),
};
