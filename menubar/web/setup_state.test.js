/**
 * Unit tests for setup_state.js pure validation and normalization helpers.
 */
import assert from "node:assert/strict";
import test from "node:test";
import {
  AGENT_ORDER,
  agentBadge,
  agentMeta,
  effectiveFields,
  isValidDailyAt,
  joinPath,
  normalizeNotices,
  pathPlaceholder,
  uninstallConfirmWords,
  validateAgentForm,
} from "./setup_state.js";

test("setup_state validates daily_at, notices, badges, fields, and forms", () => {
  assert.deepEqual(AGENT_ORDER, ["crashkeep", "crashsieve", "devicepull"]);
  assert.equal(isValidDailyAt("00:00"), true);
  assert.equal(isValidDailyAt("23:59"), true);
  assert.equal(isValidDailyAt("24:00"), false);
  assert.equal(isValidDailyAt("12:60"), false);
  assert.equal(isValidDailyAt("9:00"), false);

  assert.deepEqual(normalizeNotices(null), []);
  assert.deepEqual(
    normalizeNotices({
      reinstall_notices: [
        { agent: "crashsieve", note: "drift" },
        { agent: "", note: "skip" },
      ],
    }),
    [{ agent: "crashsieve", note: "drift" }],
  );
  assert.deepEqual(
    normalizeNotices({
      crashkeep_needs_reinstall: true,
      crashkeep_note: "old",
    }),
    [{ agent: "crashkeep", note: "old" }],
  );
  assert.deepEqual(normalizeNotices({ crashkeep_needs_reinstall: true }), [
    { agent: "crashkeep", note: "Configuration drift detected." },
  ]);
  assert.deepEqual(normalizeNotices({}), []);

  for (const [label, st] of [
    ["macOS only", { available: false, unsupported: true }],
    ["Unavailable", null],
    ["Unavailable", { available: false }],
    ["Needs reinstall", { available: true, needs_reinstall: true }],
    ["Installed", { available: true, installed: true }],
    ["Configured", { available: true, configured: true }],
    ["Not set up", { available: true }],
  ]) {
    assert.equal(agentBadge(st).label, label);
  }

  const ckFields = effectiveFields("crashkeep", {
    config: {
      archive: "/archive",
      daily_at: "08:00",
      inbox: "/inbox",
      sources: ["/s"],
      extra_sources: ["/extra"],
    },
    defaults: {},
  });
  assert.equal(ckFields.archive, "/archive");
  assert.deepEqual(ckFields.extra_sources, ["/extra"]);
  const ckDefault = effectiveFields("crashkeep", {
    config: {},
    defaults: { daily_at: "09:00", sources: ["/def"] },
  });
  assert.equal(ckDefault.archive, "");
  assert.equal(ckDefault.daily_at, "09:00");
  assert.deepEqual(ckDefault.sources, ["/def"]);
  assert.deepEqual(ckDefault.extra_sources, []);
  assert.equal(
    effectiveFields("crashsieve", { defaults: { daily_at: "09:15" } }).daily_at,
    "09:15",
  );
  assert.equal(
    effectiveFields("devicepull", { config: { daily_at: "09:30" } }).daily_at,
    "09:30",
  );
  assert.equal(effectiveFields("devicepull", null).daily_at, "");

  for (const [a, f, i] of [
    ["crashkeep", {}, true],
    ["crashkeep", { archive: "/a", daily_at: "99:99", sources: ["/a"] }, false],
    ["crashkeep", { archive: "/a" }, false],
    ["crashsieve", {}, true],
    ["crashsieve", { store: "/s.toml", daily_at: "bad" }, false],
    ["devicepull", { daily_at: "bad" }, false],
    ["devicepull", { daily_at: "" }, false],
  ]) {
    assert.equal(validateAgentForm(a, f, { forInstall: i }).ok, false);
  }
  const ckOk = validateAgentForm(
    "crashkeep",
    {
      archive: "/a",
      daily_at: "09:00",
      inbox: "",
      sources: ["/s"],
      extra_sources: [],
    },
    { forInstall: true },
  );
  assert.equal(ckOk.payload.action, "install-agent");
  assert.equal(
    validateAgentForm(
      "crashkeep",
      { archive: "/a", sources: ["/s"] },
      { forInstall: false },
    ).payload.daily_at,
    undefined,
  );
  assert.equal(
    validateAgentForm(
      "crashsieve",
      { store: "/s.toml", daily_at: "12:15", ledger: "", evidence_root: "" },
      { forInstall: false },
    ).payload.create_store,
    false,
  );
  assert.equal(
    validateAgentForm(
      "crashsieve",
      { store: "/s.toml", create_store: true },
      { forInstall: false },
    ).payload.create_store,
    true,
  );
  assert.equal(
    validateAgentForm("crashsieve", { store: "/s.toml" }, { forInstall: true })
      .payload.create_store,
    false,
  );
  assert.equal(
    validateAgentForm(
      "crashsieve",
      { store: "/s.toml", create_store: true },
      { forInstall: true },
    ).payload.create_store,
    true,
  );
  assert.equal(
    validateAgentForm("crashsieve", { store: "/s.toml" }, { forInstall: true })
      .payload.daily_at,
    undefined,
  );
  assert.equal(
    validateAgentForm("devicepull", { daily_at: "" }, { forInstall: true })
      .payload.daily_at,
    undefined,
  );
  assert.equal(
    validateAgentForm(
      "devicepull",
      { daily_at: "10:00" },
      { forInstall: false },
    ).payload.daily_at,
    "10:00",
  );

  const words = uninstallConfirmWords("crashkeep");
  assert.ok(words.title.length > 0 && words.title.length <= 120);
  assert.ok(words.confirm.length > 0 && words.confirm.length <= 40);
  assert.match(words.message, /LaunchAgent/);
  assert.match(
    uninstallConfirmWords("crashkeep", "win32").message,
    /scheduled task/,
  );

  assert.match(agentMeta("crashkeep").subtitle, /macOS/);
  assert.match(agentMeta("crashkeep", "win32").subtitle, /Windows/);
  assert.match(agentMeta("crashsieve", "win32").subtitle, /signatures/);
  assert.equal(joinPath("/dir/", "signatures.toml"), "/dir/signatures.toml");
  assert.equal(
    joinPath("C:\\dir\\", "signatures.toml", "win32"),
    "C:\\dir\\signatures.toml",
  );
  assert.equal(pathPlaceholder("archive"), "/path/to/archive");
  assert.equal(pathPlaceholder("archive", "win32"), "C:\\path\\to\\archive");
});
