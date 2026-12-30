/**
 * Pure state, validation, slug, and formatting helpers for Crashwarden's triage UI.
 * Tested directly under Node with 100% branch/line/function coverage.
 */

/** @type {readonly string[]} */
export const VERDICTS = Object.freeze([
  "open-lead",
  "candidate",
  "filed",
  "fixed-upstream",
  "ours",
  "not-worth-reporting",
]);

const SIGNATURE_RE = /^[0-9a-f]{12}$/;
const LEAD_RE = /^[0-9a-f]{16}$/;
const SLUG_RE = /^[a-z0-9][a-z0-9-]*$/;
const BUCKET_RE = /^[a-z][a-z-]{0,63}$/;
const MAX_SLUG_LEN = 64;

/**
 * @typedef {object} WaitingItem
 * @property {string} signature
 * @property {string} process
 * @property {number} reports
 * @property {number | null} [grew_from]
 * @property {string | null} [last]
 * @property {string | null} [size]
 * @property {string | null} [severity]
 * @property {string | null} [party]
 * @property {string | null} [party_label]
 * @property {string | null} [error]
 */

/**
 * @typedef {object} RecordFormInput
 * @property {string} signature
 * @property {string} verdict
 * @property {string} entry
 * @property {string} label
 * @property {string} summary
 * @property {string} link
 */

/**
 * @typedef {object} RecordValidationResult
 * @property {boolean} ok
 * @property {string} [error]
 * @property {{ action: string, signature: string, verdict: string, entry: string, label: string, summary: string, link: string }} [payload]
 */

/**
 * Suggest a lowercase hyphenated slug from a process name and short error text.
 * @param {string} processName
 * @param {string} errorText
 * @returns {string}
 */
export function suggestSlug(processName, errorText) {
  const combined = `${processName} ${errorText}`
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  if (!combined) {
    return "crash-finding";
  }
  return combined.slice(0, MAX_SLUG_LEN).replace(/-+$/g, "");
}

/**
 * Filter waiting signatures by case-insensitive substring across key fields.
 * @param {readonly WaitingItem[]} items
 * @param {string} query
 * @returns {WaitingItem[]}
 */
export function filterWaiting(items, query) {
  const needle = query.trim().toLowerCase();
  if (!needle) {
    return [...items];
  }
  return items.filter((item) => {
    const haystack = [
      item.process,
      item.error ?? "",
      item.signature,
      item.severity ?? item.size ?? "",
      item.party ?? "",
      item.party_label ?? "",
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(needle);
  });
}

/**
 * Map a CVSS-style severity label to its CSS badge class list.
 * @param {string | null | undefined} severity
 * @returns {string}
 */
export function severityBadgeClass(severity) {
  const key = (severity ?? "").trim().toLowerCase();
  if (
    key === "critical" ||
    key === "high" ||
    key === "medium" ||
    key === "low"
  ) {
    return `badge badge-sev-${key}`;
  }
  return "badge";
}

/**
 * Map a party code to its CSS badge class list.
 * @param {string | null | undefined} party
 * @returns {string}
 */
export function partyBadgeClass(party) {
  if (party === "first-party-apple" || party === "first-party-microsoft") {
    return "badge badge-party-first";
  }
  return "badge badge-party-third";
}

/**
 * Validate the record-verdict form and build the bridge payload.
 * @param {RecordFormInput} form
 * @returns {RecordValidationResult}
 */
export function validateRecordForm(form) {
  const signature = form.signature.trim();
  if (!SIGNATURE_RE.test(signature)) {
    return {
      ok: false,
      error: "Signature must be 12 lowercase hex characters.",
    };
  }
  if (!VERDICTS.includes(form.verdict)) {
    return { ok: false, error: "Choose one of the allowed verdicts." };
  }
  const entry = form.entry.trim();
  if (!SLUG_RE.test(entry)) {
    return {
      ok: false,
      error: "Slug must use lowercase letters, digits, and hyphens only.",
    };
  }
  const label = form.label.trim();
  if (!label) {
    return { ok: false, error: "Label is required." };
  }
  const summary = form.summary.trim();
  if (!summary) {
    return { ok: false, error: "Summary is required." };
  }
  const link = form.link.trim();
  if (link && !link.startsWith("https://") && !link.startsWith("http://")) {
    return { ok: false, error: "Link must start with https:// or http://." };
  }
  return {
    ok: true,
    payload: {
      action: "record",
      signature,
      verdict: form.verdict,
      entry,
      label,
      summary,
      link,
    },
  };
}

/**
 * Find the first `.ips` report file path in a sweep detail payload.
 * @param {{ rows?: ReadonlyArray<{ file?: string }> } | null | undefined} detail
 * @returns {string | null}
 */
export function firstIpsPath(detail) {
  const rows = detail?.rows;
  if (!Array.isArray(rows)) {
    return null;
  }
  for (const row of rows) {
    if (
      typeof row.file === "string" &&
      row.file.toLowerCase().endsWith(".ips")
    ) {
      return row.file;
    }
  }
  return null;
}

/**
 * Format a report count for display.
 * @param {number} count
 * @returns {string}
 */
export function formatReportCount(count) {
  return count === 1 ? "1 crash" : `${count} crashes`;
}

/**
 * Format an ISO-8601 build timestamp for display.
 * @param {string | null | undefined} iso
 * @returns {string}
 */
export function formatBuiltTime(iso) {
  if (!iso) {
    return "Never";
  }
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return parsed.toLocaleString();
}

/**
 * Validate a `capture` evidence request (requires signature plus entry slug or folder).
 * @param {{ signature: string, entry: string, to: string }} input
 * @returns {{ ok: boolean, error?: string, payload?: Record<string, string> }}
 */
export function validateCaptureForm(input) {
  const signature = input.signature.trim();
  if (!SIGNATURE_RE.test(signature)) {
    return {
      ok: false,
      error: "Signature must be 12 lowercase hex characters.",
    };
  }
  const to = input.to.trim();
  if (to) {
    return { ok: true, payload: { action: "capture", signature, to } };
  }
  const entry = input.entry.trim();
  if (!entry) {
    return {
      ok: false,
      error: "Provide an entry slug or a destination folder to capture.",
    };
  }
  if (!SLUG_RE.test(entry)) {
    return {
      ok: false,
      error: "Slug must use lowercase letters, digits, and hyphens only.",
    };
  }
  return { ok: true, payload: { action: "capture", signature, entry } };
}

/**
 * Validate a bulk `record-bucket` form and build the bridge payload.
 * @param {{ bucket: string, verdict: string, entry: string, label: string, summary: string, link: string }} form
 * @returns {{ ok: boolean, error?: string, payload?: { action: string, bucket: string, verdict: string, entry: string, label: string, summary: string, link: string } }}
 */
export function validateBucketRecordForm(form) {
  const bucket = form.bucket.trim();
  if (!BUCKET_RE.test(bucket)) {
    return {
      ok: false,
      error: "Bucket must use lowercase letters or hyphens.",
    };
  }
  if (!VERDICTS.includes(form.verdict)) {
    return { ok: false, error: "Choose one of the allowed verdicts." };
  }
  const entry = form.entry.trim();
  if (!SLUG_RE.test(entry)) {
    return {
      ok: false,
      error: "Slug must use lowercase letters, digits, and hyphens only.",
    };
  }
  const label = form.label.trim();
  if (!label) {
    return { ok: false, error: "Label is required." };
  }
  const summary = form.summary.trim();
  if (!summary) {
    return { ok: false, error: "Summary is required." };
  }
  const link = form.link.trim();
  if (link && !link.startsWith("https://") && !link.startsWith("http://")) {
    return { ok: false, error: "Link must start with https:// or http://." };
  }
  return {
    ok: true,
    payload: {
      action: "record-bucket",
      bucket,
      verdict: form.verdict,
      entry,
      label,
      summary,
      link,
    },
  };
}

/**
 * Validate a one-click Sourcewarden confirmation request.
 * @param {{ lead: string, signature: string }} input
 * @returns {{ ok: boolean, error?: string, payload?: { action: string, lead: string, signature: string } }}
 */
export function validateSourcewardenConfirm(input) {
  const lead = input.lead.trim();
  if (!LEAD_RE.test(lead)) {
    return {
      ok: false,
      error: "Lead ID must be 16 lowercase hexadecimal characters.",
    };
  }
  const signature = input.signature.trim();
  if (!SIGNATURE_RE.test(signature)) {
    return {
      ok: false,
      error: "Signature must be 12 lowercase hex characters.",
    };
  }
  return {
    ok: true,
    payload: { action: "confirm-sourcewarden", lead, signature },
  };
}

/**
 * Count ok, warn and fail diagnostic checks from a `doctor` reply.
 * @param {{ crashsieve?: { checks?: ReadonlyArray<{ status?: string }>, error?: unknown } | null, devicepull?: { checks?: ReadonlyArray<{ status?: string }>, error?: unknown } | null } | null | undefined} doc
 * @returns {{ ok: number, warn: number, fail: number }}
 */
export function summarizeDoctorChecks(doc) {
  const counts = { ok: 0, warn: 0, fail: 0 };
  if (!doc) {
    return counts;
  }
  for (const report of [doc.crashsieve, doc.devicepull]) {
    if (typeof report?.error === "string" && report.error.trim()) {
      counts.fail += 1;
    }
    for (const item of report?.checks ?? []) {
      if (item.status === "ok") {
        counts.ok += 1;
      } else if (item.status === "warn") {
        counts.warn += 1;
      } else if (item.status === "fail") {
        counts.fail += 1;
      }
    }
  }
  return counts;
}

/**
 * Extract non-empty display label/value pairs from a detail row.
 * @param {Record<string, unknown>} row
 * @returns {Array<[string, string]>}
 */
export function sampleReportPairs(row) {
  /** @type {Array<[string, unknown]>} */
  const raw = [
    ["File", row.file],
    ["Time", row.time],
    ["Severity", row.severity],
    ["Party", row.party_label],
    ["Exception", row.exception],
    ["Fault", row.subtype],
    ["Access", row.access && row.access !== "unknown" ? row.access : ""],
    ["Signal", row.signal],
    ["Termination", row.termination],
    ["Reason", row.reason],
    ["Build", row.build],
  ];
  /** @type {Array<[string, string]>} */
  const out = [];
  for (const [label, value] of raw) {
    if (typeof value === "string" && value.trim()) {
      out.push([label, value]);
    }
  }
  return out;
}

/**
 * Format abort lines and stack frames for the sample stack pane.
 * @param {Record<string, unknown>} row
 * @returns {string}
 */
export function sampleStackText(row) {
  const lines = [];
  if (Array.isArray(row.abort) && row.abort.length > 0) {
    lines.push("Abort:", ...row.abort.map((line) => `  ${line}`), "");
  }
  if (Array.isArray(row.frames) && row.frames.length > 0) {
    lines.push(
      ...row.frames.map((f, i) => `${String(i).padStart(2, " ")}  ${f}`),
    );
  } else {
    lines.push("(No stack frames recorded)");
  }
  return lines.join("\n");
}
