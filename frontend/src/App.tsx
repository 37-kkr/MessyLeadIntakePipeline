import React, { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Download,
  ExternalLink,
  RefreshCw,
  Search,
  Settings,
  Webhook,
} from "lucide-react";
import {
  fetchHealth,
  fetchLeads,
  fetchWebhookSetting,
  getExportCsvUrl,
  updateWebhookSetting,
} from "./api";
import { IngestionPanel } from "./components/IngestionPanel";
import { LeadDrawer } from "./components/LeadDrawer";
import type { FilterStatus, HealthStatus, LeadRecord, LeadStatus } from "./types";

const FILTER_TABS: { key: FilterStatus; label: string }[] = [
  { key: "ALL", label: "All" },
  { key: "AUTO_QUALIFIED", label: "Auto-Qualified" },
  { key: "NEEDS_REVIEW", label: "Needs Review" },
  { key: "APPROVED", label: "Approved" },
  { key: "REJECTED", label: "Rejected" },
];

const STATUS_BADGE: Record<LeadStatus, string> = {
  AUTO_QUALIFIED: "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200",
  NEEDS_REVIEW: "bg-amber-50 text-amber-800 ring-1 ring-amber-200",
  APPROVED: "bg-indigo-50 text-indigo-700 ring-1 ring-indigo-200",
  REJECTED: "bg-rose-50 text-rose-700 ring-1 ring-rose-200",
};

export default function App() {
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [statusFilter, setStatusFilter] = useState<FilterStatus>("ALL");
  const [searchQuery, setSearchQuery] = useState("");
  const [leads, setLeads] = useState<LeadRecord[]>([]);
  const [counts, setCounts] = useState<Record<FilterStatus, number>>({
    ALL: 0,
    AUTO_QUALIFIED: 0,
    NEEDS_REVIEW: 0,
    APPROVED: 0,
    REJECTED: 0,
  });
  const [loading, setLoading] = useState(true);
  const [selectedLead, setSelectedLead] = useState<LeadRecord | null>(null);

  // Outbound webhook settings
  const [webhookUrl, setWebhookUrl] = useState("");
  const [savingWebhook, setSavingWebhook] = useState(false);
  const [webhookMsg, setWebhookMsg] = useState<string | null>(null);
  const [webhookErr, setWebhookErr] = useState<string | null>(null);

  const loadLeads = useCallback(async () => {
    try {
      const data = await fetchLeads(statusFilter, searchQuery);
      setLeads(data.leads);
      setCounts(data.counts);
      setSelectedLead((prev) =>
        prev ? data.leads.find((item) => item.lead_id === prev.lead_id) || prev : null
      );
    } catch {
      // Keep current list visible if transient error occurs
    } finally {
      setLoading(false);
    }
  }, [statusFilter, searchQuery]);

  useEffect(() => {
    fetchHealth().then(setHealth).catch(() => null);
    fetchWebhookSetting()
      .then((res) => setWebhookUrl(res.webhook_url))
      .catch(() => null);
  }, []);

  useEffect(() => {
    loadLeads();
  }, [loadLeads]);

  async function handleSaveWebhook(e: React.FormEvent) {
    e.preventDefault();
    setWebhookMsg(null);
    setWebhookErr(null);
    setSavingWebhook(true);
    try {
      const res = await updateWebhookSetting(webhookUrl);
      setWebhookUrl(res.webhook_url);
      setWebhookMsg(res.webhook_url ? "Outbound webhook saved." : "Outbound webhook cleared.");
    } catch (err) {
      setWebhookErr(err instanceof Error ? err.message : "Failed to save webhook URL.");
    } finally {
      setSavingWebhook(false);
    }
  }

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-4 py-4 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-indigo-600 text-white shadow-sm">
              <Activity className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-bold tracking-tight text-slate-900">
                LeadPulse Intake &amp; Triage Pipeline
              </h1>
              <p className="text-xs text-slate-500">
                LLM Extraction · Live DNS/MX &amp; HTTP Enrichment · Deterministic Routing · Open Webhook
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs">
            {health && (
              <span
                className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 font-medium ${
                  health.gemini_configured
                    ? "bg-emerald-50 text-emerald-700"
                    : "bg-amber-50 text-amber-800"
                }`}
              >
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    health.gemini_configured ? "bg-emerald-500" : "bg-amber-500"
                  }`}
                />
                {health.gemini_configured ? `Gemini (${health.gemini_model})` : "Gemini Key Missing (Fallback Mode)"}
              </span>
            )}
            <span className="rounded-full bg-slate-100 px-2.5 py-1 font-medium text-slate-600">
              DB: {health?.database_backend ?? "..."}
            </span>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-6 px-4 py-6 sm:px-6">
        {/* Outbound Webhook Configuration Bar */}
        <section className="rounded-xl border border-slate-200 bg-white px-5 py-3.5 shadow-sm">
          <form onSubmit={handleSaveWebhook} className="flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-2 text-xs font-semibold text-slate-700">
              <Webhook className="h-4 w-4 text-indigo-600" />
              <span>Outbound Webhook URL</span>
            </div>
            <input
              type="url"
              value={webhookUrl}
              onChange={(e) => setWebhookUrl(e.target.value)}
              placeholder="https://webhook.site/... or Slack / Discord webhook URL"
              className="min-w-[260px] flex-1 rounded-lg border border-slate-300 px-3 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-100"
            />
            <button
              type="submit"
              disabled={savingWebhook}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-slate-50 px-3 py-1.5 text-xs font-semibold text-slate-800 hover:bg-slate-100 disabled:opacity-60"
            >
              <Settings className="h-3.5 w-3.5" />
              {savingWebhook ? "Saving..." : "Save Webhook"}
            </button>
            {webhookMsg && <span className="text-xs font-medium text-emerald-700">{webhookMsg}</span>}
            {webhookErr && <span className="text-xs font-medium text-rose-600">{webhookErr}</span>}
          </form>
        </section>

        {/* Multi-channel ingestion */}
        <IngestionPanel onIngested={loadLeads} />

        {/* Triage Dashboard */}
        <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5">
            <div className="flex flex-wrap gap-1.5">
              {FILTER_TABS.map((t) => {
                const active = statusFilter === t.key;
                return (
                  <button
                    key={t.key}
                    type="button"
                    onClick={() => setStatusFilter(t.key)}
                    className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                      active
                        ? "bg-indigo-600 text-white shadow-sm"
                        : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                    }`}
                  >
                    <span>{t.label}</span>
                    <span
                      className={`rounded-full px-1.5 py-0.5 text-[10px] ${
                        active ? "bg-indigo-500 text-white" : "bg-white text-slate-700"
                      }`}
                    >
                      {counts[t.key] ?? 0}
                    </span>
                  </button>
                );
              })}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search leads..."
                  className="w-48 rounded-lg border border-slate-300 py-1.5 pl-8 pr-3 text-xs focus:border-indigo-500 focus:outline-none"
                />
              </div>
              <button
                type="button"
                onClick={loadLeads}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                Refresh
              </button>
              <a
                href={getExportCsvUrl(statusFilter, searchQuery)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                <Download className="h-3.5 w-3.5" />
                Export CSV
              </a>
            </div>
          </div>

          {loading ? (
            <div className="p-10 text-center text-sm text-slate-500">Loading leads...</div>
          ) : leads.length === 0 ? (
            <div className="p-10 text-center text-sm text-slate-500">
              No leads match the current filter. Submit a sample preset above or POST to <code>/api/ingest</code>.
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-200 bg-slate-50 text-slate-500">
                  <tr>
                    <th className="px-4 py-2.5 font-semibold">Status</th>
                    <th className="px-4 py-2.5 font-semibold">Lead &amp; Company</th>
                    <th className="px-4 py-2.5 font-semibold">Intent / Urgency</th>
                    <th className="px-4 py-2.5 font-semibold">Verification</th>
                    <th className="px-4 py-2.5 font-semibold">Summary</th>
                    <th className="px-4 py-2.5 font-semibold text-right">Inspect</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {leads.map((lead) => (
                    <tr
                      key={lead.lead_id}
                      onClick={() => setSelectedLead(lead)}
                      className="cursor-pointer transition hover:bg-indigo-50/40"
                    >
                      <td className="px-4 py-3 whitespace-nowrap">
                        <span
                          className={`inline-block rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                            STATUS_BADGE[lead.status]
                          }`}
                        >
                          {lead.status}
                        </span>
                        <div className="mt-1 flex items-center gap-1.5 text-[11px] text-slate-400">
                          <span>{lead.source}</span>
                          {lead.duplicate_count > 0 && (
                            <span className="rounded bg-amber-100 px-1 text-amber-800">
                              +{lead.duplicate_count} dup
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="px-4 py-3">
                        <div className="font-semibold text-slate-900">
                          {lead.extracted.contact_name || "Unknown Contact"}
                        </div>
                        <div className="text-slate-600">{lead.extracted.email || "No email"}</div>
                        <div className="text-[11px] text-slate-500">
                          {lead.extracted.company_name || lead.extracted.company_domain || "No company"}
                        </div>
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        <span className="rounded bg-slate-100 px-2 py-0.5 font-medium text-slate-800">
                          {lead.extracted.intent}
                        </span>
                        <span className="ml-1.5 text-[11px] text-slate-500">
                          {lead.extracted.urgency} ({Math.round(lead.extracted.confidence_score * 100)}%)
                        </span>
                        {lead.extracted.budget && (
                          <div className="mt-1 text-[11px] font-medium text-emerald-700">
                            Budget: {lead.extracted.budget}
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        <div className="flex flex-wrap gap-1">
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                              lead.enrichment.domain_valid
                                ? "bg-emerald-50 text-emerald-700"
                                : "bg-slate-100 text-slate-500"
                            }`}
                          >
                            {lead.enrichment.domain_valid ? "DNS/MX OK" : "No DNS"}
                          </span>
                          {lead.enrichment.is_free_email && (
                            <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-700">
                              Free Email
                            </span>
                          )}
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                              lead.enrichment.website_live
                                ? "bg-emerald-50 text-emerald-700"
                                : "bg-slate-100 text-slate-500"
                            }`}
                          >
                            {lead.enrichment.website_live
                              ? `Web ${lead.enrichment.website_status_code}`
                              : "Web Unverified"}
                          </span>
                        </div>
                      </td>
                      <td className="max-w-xs px-4 py-3 text-slate-600">
                        <p className="line-clamp-2">{lead.extracted.summary}</p>
                      </td>
                      <td className="px-4 py-3 text-right whitespace-nowrap">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setSelectedLead(lead);
                          }}
                          className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2.5 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-50"
                        >
                          <span>{lead.status === "NEEDS_REVIEW" ? "Review" : "Trace"}</span>
                          <ExternalLink className="h-3 w-3" />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </main>

      <LeadDrawer
        lead={selectedLead}
        onClose={() => setSelectedLead(null)}
        onUpdated={(updated) => {
          setSelectedLead(updated);
          loadLeads();
        }}
      />
    </div>
  );
}
