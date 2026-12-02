export type LeadSource = "email" | "form" | "dm" | "transcript";
export type LeadIntent = "SALES" | "PARTNERSHIP" | "SUPPORT" | "SPAM" | "UNKNOWN";
export type LeadUrgency = "HIGH" | "MEDIUM" | "LOW";
export type LeadStatus = "AUTO_QUALIFIED" | "NEEDS_REVIEW" | "APPROVED" | "REJECTED";
export type FilterStatus = "ALL" | LeadStatus;

export interface ExtractedLead {
  contact_name: string | null;
  email: string | null;
  company_name: string | null;
  company_domain: string | null;
  intent: LeadIntent;
  urgency: LeadUrgency;
  budget: string | null;
  summary: string;
  confidence_score: number;
  missing_fields: string[];
}

export interface EnrichmentResult {
  domain_valid: boolean;
  is_free_email: boolean;
  website_live: boolean;
  website_status_code: number | null;
  website_title: string | null;
  enrichment_errors: string[];
}

export interface IngestResponse {
  lead_id: string;
  status: LeadStatus;
  extracted: ExtractedLead;
  enrichment: EnrichmentResult;
  routing_reason: string;
  is_duplicate: boolean;
}

export interface WebhookDelivery {
  id: string;
  lead_id: string;
  target_url: string;
  trigger_event: string;
  status_code: number | null;
  success: boolean;
  response_body: string | null;
  error_message: string | null;
  attempt_number: number;
  created_at: string;
}

export interface LeadRecord {
  lead_id: string;
  source: string;
  raw_text: string;
  external_id: string | null;
  duplicate_count: number;
  status: LeadStatus;
  extracted: ExtractedLead;
  enrichment: EnrichmentResult;
  routing_reason: string;
  trace: Record<string, unknown>;
  webhook_deliveries: WebhookDelivery[];
  created_at: string;
  updated_at: string;
}

export interface LeadListResponse {
  leads: LeadRecord[];
  counts: Record<FilterStatus, number>;
}

export interface BatchRowStatus {
  row_number: number;
  source: string | null;
  external_id: string | null;
  lead_id: string | null;
  lead_status: string | null;
  outcome: "pending" | "created" | "duplicate" | "failed";
  error: string | null;
}

export interface BatchJob {
  batch_id: string;
  filename: string;
  total_rows: number;
  processed_rows: number;
  succeeded_rows: number;
  failed_rows: number;
  duplicate_rows: number;
  status: "PROCESSING" | "COMPLETED" | "FAILED";
  rows: BatchRowStatus[];
  created_at: string;
  completed_at: string | null;
}

export interface HealthStatus {
  status: string;
  gemini_configured: boolean;
  gemini_model: string;
  database_backend: string;
}
