import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  VERDICTS,
  filterWaiting,
  firstIpsPath,
  formatBuiltTime,
  formatReportCount,
  partyBadgeClass,
  sampleReportPairs,
  sampleStackText,
  severityBadgeClass,
  suggestSlug,
  summarizeDoctorChecks,
  validateBucketRecordForm,
  validateCaptureForm,
  validateRecordForm,
  validateSourcewardenConfirm,
} from "./triage_state.js";

test("VERDICTS lists the six allowlisted crashsieve verdicts", () => {
  assert.deepEqual(VERDICTS, [
    "open-lead",
    "candidate",
    "filed",
    "fixed-upstream",
    "ours",
    "not-worth-reporting",
  ]);
});

test("suggestSlug builds clean lowercase hyphenated slugs", () => {
  assert.equal(
    suggestSlug("WidgetApp", "EXC_BAD_ACCESS"),
    "widgetapp-exc-bad-access",
  );
  assert.equal(suggestSlug("My App (Helper)", ""), "my-app-helper");
  assert.equal(suggestSlug("!!!", "???"), "crash-finding");
  const longSlug = suggestSlug("a".repeat(80), "b".repeat(20));
  assert.equal(longSlug.length, 64);
  assert.equal(longSlug.endsWith("-"), false);
  const trimmedDash = suggestSlug("a".repeat(63) + "!", "b");
  assert.equal(trimmedDash, "a".repeat(63));
});

test("filterWaiting matches process, error, signature, severity, or party case-insensitively", () => {
  const items = [
    {
      signature: "a1b2c3d4e5f6",
      process: "WidgetApp",
      reports: 3,
      grew_from: 1,
      last: null,
      size: "Critical",
      severity: "Critical",
      party: "first-party-apple",
      party_label: "1st-party (Apple)",
      error: "EXC_BAD_ACCESS",
    },
    {
      signature: "112233445566",
      process: "AudioDaemon",
      reports: 1,
      grew_from: null,
      last: null,
      size: null,
      error: null,
    },
  ];
  assert.equal(filterWaiting(items, "").length, 2);
  assert.equal(filterWaiting(items, "   ").length, 2);
  assert.equal(filterWaiting(items, "widget").length, 1);
  assert.equal(filterWaiting(items, "exc_bad").length, 1);
  assert.equal(filterWaiting(items, "112233").length, 1);
  assert.equal(filterWaiting(items, "critical").length, 1);
  assert.equal(filterWaiting(items, "apple").length, 1);
  assert.equal(filterWaiting(items, "1st-party").length, 1);
  assert.equal(filterWaiting(items, "nomatch").length, 0);
});

test("severityBadgeClass and partyBadgeClass map known and unknown values", () => {
  assert.equal(severityBadgeClass("Critical"), "badge badge-sev-critical");
  assert.equal(severityBadgeClass("High"), "badge badge-sev-high");
  assert.equal(severityBadgeClass("Medium"), "badge badge-sev-medium");
  assert.equal(severityBadgeClass("Low"), "badge badge-sev-low");
  assert.equal(severityBadgeClass("Other"), "badge");
  assert.equal(severityBadgeClass(null), "badge");
  assert.equal(partyBadgeClass("first-party-apple"), "badge badge-party-first");
  assert.equal(
    partyBadgeClass("first-party-microsoft"),
    "badge badge-party-first",
  );
  assert.equal(partyBadgeClass("third-party"), "badge badge-party-third");
  assert.equal(partyBadgeClass(undefined), "badge badge-party-third");
});

test("validateRecordForm accepts valid input and rejects invalid fields", () => {
  const valid = {
    signature: "a1b2c3d4e5f6",
    verdict: "open-lead",
    entry: "widget-null-deref",
    label: "WidgetApp null deref",
    summary: "Crashes on empty layout.",
    link: "https://example.com/issues/1",
  };
  const okRes = validateRecordForm(valid);
  assert.equal(okRes.ok, true);
  assert.deepEqual(okRes.payload, { action: "record", ...valid });

  const noLink = validateRecordForm({ ...valid, link: "   " });
  assert.equal(noLink.ok, true);
  assert.equal(noLink.payload?.link, "");

  assert.equal(validateRecordForm({ ...valid, signature: "bad" }).ok, false);
  assert.equal(validateRecordForm({ ...valid, verdict: "nope" }).ok, false);
  assert.equal(validateRecordForm({ ...valid, entry: "Bad_Slug" }).ok, false);
  assert.equal(validateRecordForm({ ...valid, label: "   " }).ok, false);
  assert.equal(validateRecordForm({ ...valid, summary: "" }).ok, false);
  assert.equal(
    validateRecordForm({ ...valid, link: "ftp://example.com" }).ok,
    false,
  );
});

test("firstIpsPath finds the first .ips report path or returns null", () => {
  assert.equal(firstIpsPath(null), null);
  assert.equal(firstIpsPath({ rows: [] }), null);
  assert.equal(firstIpsPath({ rows: [{ file: "/tmp/a.hang" }] }), null);
  assert.equal(
    firstIpsPath({ rows: [{ file: "/tmp/a.hang" }, { file: "/tmp/b.IPS" }] }),
    "/tmp/b.IPS",
  );
});

test("formatReportCount and formatBuiltTime format display strings", () => {
  assert.equal(formatReportCount(1), "1 crash");
  assert.equal(formatReportCount(4), "4 crashes");
  assert.equal(formatBuiltTime(null), "Never");
  assert.equal(formatBuiltTime("not-a-date"), "not-a-date");
  assert.notEqual(formatBuiltTime("2026-12-19T01:00:00Z"), "Never");
});

test("styles.css enforces display: none on [hidden] so flex banners stay hidden", () => {
  const dir = path.dirname(fileURLToPath(import.meta.url));
  const css = fs.readFileSync(path.join(dir, "styles.css"), "utf8");
  assert.match(css, /\[hidden\]\s*\{\s*display:\s*none\s*!important;\s*\}/);
});

test("validateCaptureForm validates signature plus entry slug or destination folder", () => {
  const byEntry = validateCaptureForm({
    signature: "a1b2c3d4e5f6",
    entry: "widget-bug",
    to: "",
  });
  assert.equal(byEntry.ok, true);
  assert.deepEqual(byEntry.payload, {
    action: "capture",
    signature: "a1b2c3d4e5f6",
    entry: "widget-bug",
  });

  const byTo = validateCaptureForm({
    signature: "a1b2c3d4e5f6",
    entry: "",
    to: "/tmp/evidence",
  });
  assert.equal(byTo.ok, true);
  assert.deepEqual(byTo.payload, {
    action: "capture",
    signature: "a1b2c3d4e5f6",
    to: "/tmp/evidence",
  });

  assert.equal(
    validateCaptureForm({ signature: "bad", entry: "ok", to: "" }).ok,
    false,
  );
  assert.equal(
    validateCaptureForm({ signature: "a1b2c3d4e5f6", entry: "", to: "" }).ok,
    false,
  );
  assert.equal(
    validateCaptureForm({
      signature: "a1b2c3d4e5f6",
      entry: "Bad_Slug",
      to: "",
    }).ok,
    false,
  );
});

test("validateBucketRecordForm validates bulk-record bucket fields", () => {
  const valid = {
    bucket: "lab",
    verdict: "ours",
    entry: "lab-runs",
    label: "Lab harness crashes",
    summary: "Expected harness crashes.",
    link: "https://example.com/lab",
  };
  const okRes = validateBucketRecordForm(valid);
  assert.equal(okRes.ok, true);
  assert.deepEqual(okRes.payload, { action: "record-bucket", ...valid });

  assert.equal(
    validateBucketRecordForm({ ...valid, link: "   " }).payload?.link,
    "",
  );
  assert.equal(validateBucketRecordForm({ ...valid, bucket: "" }).ok, false);
  assert.equal(
    validateBucketRecordForm({ ...valid, bucket: "Bad Bucket" }).ok,
    false,
  );
  assert.equal(
    validateBucketRecordForm({ ...valid, verdict: "nope" }).ok,
    false,
  );
  assert.equal(
    validateBucketRecordForm({ ...valid, entry: "Bad_Slug" }).ok,
    false,
  );
  assert.equal(validateBucketRecordForm({ ...valid, label: "  " }).ok, false);
  assert.equal(validateBucketRecordForm({ ...valid, summary: "" }).ok, false);
  assert.equal(
    validateBucketRecordForm({ ...valid, link: "ftp://bad" }).ok,
    false,
  );
});

test("validateSourcewardenConfirm validates 16-hex lead and 12-hex signature", () => {
  const okRes = validateSourcewardenConfirm({
    lead: "0123456789abcdef",
    signature: "a1b2c3d4e5f6",
  });
  assert.equal(okRes.ok, true);
  assert.deepEqual(okRes.payload, {
    action: "confirm-sourcewarden",
    lead: "0123456789abcdef",
    signature: "a1b2c3d4e5f6",
  });
  assert.equal(
    validateSourcewardenConfirm({ lead: "bad", signature: "a1b2c3d4e5f6" }).ok,
    false,
  );
  assert.equal(
    validateSourcewardenConfirm({ lead: "0123456789abcdef", signature: "bad" })
      .ok,
    false,
  );
});

test("summarizeDoctorChecks counts ok, warn and fail checks, and nothing else", () => {
  assert.deepEqual(summarizeDoctorChecks(null), {
    ok: 0,
    warn: 0,
    fail: 0,
  });
  assert.deepEqual(summarizeDoctorChecks({}), {
    ok: 0,
    warn: 0,
    fail: 0,
  });
  const summary = summarizeDoctorChecks({
    crashsieve: {
      checks: [
        { name: "python", status: "ok", detail: "3.14" },
        { name: "buckets", status: "warn", detail: "none" },
        { name: "other", status: "other", detail: "ignored" },
      ],
      error: "   ",
    },
    devicepull: {
      checks: [{ name: "config", status: "fail", detail: "bad" }],
      error: "devicepull timed out",
      discovered: [{ udid: "fake-0001", route: "devicectl" }],
    },
  });
  assert.deepEqual(summary, { ok: 1, warn: 1, fail: 2 });
});

test("sampleReportPairs and sampleStackText format detail rows", () => {
  assert.deepEqual(
    sampleReportPairs({
      file: "/a.ips",
      severity: "Critical",
      party_label: "1st-party (Apple)",
      exception: "EXC_BAD_ACCESS",
      subtype: "KERN_INVALID_ADDRESS at 0x18",
      access: "read",
      signal: "SIGSEGV",
    }),
    [
      ["File", "/a.ips"],
      ["Severity", "Critical"],
      ["Party", "1st-party (Apple)"],
      ["Exception", "EXC_BAD_ACCESS"],
      ["Fault", "KERN_INVALID_ADDRESS at 0x18"],
      ["Access", "read"],
      ["Signal", "SIGSEGV"],
    ],
  );
  assert.deepEqual(sampleReportPairs({ access: "unknown", file: "   " }), []);
  assert.equal(
    sampleStackText({ abort: ["boom"], frames: ["mod:fn"] }),
    "Abort:\n  boom\n\n 0  mod:fn",
  );
  assert.equal(sampleStackText({}), "(No stack frames recorded)");
});
