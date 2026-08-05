import Decimal from "decimal.js";
import type { Capabilities, ChartResponse, LegacyCandidate, LegacyFolder, LegacyImportResponse, RunDraft, RunRecord, ValidationResponse } from "./types";

const apiBase = import.meta.env.VITE_API_BASE ?? "";

let csrfToken: string | null = null;
let csrfHeader = "x-hlbt-csrf-token";

export async function bootstrapSession(): Promise<{ capabilities: Capabilities }> {
  const payload = await request<{ csrf_token: string; csrf_header: string; capabilities: Capabilities }>("/api/v1/session");
  csrfToken = payload.csrf_token;
  csrfHeader = payload.csrf_header;
  return { capabilities: payload.capabilities };
}

export async function validateRun(draft: RunDraft): Promise<ValidationResponse> {
  return request("/api/v1/runs/validate", { method: "POST", body: draft });
}

export async function createRun(draft: RunDraft): Promise<{ execution_id: string; status: string; display_command: string }> {
  return request("/api/v1/runs", { method: "POST", body: draft });
}

export async function listRuns(): Promise<{ runs: RunRecord[]; next_cursor?: string | null }> {
  return request("/api/v1/runs");
}

export async function getLegacyCandidates(folder?: string): Promise<{
  runs: LegacyCandidate[];
  folders: LegacyFolder[];
  folder: string;
  parent_folder?: string | null;
  import_root: string;
  message?: string;
}> {
  const query = folder ? `?folder=${encodeURIComponent(folder)}` : "";
  return request(`/api/v1/legacy/candidates${query}`);
}

export async function importLegacyRuns(sourceKeys?: string[], folder?: string): Promise<LegacyImportResponse> {
  return request("/api/v1/legacy/import", {
    method: "POST",
    body: { ...(sourceKeys?.length ? { source_keys: sourceKeys } : {}), ...(folder ? { folder } : {}) }
  });
}

export async function getRun(executionId: string): Promise<RunRecord> {
  return request(`/api/v1/runs/${executionId}`);
}

export async function getCloneDraft(executionId: string): Promise<RunDraft & { copied_from_execution_id: string }> {
  return request(`/api/v1/runs/${executionId}/clone-draft`);
}

export async function getChart(executionId: string): Promise<ChartResponse> {
  return request(`/api/v1/runs/${executionId}/chart`);
}

export async function saveComment(executionId: string, body: string): Promise<unknown> {
  return request(`/api/v1/runs/${executionId}/comments`, { method: "POST", body: { body } });
}

export async function createDeleteIntent(executionId: string): Promise<{ token: string; expires_at_ms: number }> {
  return request(`/api/v1/runs/${executionId}/delete-intent`, { method: "POST", body: {} });
}

export async function deleteRun(executionId: string, token: string): Promise<void> {
  await request(`/api/v1/runs/${executionId}`, { method: "DELETE", body: { token } });
}

export async function uploadSeries(executionId: string, name: string, unit: string, file: File): Promise<unknown> {
  const params = new URLSearchParams({ name, unit });
  return request(`/api/v1/runs/${executionId}/series?${params.toString()}`, { method: "POST", raw: file, contentType: "text/csv" });
}

type RequestOptions = {
  method?: string;
  body?: unknown;
  raw?: BodyInit;
  contentType?: string;
};

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = {};
  const method = options.method ?? "GET";
  let body: BodyInit | undefined;
  if (options.raw) {
    body = options.raw;
    if (options.contentType) headers["content-type"] = options.contentType;
  } else if (options.body !== undefined) {
    headers["content-type"] = "application/json";
    body = JSON.stringify(options.body);
  }
  if (method !== "GET" && csrfToken) {
    headers[csrfHeader] = csrfToken;
  }
  const response = await fetch(`${apiBase}${path}`, { method, headers, body });
  if (response.status === 204) {
    return undefined as T;
  }
  const contentType = response.headers.get("content-type") ?? "";
  const payload = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) {
    const message = typeof payload === "string" ? payload : payload.message ?? "Request failed";
    throw new Error(message);
  }
  return payload as T;
}

export function formatDecimal(value: unknown, places = 4): string {
  if (value === null || value === undefined || value === "") return "-";
  try {
    return new Decimal(String(value)).toDecimalPlaces(places, Decimal.ROUND_HALF_UP).toFixed(places);
  } catch {
    return String(value);
  }
}

export function utc(value?: number | null): string {
  if (!value) return "-";
  return new Date(value).toISOString().replace(".000Z", "Z");
}
