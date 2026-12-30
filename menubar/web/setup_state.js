/**
 * Pure state normalization, validation, and copy helpers for the Setup & Config panel.
 */

export const AGENT_ORDER = ["crashkeep", "crashsieve", "devicepull"];

/** @type {Record<string, { title: string, subtitle: string }>} */
export const AGENT_META = {
  crashkeep: {
    title: "Crash archiving",
    subtitle:
      "Copies crash reports into a local archive before macOS prunes them.",
  },
  crashsieve: {
    title: "Alerts & triage",
    subtitle:
      "Groups archived reports into signatures and notifies on new crashes.",
  },
  devicepull: {
    title: "iPhone, iPad & Apple TV",
    subtitle:
      "Pulls crash logs from paired devices into folders crashkeep watches.",
  },
};

/**
 * Return platform-appropriate title and subtitle for `agent`.
 * @param {string} agent
 * @param {string} [platform]
 * @returns {{ title: string, subtitle: string }}
 */
export function agentMeta(agent, platform = "darwin") {
  const base = AGENT_META[agent];
  if (agent === "crashkeep" && platform === "win32") {
    return {
      title: base.title,
      subtitle:
        "Copies crash reports into a local archive before Windows prunes them.",
    };
  }
  return base;
}

/**
 * Join a folder path and filename using the platform's path separator.
 * @param {string} dir
 * @param {string} name
 * @param {string} [platform]
 * @returns {string}
 */
export function joinPath(dir, name, platform = "darwin") {
  const sep = platform === "win32" ? "\\" : "/";
  const trimmed = dir.replace(/[\\/]+$/, "");
  return `${trimmed}${sep}${name}`;
}

/**
 * Build a platform-appropriate placeholder path ending in `name`.
 * @param {string} name
 * @param {string} [platform]
 * @returns {string}
 */
export function pathPlaceholder(name, platform = "darwin") {
  return platform === "win32" ? `C:\\path\\to\\${name}` : `/path/to/${name}`;
}

const DAILY_AT_RE = /^(\d{2}):(\d{2})$/;

/**
 * Validate a 24-hour `HH:MM` schedule string.
 * @param {string} value
 * @returns {boolean}
 */
export function isValidDailyAt(value) {
  const match = DAILY_AT_RE.exec(value.trim());
  if (!match) {
    return false;
  }
  const hour = Number(match[1]);
  const minute = Number(match[2]);
  return hour <= 23 && minute <= 59;
}

/**
 * Extract generalized reinstall notices from a `load` or `setup-state` reply.
 * @param {any} reply
 * @returns {Array<{ agent: string, note: string }>}
 */
export function normalizeNotices(reply) {
  if (!reply || typeof reply !== "object") {
    return [];
  }
  if (Array.isArray(reply.reinstall_notices)) {
    /** @type {Array<{ agent: string, note: string }>} */
    const out = [];
    for (const item of reply.reinstall_notices) {
      if (
        item &&
        typeof item.agent === "string" &&
        item.agent &&
        typeof item.note === "string"
      ) {
        out.push({ agent: item.agent, note: item.note });
      }
    }
    return out;
  }
  if (reply.crashkeep_needs_reinstall) {
    return [
      {
        agent: "crashkeep",
        note:
          typeof reply.crashkeep_note === "string" && reply.crashkeep_note
            ? reply.crashkeep_note
            : "Configuration drift detected.",
      },
    ];
  }
  return [];
}

/**
 * Derive a status badge label and CSS class for an agent's setup state.
 * @param {any} agentState
 * @returns {{ label: string, cls: string }}
 */
export function agentBadge(agentState) {
  if (agentState?.unsupported) {
    return { label: "macOS only", cls: "badge" };
  }
  if (!agentState || !agentState.available) {
    return { label: "Unavailable", cls: "badge badge-fail" };
  }
  if (agentState.needs_reinstall) {
    return { label: "Needs reinstall", cls: "badge badge-warn" };
  }
  if (agentState.installed) {
    return { label: "Installed", cls: "badge badge-ok" };
  }
  if (agentState.configured) {
    return { label: "Configured", cls: "badge badge-warn" };
  }
  return { label: "Not set up", cls: "badge badge-fail" };
}

/**
 * Return initial editable form values for `agent` by merging config and defaults.
 * @param {string} agent
 * @param {any} agentState
 * @returns {Record<string, any>}
 */
export function effectiveFields(agent, agentState) {
  const cfg = agentState?.config ?? {};
  const def = agentState?.defaults ?? {};
  const str = (key) =>
    typeof cfg[key] === "string"
      ? cfg[key]
      : typeof def[key] === "string"
        ? def[key]
        : "";
  const list = (key) =>
    Array.isArray(cfg[key])
      ? [...cfg[key]]
      : Array.isArray(def[key])
        ? [...def[key]]
        : [];
  if (agent === "crashkeep") {
    return {
      archive: str("archive"),
      daily_at: str("daily_at"),
      inbox: str("inbox"),
      sources: list("sources"),
      extra_sources: list("extra_sources"),
    };
  }
  if (agent === "crashsieve") {
    return {
      store: str("store"),
      daily_at: str("daily_at"),
      ledger: str("ledger"),
      evidence_root: str("evidence_root"),
    };
  }
  return { daily_at: str("daily_at") };
}

/**
 * Validate editable form values and build an `install-agent` or `save-config` payload.
 * @param {string} agent
 * @param {Record<string, any>} fields
 * @param {{ forInstall: boolean }} opts
 * @returns {{ ok: boolean, payload?: Record<string, unknown>, error?: string }}
 */
export function validateAgentForm(agent, fields, opts) {
  const action = opts.forInstall ? "install-agent" : "save-config";
  const dailyAt = String(fields.daily_at ?? "").trim();
  if (dailyAt && !isValidDailyAt(dailyAt)) {
    return { ok: false, error: "Daily time must be HH:MM (24-hour clock)." };
  }
  if (agent === "crashkeep") {
    const archive = String(fields.archive ?? "").trim();
    if (!archive) {
      return { ok: false, error: "Archive folder is required." };
    }
    const sources = Array.isArray(fields.sources) ? fields.sources : [];
    if (sources.length === 0) {
      return {
        ok: false,
        error: "At least one crash source folder is required.",
      };
    }
    /** @type {Record<string, unknown>} */
    const payload = {
      action,
      agent,
      archive,
      inbox: String(fields.inbox ?? "").trim(),
      sources,
      extra_sources: Array.isArray(fields.extra_sources)
        ? fields.extra_sources
        : [],
    };
    if (dailyAt) {
      payload.daily_at = dailyAt;
    }
    return { ok: true, payload };
  }
  if (agent === "crashsieve") {
    const store = String(fields.store ?? "").trim();
    if (!store) {
      return { ok: false, error: "Store file path is required." };
    }
    /** @type {Record<string, unknown>} */
    const payload = {
      action,
      agent,
      store,
      create_store: Boolean(fields.create_store),
      ledger: String(fields.ledger ?? "").trim(),
      evidence_root: String(fields.evidence_root ?? "").trim(),
    };
    if (dailyAt) {
      payload.daily_at = dailyAt;
    }
    return { ok: true, payload };
  }
  if (!opts.forInstall && !dailyAt) {
    return { ok: false, error: "Daily time (HH:MM) is required." };
  }
  /** @type {Record<string, unknown>} */
  const payload = { action, agent };
  if (dailyAt) {
    payload.daily_at = dailyAt;
  }
  return { ok: true, payload };
}

/**
 * Native confirm-sheet words for uninstalling `agent`.
 * @param {string} agent
 * @param {string} [platform]
 * @returns {{ title: string, message: string, confirm: string }}
 */
export function uninstallConfirmWords(agent, platform = "darwin") {
  const kind = platform === "win32" ? "scheduled task" : "LaunchAgent";
  return {
    title: `Uninstall ${agent} agent?`,
    message: `This removes only the background ${kind}. Your config, state, and archived reports are kept.`,
    confirm: `Uninstall ${agent}`,
  };
}
