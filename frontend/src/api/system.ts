import { apiFetch } from "./client";
import type {
  MetricsResponse,
  QueueStatsResponse,
  RuntimeConfigResponse,
} from "./types";

export async function fetchRuntimeConfig(): Promise<RuntimeConfigResponse> {
  return apiFetch<RuntimeConfigResponse>("/api/v1/config");
}

export async function fetchQueueStats(): Promise<QueueStatsResponse> {
  return apiFetch<QueueStatsResponse>("/api/v1/queue/stats");
}

export async function fetchMetrics(): Promise<MetricsResponse> {
  return apiFetch<MetricsResponse>("/api/v1/metrics");
}
