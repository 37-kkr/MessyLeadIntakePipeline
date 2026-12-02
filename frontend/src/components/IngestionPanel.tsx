import React, { useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Copy,
  FileSpreadsheet,
  Loader2,
  Send,
  Sparkles,
  Terminal,
  Upload,
} from "lucide-react";
import { fetchBatchJob, ingestSingleLead, uploadCsvBatch } from "../api";
import type { BatchJob, IngestResponse, LeadSource } from "../types";

interface SamplePreset {
  label: string;
  badge: string;
  source: LeadSource;
  text: string;
}

const SAMPLE_PRESETS: SamplePreset[] = [
  {
    label: "FreightPulse (Messy Legit)",
    badge: "Auto-Qualify",
    source: "email",
    text: "fwd: hi!! got your contact from a friend. we run a 40-person logistics startup called FreightPulse (freightpulse.com) and our ops team is drowning in manual whatsapp orders. can we hop on a call this week? need to fix this before Q1. - Neha, neha@freightpulse.com",
  },
  {
    label: "Clinic AI (Free Email)",
    badge: "Needs Review",
    source: "form",
    text: "hey do u guys build custom ai agents? we might need one for our clinic soon, let me know pricing. reach me at doc.rahul99@gmail.com",
  },
  {
    label: "Follower Spam",
    badge: "Reject",
    source: "form",
    text: "BUY CHEAP FOLLOWERS NOW CLICK HERE!!!",
  },
];

interface Props {
  onIngested: () => void;
}

export const IngestionPanel: React.FC<Props> = ({ onIngested }) => {
  const [tab, setTab] = useState<"single" | "csv" | "webhook">("single");

  // Single lead state
  const [source, setSource] = useState<LeadSource>("email");
  const [rawText, setRawText] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [singleError, setSingleError] = useState<string | null>(null);
  const [singleResult, setSingleResult] = useState<IngestResponse | null>(null);

  // CSV batch state
  const [csvFile, setCsvFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [csvError, setCsvError] = useState<string | null>(null);
  const [batchJob, setBatchJob] = useState<BatchJob | null>(null);

  // Webhook snippet copy state
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!batchJob || batchJob.status !== "PROCESSING") return;
    const timer = window.setInterval(async () => {
      try {
        const latest = await fetchBatchJob(batchJob.batch_id);
        setBatchJob(latest);
        onIngested();
        if (latest.status !== "PROCESSING") {
          window.clearInterval(timer);
        }
      } catch {
        window.clearInterval(timer);
      }
    }, 750);
    return () => window.clearInterval(timer);
  }, [batchJob, onIngested]);

  async function handleSingleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setSingleError(null);
    setSingleResult(null);
    if (!rawText.trim()) {
      setSingleError("Please paste or select lead text before submitting.");
      return;
    }
    setSubmitting(true);
    try {
      const res = await ingestSingleLead({ source, raw_text: rawText });
      setSingleResult(res);
      onIngested();
    } catch (err) {
      setSingleError(err instanceof Error ? err.message : "Failed to ingest lead.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleCsvSubmit(e: React.FormEvent) {
    e.preventDefault();
    setCsvError(null);
    if (!csvFile) {
      setCsvError("Choose a .csv file first.");
      return;
    }
    setUploading(true);
    try {
      const job = await uploadCsvBatch(csvFile);
      setBatchJob(job);
      onIngested();
    } catch (err) {
      setCsvError(err instanceof Error ? err.message : "CSV upload failed.");
    } finally {
      setUploading(false);
    }
  }

  const origin = typeof window !== "undefined" ? window.location.origin : "https://your-app.onrender.com";
  const curlSnippet = `curl -X POST "${origin}/api/ingest" \\
  -H "Content-Type: application/json" \\
  -d '{
    "source": "email",
    "raw_text": "Hi, I'\''m Rohan from Acme Logistics (rohan@acmelogistics.io). Looking to automate invoice processing ASAP. Budget around $8k."
  }'`;

  return (
    <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-5 py-3">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-indigo-600" />
          <h2 className="text-sm font-semibold text-slate-900">Multi-Channel Lead Ingestion</h2>
        </div>
        <div className="flex rounded-lg bg-slate-100 p-1 text-xs font-medium">
          <button
            type="button"
            onClick={() => setTab("single")}
            className={`rounded-md px-3 py-1.5 transition ${
              tab === "single" ? "bg-white text-slate-900 shadow-sm" : "text-slate-600 hover:text-slate-900"
            }`}
          >
            Single Lead
          </button>
          <button
            type="button"
            onClick={() => setTab("csv")}
            className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 transition ${
              tab === "csv" ? "bg-white text-slate-900 shadow-sm" : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <FileSpreadsheet className="h-3.5 w-3.5" />
            Bulk CSV
          </button>
          <button
            type="button"
            onClick={() => setTab("webhook")}
            className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 transition ${
              tab === "webhook" ? "bg-white text-slate-900 shadow-sm" : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Terminal className="h-3.5 w-3.5" />
            Webhook API
          </button>
        </div>
      </div>

      <div className="p-5">
        {tab === "single" && (
          <form onSubmit={handleSingleSubmit} className="space-y-4">
            <div>
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-medium text-slate-500">Quick Sample Presets:</span>
                <div className="flex flex-wrap gap-2">
                  {SAMPLE_PRESETS.map((preset) => (
                    <button
                      key={preset.label}
                      type="button"
                      onClick={() => {
                        setSource(preset.source);
                        setRawText(preset.text);
                        setSingleError(null);
                      }}
                      className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-xs font-medium text-slate-700 transition hover:border-indigo-300 hover:bg-indigo-50 hover:text-indigo-700"
                    >
                      <span>{preset.label}</span>
                      <span className="rounded bg-white px-1.5 py-0.5 text-[10px] text-slate-500">
                        {preset.badge}
                      </span>
                    </button>
                  ))}
                </div>
              </div>

              <div className="grid gap-3 sm:grid-cols-4">
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-700">Source</label>
                  <select
                    value={source}
                    onChange={(e) => setSource(e.target.value as LeadSource)}
                    className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-100"
                  >
                    <option value="email">email</option>
                    <option value="form">form</option>
                    <option value="dm">dm</option>
                    <option value="transcript">transcript</option>
                  </select>
                </div>
                <div className="sm:col-span-3">
                  <label className="mb-1 block text-xs font-medium text-slate-700">
                    Unstructured Lead Text
                  </label>
                  <textarea
                    rows={3}
                    value={rawText}
                    onChange={(e) => setRawText(e.target.value)}
                    placeholder="Paste raw email, contact form note, Slack/WhatsApp DM, or call transcript..."
                    className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-100"
                  />
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex-1">
                {singleError && (
                  <p className="flex items-center gap-1.5 text-xs font-medium text-rose-600">
                    <AlertCircle className="h-4 w-4 shrink-0" />
                    {singleError}
                  </p>
                )}
                {singleResult && (
                  <p className="flex items-center gap-1.5 text-xs font-medium text-emerald-700">
                    <CheckCircle2 className="h-4 w-4 shrink-0" />
                    <span>
                      {singleResult.is_duplicate ? "Duplicate detected — returned existing lead " : "Processed lead "}
                      <code className="rounded bg-slate-100 px-1 py-0.5 text-slate-800">{singleResult.lead_id}</code>{" "}
                      → <strong>{singleResult.status}</strong> ({singleResult.routing_reason})
                    </span>
                  </p>
                )}
              </div>
              <button
                type="submit"
                disabled={submitting}
                className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white shadow-sm transition hover:bg-indigo-700 disabled:opacity-60"
              >
                {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
                {submitting ? "Extracting & Verifying..." : "Ingest & Triage"}
              </button>
            </div>
          </form>
        )}

        {tab === "csv" && (
          <div className="space-y-4">
            <form onSubmit={handleCsvSubmit} className="flex flex-wrap items-end gap-3">
              <div className="min-w-[240px] flex-1">
                <label className="mb-1 block text-xs font-medium text-slate-700">
                  CSV File (required columns: <code>source</code>, <code>raw_text</code>; optional: <code>external_id</code>)
                </label>
                <input
                  type="file"
                  accept=".csv,text/csv"
                  onChange={(e) => setCsvFile(e.target.files?.[0] || null)}
                  className="block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-700 file:mr-3 file:rounded-md file:border-0 file:bg-indigo-50 file:px-3 file:py-1 file:text-xs file:font-semibold file:text-indigo-700 hover:file:bg-indigo-100"
                />
              </div>
              <button
                type="submit"
                disabled={uploading}
                className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white shadow-sm transition hover:bg-indigo-700 disabled:opacity-60"
              >
                {uploading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
                {uploading ? "Uploading..." : "Process CSV Batch"}
              </button>
            </form>

            {csvError && (
              <p className="flex items-center gap-1.5 text-xs font-medium text-rose-600">
                <AlertCircle className="h-4 w-4 shrink-0" />
                {csvError}
              </p>
            )}

            {batchJob && (
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="font-semibold text-slate-800">
                    Batch <code>{batchJob.batch_id}</code> — {batchJob.filename} ({batchJob.status})
                  </div>
                  <div className="flex gap-3 text-slate-600">
                    <span>
                      Processed: <strong>{batchJob.processed_rows}/{batchJob.total_rows}</strong>
                    </span>
                    <span className="text-emerald-700">Created: <strong>{batchJob.succeeded_rows}</strong></span>
                    <span className="text-amber-700">Duplicates: <strong>{batchJob.duplicate_rows}</strong></span>
                    <span className="text-rose-700">Failed: <strong>{batchJob.failed_rows}</strong></span>
                  </div>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200">
                  <div
                    className="h-full bg-indigo-600 transition-all"
                    style={{
                      width: `${batchJob.total_rows ? Math.round((batchJob.processed_rows / batchJob.total_rows) * 100) : 0}%`,
                    }}
                  />
                </div>
                <div className="max-h-48 overflow-y-auto rounded border border-slate-200 bg-white">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 text-slate-500">
                      <tr>
                        <th className="px-3 py-1.5">Row</th>
                        <th className="px-3 py-1.5">Source</th>
                        <th className="px-3 py-1.5">Outcome</th>
                        <th className="px-3 py-1.5">Triage Status</th>
                        <th className="px-3 py-1.5">Details</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {batchJob.rows.map((r) => (
                        <tr key={r.row_number}>
                          <td className="px-3 py-1.5 font-mono text-slate-600">#{r.row_number}</td>
                          <td className="px-3 py-1.5">{r.source || "—"}</td>
                          <td className="px-3 py-1.5">
                            <span
                              className={`inline-block rounded px-1.5 py-0.5 text-[11px] font-medium ${
                                r.outcome === "created"
                                  ? "bg-emerald-50 text-emerald-700"
                                  : r.outcome === "duplicate"
                                  ? "bg-amber-50 text-amber-700"
                                  : r.outcome === "failed"
                                  ? "bg-rose-50 text-rose-700"
                                  : "bg-slate-100 text-slate-600"
                              }`}
                            >
                              {r.outcome}
                            </span>
                          </td>
                          <td className="px-3 py-1.5 font-medium text-slate-700">{r.lead_status || "—"}</td>
                          <td className="px-3 py-1.5 text-slate-600">{r.error || r.lead_id || "Queued"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        )}

        {tab === "webhook" && (
          <div className="space-y-3">
            <p className="text-xs text-slate-600">
              Send JSON directly to <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-slate-800">POST {origin}/api/ingest</code> without authentication.
            </p>
            <div className="relative rounded-lg bg-slate-900 p-3 text-xs text-slate-100">
              <button
                type="button"
                onClick={() => {
                  navigator.clipboard.writeText(curlSnippet);
                  setCopied(true);
                  window.setTimeout(() => setCopied(false), 1800);
                }}
                className="absolute right-2.5 top-2.5 inline-flex items-center gap-1 rounded bg-slate-800 px-2 py-1 text-[11px] text-slate-200 hover:bg-slate-700"
              >
                <Copy className="h-3 w-3" />
                {copied ? "Copied" : "Copy"}
              </button>
              <pre className="overflow-x-auto pr-16 font-mono leading-relaxed">{curlSnippet}</pre>
            </div>
          </div>
        )}
      </div>
    </section>
  );
};
