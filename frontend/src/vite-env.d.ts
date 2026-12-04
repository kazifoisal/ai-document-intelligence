/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_API_PROXY_TARGET?: string;
  readonly VITE_HEALTH_POLL_INTERVAL_MS?: string;
  readonly VITE_DOCUMENTS_POLL_INTERVAL_MS?: string;
  readonly VITE_DOCUMENTS_PAGE_SIZE?: string;
  readonly VITE_PAGES_PAGE_SIZE?: string;
  readonly VITE_SEARCH_DEFAULT_TOP_K?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
