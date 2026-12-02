import type {
  BatchJob,
  ExtractedLead,
  FilterStatus,
  HealthStatus,
  IngestResponse,
  LeadListResponse,
  LeadRecord,
  LeadSource,
} from "./types";

async function handleJson<T>(res: Response): Promise<T> {
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg =
      (data && (data.detail || data.error || data.message)) ||
      `Request failed with status ${res.status}`;
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return data as T;
}

export async function fetchHealth(): Promise<HealthStatus> {
  const res = await fetch("/api/health");
  return handleJson<HealthStatus>(res);
}

export async function fetchLeads(
  status: FilterStatus,
  query: string
): Promise<LeadListResponse> {
  const params = new URLSearchParams({ status, q: query });
  const res = await fetch(`/api/leads?${params.toString()}`);
  return handleJson<LeadListResponse>(res);
}

export async function ingestSingleLead(payload: {
  source: LeadSource;
  raw_text: string;
  external_id?: string;
}): Promise<IngestResponse> {
  const res = await fetch("/api/ingest", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<IngestResponse>(res);
}

export async function uploadCsvBatch(file: File): Promise<BatchJob> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch("/api/ingest/csv", {
    method: "POST",
    body: form,
  });
  return handleJson<BatchJob>(res);
}

export async function fetchBatchJob(batchId: string): Promise<BatchJob> {
  const res = await fetch(`/api/batches/${encodeURIComponent(batchId)}`);
  return handleJson<BatchJob>(res);
}

export async function reviewLead(
  leadId: string,
  payload: {
    action: "APPROVE" | "REJECT";
    extracted?: ExtractedLead;
    reviewer_note?: string;
  }
): Promise<LeadRecord> {
  const res = await fetch(`/api/leads/${encodeURIComponent(leadId)}/review`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<LeadRecord>(res);
}

export async function retryWebhook(leadId: string): Promise<LeadRecord> {
  const res = await fetch(`/api/leads/${encodeURIComponent(leadId)}/retry-webhook`, {
    method: "POST",
  });
  return handleJson<LeadRecord>(res);
}

export async function fetchWebhookSetting(): Promise<{ webhook_url: string }> {
  const res = await fetch("/api/settings/webhook");
  return handleJson<{ webhook_url: string }>(res);
}

export async function updateWebhookSetting(
  webhookUrl: string
): Promise<{ webhook_url: string }> {
  const res = await fetch("/api/settings/webhook", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ webhook_url: webhookUrl }),
  });
  return handleJson<{ webhook_url: string }>(res);
}

export function getExportCsvUrl(status: FilterStatus, query: string): string {
  const params = new URLSearchParams({ status, q: query });
  return `/api/leads/export?${params.toString()}`;
}
