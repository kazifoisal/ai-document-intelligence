import { buildApiUrl, getAuthHeaders, notifyUnauthorized } from "./client";
import type { SseEventType, SseLogEntry } from "./types";

export interface SubscribeDocumentEventsCallbacks {
  onOpen?: () => void;
  onEvent: (entry: SseLogEntry) => void;
  onError?: (err: Error) => void;
  onClose?: () => void;
}

let eventCounter = 0;

function parseSseFrame(
  rawFrame: string,
  documentId: string,
): SseLogEntry | null {
  const lines = rawFrame.split(/\r?\n/);
  let eventType: SseEventType = "progress";
  const dataLines: string[] = [];

  for (const line of lines) {
    if (!line || line.startsWith(":")) {
      continue;
    }
    if (line.startsWith("event:")) {
      const candidate = line.slice("event:".length).trim();
      if (
        candidate === "stage" ||
        candidate === "progress" ||
        candidate === "complete" ||
        candidate === "timeout" ||
        candidate === "error"
      ) {
        eventType = candidate;
      }
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice("data:".length).trimStart());
    }
  }

  if (dataLines.length === 0) {
    return null;
  }

  const rawData = dataLines.join("\n");
  let parsed: Record<string, unknown>;
  try {
    const value: unknown = JSON.parse(rawData);
    parsed =
      value && typeof value === "object" && !Array.isArray(value)
        ? (value as Record<string, unknown>)
        : { raw: rawData };
  } catch {
    parsed = { raw: rawData };
  }

  eventCounter += 1;
  return {
    id: `${documentId}-${eventCounter}-${Date.now()}`,
    receivedAt: new Date().toISOString(),
    event: eventType,
    documentId,
    data: parsed,
  };
}

export function subscribeDocumentEvents(
  documentId: string,
  callbacks: SubscribeDocumentEventsCallbacks,
): () => void {
  const controller = new AbortController();
  let cancelled = false;

  async function run() {
    try {
      const response = await fetch(
        buildApiUrl(`/api/v1/documents/${documentId}/events`),
        {
          headers: {
            ...getAuthHeaders(),
            Accept: "text/event-stream",
          },
          signal: controller.signal,
        },
      );

      if (!response.ok) {
        if (response.status === 401) {
          notifyUnauthorized();
        }
        throw new Error(`Event stream failed with HTTP ${response.status}`);
      }

      if (!cancelled && callbacks.onOpen) {
        callbacks.onOpen();
      }

      const reader = response.body?.getReader();
      if (!reader) {
        if (!cancelled && callbacks.onClose) {
          callbacks.onClose();
        }
        return;
      }

      const decoder = new TextDecoder();
      let buffer = "";

      while (!cancelled) {
        const { done, value } = await reader.read();
        if (done) {
          break;
        }
        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split(/\r?\n\r?\n/);
        buffer = frames.pop() ?? "";
        for (const frame of frames) {
          if (cancelled) break;
          const entry = parseSseFrame(frame, documentId);
          if (entry) {
            callbacks.onEvent(entry);
          }
        }
      }

      if (!cancelled && buffer.trim()) {
        const trailing = parseSseFrame(buffer, documentId);
        if (trailing) {
          callbacks.onEvent(trailing);
        }
      }

      if (!cancelled && callbacks.onClose) {
        callbacks.onClose();
      }
    } catch (err) {
      if (cancelled || (err instanceof DOMException && err.name === "AbortError")) {
        return;
      }
      if (callbacks.onError) {
        callbacks.onError(err instanceof Error ? err : new Error(String(err)));
      }
    }
  }

  void run();

  return () => {
    cancelled = true;
    controller.abort();
  };
}
