import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  Check,
  Clock,
  Globe,
  Mail,
  RefreshCw,
  ShieldAlert,
  X,
  XCircle,
} from "lucide-react";
import { retryWebhook, reviewLead } from "../api";
import type { ExtractedLead, LeadIntent, LeadRecord, LeadUrgency } from "../types";

interface Props {
  lead: LeadRecord | null;
  onClose: () => void;
  onUpdated: (updated: LeadRecord) => void;
}

export const LeadDrawer: React.FC<Props> = ({ lead, onClose, onUpdated }) => {
  const [form, setForm] = useState<ExtractedLead | null>(null);
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (lead) {
      setForm({ ...lead.extracted });
      setNote("");
      setError(null);
    } else {
      setForm(null);
    }
  }, [lead]);

  if (!lead || !form) return null;

  const canReview = lead.status === "NEEDS_REVIEW";

  async function handleReview(action: "APPROVE" | "REJECT") {
    if (!lead || !form) return;
    setError(null);
    setSaving(true);
    try {
      const updated = await reviewLead(lead.lead_id, {
        action,
        extracted: form,
        reviewer_note: note.trim() || undefined,
      });
      onUpdated(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to submit review.");
    } finally {
      setSaving(false);
    }
  }

  async function handleRetryWebhook() {
    if (!lead) return;
    setError(null);
    setRetrying(true);
    try {
      const updated = await retryWebhook(lead.lead_id);
      onUpdated(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to retry webhook.");
    } finally {
      setRetrying(false);
    }
  }

  const timestamps = (lead.trace?.timestamps as Record<string, string> | undefined) || {};
  const extractionMeta = (lead.trace?.extraction as Record<string, unknown> | undefined) || {};

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/40 backdrop-blur-[1px]">
      <div className="flex h-full w-full max-w-2xl flex-col bg-white shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
          <div>
            <div className="flex items-center gap-2">
              <span className="font-mono text-xs text-slate-500">{lead.lead_id}</span>
              <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
                {lead.source}
              </span>
              {lead.duplicate_count > 0 && (
                <span className="rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800">
                  +{lead.duplicate_count} duplicate{lead.duplicate_count > 1 ? "s" : ""}
                </span>
              )}
            </div>
            <h3 className="mt-1 text-base font-semibold text-slate-900">
              {lead.extracted.contact_name || lead.extracted.email || "Unidentified Lead"} —{" "}
              <span className="text-indigo-700">{lead.status}</span>
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="flex-1 space-y-6 overflow-y-auto p-6 text-sm">
          {error && (
            <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-medium text-rose-700">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              {error}
            </div>
          )}

          {/* Routing Reason */}
          <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
            <div className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Deterministic Routing Decision
            </div>
            <p className="mt-1 text-sm text-slate-800">{lead.routing_reason}</p>
          </div>

          {/* Raw Input */}
          <div>
            <div className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">
              Raw Inbound Message
            </div>
            <pre className="whitespace-pre-wrap rounded-lg border border-slate-200 bg-slate-50 p-3 font-sans text-xs leading-relaxed text-slate-800">
              {lead.raw_text}
            </pre>
          </div>

          {/* Extracted Fields (Editable when NEEDS_REVIEW) */}
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Extracted Fields {canReview ? "(Editable before approval)" : ""}
              </span>
              <span className="text-xs text-slate-500">
                Confidence: <strong>{Math.round(form.confidence_score * 100)}%</strong>
              </span>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block">
                <span className="text-xs font-medium text-slate-600">Contact Name</span>
                <input
                  disabled={!canReview}
                  value={form.contact_name ?? ""}
                  onChange={(e) => setForm({ ...form, contact_name: e.target.value || null })}
                  className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-xs disabled:bg-slate-50"
                />
              </label>
              <label className="block">
                <span className="text-xs font-medium text-slate-600">Email</span>
                <input
                  disabled={!canReview}
                  value={form.email ?? ""}
                  onChange={(e) => setForm({ ...form, email: e.target.value || null })}
                  className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-xs disabled:bg-slate-50"
                />
              </label>
              <label className="block">
                <span className="text-xs font-medium text-slate-600">Company Name</span>
                <input
                  disabled={!canReview}
                  value={form.company_name ?? ""}
                  onChange={(e) => setForm({ ...form, company_name: e.target.value || null })}
                  className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-xs disabled:bg-slate-50"
                />
              </label>
              <label className="block">
                <span className="text-xs font-medium text-slate-600">Company Domain</span>
                <input
                  disabled={!canReview}
                  value={form.company_domain ?? ""}
                  onChange={(e) => setForm({ ...form, company_domain: e.target.value || null })}
                  className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-xs disabled:bg-slate-50"
                />
              </label>
              <label className="block">
                <span className="text-xs font-medium text-slate-600">Intent</span>
                <select
                  disabled={!canReview}
                  value={form.intent}
                  onChange={(e) => setForm({ ...form, intent: e.target.value as LeadIntent })}
                  className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs disabled:bg-slate-50"
                >
                  <option value="SALES">SALES</option>
                  <option value="PARTNERSHIP">PARTNERSHIP</option>
                  <option value="SUPPORT">SUPPORT</option>
                  <option value="SPAM">SPAM</option>
                  <option value="UNKNOWN">UNKNOWN</option>
                </select>
              </label>
              <label className="block">
                <span className="text-xs font-medium text-slate-600">Urgency</span>
                <select
                  disabled={!canReview}
                  value={form.urgency}
                  onChange={(e) => setForm({ ...form, urgency: e.target.value as LeadUrgency })}
                  className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs disabled:bg-slate-50"
                >
                  <option value="HIGH">HIGH</option>
                  <option value="MEDIUM">MEDIUM</option>
                  <option value="LOW">LOW</option>
                </select>
              </label>
              <label className="block sm:col-span-2">
                <span className="text-xs font-medium text-slate-600">Budget</span>
                <input
                  disabled={!canReview}
                  value={form.budget ?? ""}
                  onChange={(e) => setForm({ ...form, budget: e.target.value || null })}
                  className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-xs disabled:bg-slate-50"
                />
              </label>
              <label className="block sm:col-span-2">
                <span className="text-xs font-medium text-slate-600">Summary</span>
                <textarea
                  rows={2}
                  disabled={!canReview}
                  value={form.summary}
                  onChange={(e) => setForm({ ...form, summary: e.target.value })}
                  className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-xs disabled:bg-slate-50"
                />
              </label>
            </div>

            {lead.extracted.missing_fields.length > 0 && (
              <p className="text-xs text-slate-500">
                Missing fields:{" "}
                <span className="font-mono text-slate-700">
                  {lead.extracted.missing_fields.join(", ")}
                </span>
              </p>
            )}

            {canReview && (
              <div className="space-y-3 rounded-lg border border-indigo-200 bg-indigo-50/60 p-3.5">
                <input
                  type="text"
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder="Optional reviewer note (saved to audit trace)..."
                  className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs"
                />
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => handleReview("APPROVE")}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-60"
                  >
                    <Check className="h-3.5 w-3.5" />
                    Approve & Dispatch Webhook
                  </button>
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => handleReview("REJECT")}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-60"
                  >
                    <XCircle className="h-3.5 w-3.5" />
                    Reject Lead
                  </button>
                </div>
              </div>
            )}
          </div>

          {/* Live Enrichment */}
          <div className="space-y-2">
            <div className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Live External Enrichment
            </div>
            <div className="grid gap-2 sm:grid-cols-2">
              <div className="flex items-center gap-2 rounded-lg border border-slate-200 p-2.5 text-xs">
                <Mail className="h-4 w-4 text-slate-500" />
                <div>
                  <div className="font-medium text-slate-800">
                    DNS/MX: {lead.enrichment.domain_valid ? "Valid" : "Invalid / Unverified"}
                  </div>
                  <div className="text-slate-500">
                    Free email provider: {lead.enrichment.is_free_email ? "Yes" : "No"}
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-2 rounded-lg border border-slate-200 p-2.5 text-xs">
                <Globe className="h-4 w-4 text-slate-500" />
                <div className="min-w-0">
                  <div className="font-medium text-slate-800">
                    Website: {lead.enrichment.website_live ? `Live (${lead.enrichment.website_status_code})` : "Not verified"}
                  </div>
                  <div className="truncate text-slate-500">
                    {lead.enrichment.website_title || "No HTML <title>"}
                  </div>
                </div>
              </div>
            </div>
            {lead.enrichment.enrichment_errors.length > 0 && (
              <div className="rounded-lg border border-amber-200 bg-amber-50 p-2.5 text-xs text-amber-900">
                <div className="mb-1 flex items-center gap-1 font-semibold">
                  <ShieldAlert className="h-3.5 w-3.5" />
                  Enrichment Notes / Errors
                </div>
                <ul className="list-disc pl-4 space-y-0.5">
                  {lead.enrichment.enrichment_errors.map((err, i) => (
                    <li key={i}>{err}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>

          {/* Outbound Webhook Deliveries */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Outbound Webhook Deliveries
              </span>
              <button
                type="button"
                disabled={retrying}
                onClick={handleRetryWebhook}
                className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
              >
                <RefreshCw className={`h-3 w-3 ${retrying ? "animate-spin" : ""}`} />
                Retry Webhook
              </button>
            </div>
            {lead.webhook_deliveries.length === 0 ? (
              <p className="text-xs text-slate-500">No webhook deliveries attempted yet.</p>
            ) : (
              <div className="space-y-2">
                {lead.webhook_deliveries.map((d) => (
                  <div
                    key={d.id}
                    className={`rounded-lg border p-2.5 text-xs ${
                      d.success ? "border-emerald-200 bg-emerald-50/50" : "border-rose-200 bg-rose-50/50"
                    }`}
                  >
                    <div className="flex items-center justify-between font-medium">
                      <span>
                        Attempt #{d.attempt_number} ({d.trigger_event}) → HTTP {d.status_code ?? "ERR"}
                      </span>
                      <span className="text-[11px] text-slate-500">
                        {new Date(d.created_at).toLocaleString()}
                      </span>
                    </div>
                    <div className="mt-0.5 truncate font-mono text-[11px] text-slate-600">
                      {d.target_url}
                    </div>
                    {d.error_message && <div className="mt-1 text-rose-700">{d.error_message}</div>}
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Execution Trace */}
          <div className="space-y-2">
            <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">
              <Clock className="h-3.5 w-3.5" />
              Pipeline Execution Trace
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs space-y-1.5">
              <div className="flex flex-wrap gap-x-4 gap-y-1 text-slate-700">
                <span>Model: <strong>{String(extractionMeta.model || "n/a")}</strong></span>
                <span>LLM Attempts: <strong>{String(extractionMeta.attempts ?? "n/a")}</strong></span>
                <span>LLM Latency: <strong>{String(extractionMeta.latency_ms ?? "n/a")}ms</strong></span>
                <span>Total: <strong>{String(lead.trace?.total_latency_ms ?? "n/a")}ms</strong></span>
              </div>
              <div className="grid gap-1 text-[11px] text-slate-600 sm:grid-cols-2">
                {Object.entries(timestamps).map(([k, v]) => (
                  <div key={k}>
                    <span className="font-mono">{k}:</span> {new Date(v).toLocaleTimeString()}
                  </div>
                ))}
              </div>
              <details className="pt-1">
                <summary className="cursor-pointer font-medium text-indigo-700">
                  View raw JSON trace
                </summary>
                <pre className="mt-2 max-h-48 overflow-auto rounded bg-slate-900 p-2.5 text-[11px] text-slate-100">
                  {JSON.stringify(
                    {
                      extracted: lead.extracted,
                      enrichment: lead.enrichment,
                      trace: lead.trace,
                    },
                    null,
                    2
                  )}
                </pre>
              </details>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
