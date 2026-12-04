import { buildApiUrl } from "./client";
import type { V1HealthResponse } from "./types";

export type { V1HealthResponse };

/**
 * Query the live backend /api/v1/health endpoint (DB, Redis, Celery worker, LLM).
 */
export async function fetchHealth(baseUrl?: string): Promise<V1HealthResponse> {
  const target = baseUrl
    ? `${baseUrl.replace(/\/$/, "")}/api/v1/health`
    : buildApiUrl("/api/v1/health");
  const response = await fetch(target, {
    headers: { Accept: "application/json" },
  });

  const payload = (await response.json()) as V1HealthResponse;
  if (!response.ok && payload.status !== "degraded") {
    throw new Error(`Health endpoint failed with HTTP ${response.status}`);
  }
  return payload;
}
