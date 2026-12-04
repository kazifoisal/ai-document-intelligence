import { frontendConfig } from "../config";

const TOKEN_STORAGE_KEY = "docintel_access_token";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly retryAfter?: number;

  constructor(status: number, code: string, message: string, retryAfter?: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

let unauthorizedHandler: (() => void) | null = null;

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

export function notifyUnauthorized(): void {
  if (unauthorizedHandler) {
    unauthorizedHandler();
  }
}

export function getStoredToken(): string | null {
  try {
    return window.sessionStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string): void {
  try {
    window.sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
  } catch {
    // ignore storage errors in restricted environments
  }
}

export function clearStoredToken(): void {
  try {
    window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // ignore storage errors
  }
}

export function buildApiUrl(path: string): string {
  return `${frontendConfig.apiBaseUrl}${path.startsWith("/") ? path : `/${path}`}`;
}

export function getAuthHeaders(): Record<string, string> {
  const token = getStoredToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

interface ParsedErrorDetail {
  code: string;
  message: string;
}

function parseErrorPayload(status: number, body: unknown): ParsedErrorDetail {
  if (body && typeof body === "object") {
    const top = body as { code?: unknown; message?: unknown; detail?: unknown };
    if (typeof top.code === "string" && typeof top.message === "string") {
      return { code: top.code, message: top.message };
    }
  }
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (detail && typeof detail === "object" && !Array.isArray(detail)) {
      const d = detail as { code?: unknown; message?: unknown };
      return {
        code: typeof d.code === "string" ? d.code : `http_${status}`,
        message: typeof d.message === "string" ? d.message : `Request failed (HTTP ${status})`,
      };
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const messages = detail
        .map((item) => {
          if (item && typeof item === "object" && "msg" in item) {
            const loc = Array.isArray((item as { loc?: unknown }).loc)
              ? (item as { loc: unknown[] }).loc.slice(1).join(".")
              : "";
            const msg = String((item as { msg: unknown }).msg);
            return loc ? `${loc}: ${msg}` : msg;
          }
          return String(item);
        })
        .join("; ");
      return { code: "validation_error", message: messages };
    }
    if (typeof detail === "string") {
      return { code: `http_${status}`, message: detail };
    }
  }
  return { code: `http_${status}`, message: `Request failed (HTTP ${status})` };
}

export function parseApiErrorResponse(
  status: number,
  body: unknown,
  retryAfterHeader?: string | null,
): ApiError {
  const parsed = parseErrorPayload(status, body);
  const retryAfter = retryAfterHeader ? Number.parseInt(retryAfterHeader, 10) : undefined;
  return new ApiError(
    status,
    parsed.code,
    parsed.message,
    Number.isFinite(retryAfter) ? retryAfter : undefined,
  );
}

export interface ApiFetchOptions extends RequestInit {
  skipAuth?: boolean;
}

async function readResponsePayload(response: Response): Promise<unknown> {
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    return response.json();
  }
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return { detail: text };
  }
}

export async function apiFetch<T>(
  path: string,
  options: ApiFetchOptions = {},
): Promise<T> {
  const { skipAuth = false, headers: rawHeaders, ...rest } = options;
  const headers = new Headers(rawHeaders);
  if (!headers.has("Accept")) {
    headers.set("Accept", "application/json");
  }
  if (!skipAuth) {
    const auth = getAuthHeaders();
    if (auth.Authorization && !headers.has("Authorization")) {
      headers.set("Authorization", auth.Authorization);
    }
  }

  const response = await fetch(buildApiUrl(path), { ...rest, headers });

  if (response.status === 204) {
    return undefined as T;
  }

  const body = await readResponsePayload(response);

  if (!response.ok) {
    if (response.status === 401 && !skipAuth) {
      notifyUnauthorized();
    }
    throw parseApiErrorResponse(
      response.status,
      body,
      response.headers.get("Retry-After"),
    );
  }

  return body as T;
}

export async function apiFetchBlob(
  path: string,
  signal?: AbortSignal,
): Promise<{ blob: Blob; contentType: string }> {
  const headers = new Headers(getAuthHeaders());
  const response = await fetch(buildApiUrl(path), { headers, signal });
  if (!response.ok) {
    if (response.status === 401) {
      notifyUnauthorized();
    }
    const body = await readResponsePayload(response);
    throw parseApiErrorResponse(
      response.status,
      body,
      response.headers.get("Retry-After"),
    );
  }
  const blob = await response.blob();
  const contentType = response.headers.get("content-type") || blob.type || "application/octet-stream";
  return { blob, contentType };
}
