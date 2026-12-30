import { copyText } from "./clipboard.js";
import { initDevicesPanel } from "./devices_panel.js";
import { initSetupPanel } from "./setup_panel.js";
import { slowCallBridge } from "./slow_calls.js";
import { byId, initTriagePanels, makeNode } from "./triage_panels.js";
import {
  filterWaiting,
  firstIpsPath,
  formatBuiltTime,
  formatReportCount,
  partyBadgeClass,
  sampleReportPairs,
  sampleStackText,
  severityBadgeClass,
  suggestSlug,
  validateRecordForm,
} from "./triage_state.js";

/** @typedef {import('./triage_state.js').WaitingItem} WaitingItem */

/** @type {Map<string, { resolve: (value: any) => void, reject: (err: Error) => void }>} */
const pending = new Map();
let reqCounter = 0;

/**
 * Send one allowlisted action through the PageAppLive bridge and await its reply.
 * @param {string} action
 * @param {Record<string, unknown>} request
 * @returns {Promise<any>}
 */
function postToHost(action, request) {
  const id = `req-${++reqCounter}`;
  const handler = /** @type {any} */ (window).webkit?.messageHandlers?.pageApp;
  if (!handler || typeof handler.postMessage !== "function") {
    return Promise.reject(new Error("PageApp bridge is unavailable."));
  }
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    try {
      handler.postMessage({ id, action, request });
    } catch (err) {
      pending.delete(id);
      reject(err instanceof Error ? err : new Error(String(err)));
    }
  });
}

/** Ask the backend once every call before this one has ended, saying what a slow one does. */
const invokeBridge = slowCallBridge(byId("working-line"), postToHost);

/** @param {string} jsonText */
function receiveFromHost(jsonText) {
  let msg;
  try {
    msg = JSON.parse(jsonText);
  } catch {
    return;
  }
  if (msg?.event === "menu" && msg.item === "add-device") {
    devicesPanel.open(true);
    return;
  }
  const slot = typeof msg?.id === "string" ? pending.get(msg.id) : undefined;
  if (!slot) return;
  pending.delete(msg.id);
  if (msg.ok) slot.resolve(msg.reply);
  else slot.reject(new Error(msg.error?.detail ?? "Bridge request failed."));
}

/** @type {any} */ (window).pageApp = { receive: receiveFromHost };

const el = {
  builtMeta: byId("built-meta"),
  refreshBtn: /** @type {HTMLButtonElement} */ (byId("refresh-btn")),
  openStaticBtn: /** @type {HTMLButtonElement} */ (byId("open-static-btn")),
  waitingCount: byId("waiting-count"),
  filterInput: /** @type {HTMLInputElement} */ (byId("filter-input")),
  waitingList: byId("waiting-list"),
  emptyState: byId("empty-state"),
  emptyTitle: byId("empty-title"),
  emptyMessage: byId("empty-message"),
  detailContent: byId("detail-content"),
  detailProcess: byId("detail-process"),
  detailSize: byId("detail-size"),
  detailParty: byId("detail-party"),
  detailGrew: byId("detail-grew"),
  detailSig: byId("detail-sig"),
  detailReports: byId("detail-reports"),
  detailError: byId("detail-error"),
  scrubBtn: /** @type {HTMLButtonElement} */ (byId("scrub-btn")),
  toast: byId("status-toast"),
  excerptPanel: byId("excerpt-panel"),
  excerptText: byId("excerpt-text"),
  copyExcerptBtn: /** @type {HTMLButtonElement} */ (byId("copy-excerpt-btn")),
  sampleMeta: byId("sample-meta"),
  sampleFields: byId("sample-fields"),
  sampleStack: byId("sample-stack"),
  recordForm: /** @type {HTMLFormElement} */ (byId("record-form")),
  verdict: /** @type {HTMLSelectElement} */ (byId("verdict-select")),
  slug: /** @type {HTMLInputElement} */ (byId("slug-input")),
  label: /** @type {HTMLInputElement} */ (byId("label-input")),
  summary: /** @type {HTMLTextAreaElement} */ (byId("summary-input")),
  link: /** @type {HTMLInputElement} */ (byId("link-input")),
  formError: byId("form-error"),
  saveBtn: /** @type {HTMLButtonElement} */ (byId("save-btn")),
};

const state = {
  configured: false,
  waiting: /** @type {WaitingItem[]} */ ([]),
  selectedSig: /** @type {string | null} */ (null),
  pageFile: /** @type {string | null} */ (null),
  currentIpsPath: /** @type {string | null} */ (null),
  hasDetailReports: false,
  lastExcerpt: "",
  busyDepth: 0,
};

/** @type {ReturnType<typeof setTimeout> | null} */
let toastTimer = null;

/**
 * @param {unknown} err
 * @param {string} fallback
 */
const errMsg = (err, fallback) =>
  err instanceof Error ? err.message : fallback;

/** @param {string} text */
function showToast(text) {
  el.toast.textContent = text;
  el.toast.hidden = false;
  if (toastTimer !== null) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.toast.hidden = true;
  }, 4000);
}

const SCRUB_UNAVAILABLE_TIP = "Only .ips crash reports can be scrubbed";

/** @param {boolean} busy */
function updateScrubButton(busy) {
  el.scrubBtn.disabled = busy || !state.currentIpsPath;
  el.scrubBtn.title = state.currentIpsPath ? "" : SCRUB_UNAVAILABLE_TIP;
}

/** @param {boolean} busy */
function setBusy(busy) {
  state.busyDepth = Math.max(0, state.busyDepth + (busy ? 1 : -1));
  const active = state.busyDepth > 0;
  el.refreshBtn.disabled = active;
  el.filterInput.disabled = active;
  for (const field of el.recordForm.elements) {
    /** @type {HTMLInputElement} */ (field).disabled = active;
  }
  updateScrubButton(active);
  for (const btn of el.waitingList.querySelectorAll("button.sig-item")) {
    /** @type {HTMLButtonElement} */ (btn).disabled = active;
  }
  panels.setPanelBusy(active);
  setupPanel.setBusy(active);
}

/** @param {string} title @param {string} message */
function showEmptyState(title, message) {
  el.detailContent.hidden = true;
  el.emptyState.hidden = false;
  el.emptyTitle.textContent = title;
  el.emptyMessage.textContent = message;
}

/** @param {HTMLElement} node @param {string} label @param {string} cls */
function setBadge(node, label, cls) {
  node.hidden = !label;
  if (label) {
    node.className = cls;
    node.textContent = label;
  }
}

function renderWaitingList() {
  const filtered = filterWaiting(state.waiting, el.filterInput.value);
  el.waitingCount.textContent = String(filtered.length);
  el.waitingList.replaceChildren();
  for (const item of filtered) {
    const li = document.createElement("li");
    const btn = Object.assign(document.createElement("button"), {
      type: "button",
      className: "sig-item",
      disabled: state.busyDepth > 0,
    });
    if (item.signature === state.selectedSig) {
      btn.setAttribute("aria-current", "true");
    }
    const top = makeNode("div", "sig-item-top", "");
    const badges = makeNode("span", "sig-item-badges", "");
    if (item.grew_from !== null && item.grew_from !== undefined) {
      badges.append(makeNode("span", "badge badge-grew", "grew"));
    }
    badges.append(makeNode("span", "badge", String(item.reports)));
    top.append(makeNode("span", "sig-item-process", item.process), badges);
    const sev = item.severity ?? item.size ?? "";
    const partyLabel = item.party_label ?? "";
    const sub = makeNode(
      "div",
      "sig-item-sub",
      `${item.error ?? "Crash"} · ${item.signature}`,
    );
    btn.append(top);
    if (sev || partyLabel) {
      const pills = makeNode("div", "sig-item-pills", "");
      if (sev) pills.append(makeNode("span", severityBadgeClass(sev), sev));
      if (partyLabel) {
        pills.append(makeNode("span", partyBadgeClass(item.party), partyLabel));
      }
      btn.append(pills);
    }
    btn.append(sub);
    btn.addEventListener("click", () => void selectSignature(item));
    li.append(btn);
    el.waitingList.append(li);
  }
}

/** @param {Record<string, unknown>} row */
function renderSampleReport(row) {
  el.sampleFields.replaceChildren(
    ...sampleReportPairs(row).flatMap(([k, v]) => [
      makeNode("dt", "", k),
      makeNode("dd", "", v),
    ]),
  );
  el.sampleStack.textContent = sampleStackText(row);
}

/** @param {WaitingItem} item */
async function selectSignature(item) {
  state.selectedSig = item.signature;
  state.currentIpsPath = null;
  state.hasDetailReports = false;
  el.excerptPanel.hidden = true;
  el.formError.textContent = "";
  panels.renderSourcewardenLeads([], item.signature);
  renderWaitingList();

  el.emptyState.hidden = true;
  el.detailContent.hidden = false;
  el.detailProcess.textContent = item.process;
  el.detailSig.textContent = item.signature;
  el.detailReports.textContent = formatReportCount(item.reports);
  el.detailError.textContent = item.error ?? "Unknown error";
  const sev = item.severity ?? item.size ?? "";
  setBadge(el.detailSize, sev, severityBadgeClass(sev));
  setBadge(el.detailParty, item.party_label ?? "", partyBadgeClass(item.party));
  el.detailGrew.hidden =
    item.grew_from === null || item.grew_from === undefined;

  el.verdict.value = "open-lead";
  el.slug.value = suggestSlug(item.process, item.error ?? "");
  el.label.value = item.error ? `${item.process}: ${item.error}` : item.process;
  el.summary.value = "";
  el.link.value = "";
  el.sampleMeta.textContent = "Loading sample report…";
  el.sampleFields.replaceChildren();
  el.sampleStack.textContent = "";
  updateScrubButton(true);

  setBusy(true);
  try {
    const reply = await invokeBridge("detail", {
      action: "detail",
      signature: item.signature,
    });
    if (!reply.ok) {
      el.sampleMeta.textContent = reply.error ?? "Could not load detail.";
      return;
    }
    const rows = Array.isArray(reply.detail?.rows) ? reply.detail.rows : [];
    el.sampleMeta.textContent = `${rows.length} report(s) in archive`;
    state.currentIpsPath = firstIpsPath(reply.detail);
    state.hasDetailReports = rows.length > 0;
    updateScrubButton(state.busyDepth > 0);
    panels.renderSourcewardenLeads(
      Array.isArray(reply.sourcewarden_leads) ? reply.sourcewarden_leads : [],
      item.signature,
    );
    if (rows.length > 0) {
      renderSampleReport(rows[0]);
    } else {
      el.sampleStack.textContent = "(No reports found for this signature)";
    }
  } catch (err) {
    el.sampleMeta.textContent = errMsg(err, "Failed to load detail.");
  } finally {
    setBusy(false);
  }
}

/** @param {any} reply */
async function applyLoadReply(reply) {
  if (!reply || !reply.ok) {
    showEmptyState(
      "Could not load triage data",
      reply?.error ?? "Unknown error.",
    );
    return;
  }
  state.configured = Boolean(reply.configured);
  devicesPanel.setUnsupported(reply.platform === "win32");
  setupPanel.setPlatform(
    typeof reply.platform === "string" ? reply.platform : "darwin",
  );
  state.waiting = Array.isArray(reply.waiting) ? reply.waiting : [];
  panels.setBuckets(Array.isArray(reply.buckets) ? reply.buckets : ["wild"]);
  state.pageFile = typeof reply.page_file === "string" ? reply.page_file : null;
  el.openStaticBtn.disabled = !state.pageFile;
  el.builtMeta.textContent = state.configured
    ? `Updated ${formatBuiltTime(reply.built)}`
    : "Not set up";
  setupPanel.renderReinstallBanner(reply);
  if (!state.configured || state.waiting.length === 0) {
    state.selectedSig = null;
    state.hasDetailReports = false;
    renderWaitingList();
    if (!state.configured) {
      showEmptyState(
        "Crashwarden is not set up yet",
        "Configure Crashwarden in the Setup panel above, then click Refresh.",
      );
      setupPanel.open();
    } else {
      showEmptyState(
        "All caught up",
        "Zero crash signatures are waiting for triage.",
      );
    }
    return;
  }
  const next =
    state.waiting.find((w) => w.signature === state.selectedSig) ??
    state.waiting[0];
  renderWaitingList();
  await selectSignature(next);
}

async function loadAll() {
  setBusy(true);
  try {
    await applyLoadReply(await invokeBridge("load", { action: "load" }));
  } catch (err) {
    showEmptyState(
      "Could not reach triage backend",
      errMsg(err, "Unknown error."),
    );
  } finally {
    setBusy(false);
  }
}

el.filterInput.addEventListener("input", renderWaitingList);
el.refreshBtn.addEventListener("click", () => void loadAll());
el.openStaticBtn.addEventListener("click", async () => {
  if (!state.pageFile) return;
  try {
    await postToHost("open-file", { path: state.pageFile });
  } catch (err) {
    showToast(errMsg(err, "Could not open static report."));
  }
});

el.scrubBtn.addEventListener("click", async () => {
  if (!state.currentIpsPath) return;
  setBusy(true);
  try {
    const reply = await invokeBridge("scrub-excerpt", {
      action: "scrub-excerpt",
      path: state.currentIpsPath,
    });
    if (!reply.ok) {
      showToast(reply.error ?? "Scrub failed.");
      return;
    }
    state.lastExcerpt = String(reply.excerpt ?? "");
    el.excerptText.textContent = state.lastExcerpt;
    el.excerptPanel.hidden = false;
    const copied = await copyText(state.lastExcerpt);
    showToast(
      copied
        ? "Scrubbed excerpt copied to clipboard."
        : "Scrubbed excerpt ready below.",
    );
  } catch (err) {
    showToast(errMsg(err, "Scrub failed."));
  } finally {
    setBusy(false);
  }
});

el.copyExcerptBtn.addEventListener("click", async () => {
  if (!state.lastExcerpt) return;
  const copied = await copyText(state.lastExcerpt);
  showToast(
    copied
      ? "Copied scrubbed excerpt to clipboard."
      : "Clipboard access unavailable.",
  );
});

el.recordForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!state.selectedSig) return;
  el.formError.textContent = "";
  const checked = validateRecordForm({
    signature: state.selectedSig,
    verdict: el.verdict.value,
    entry: el.slug.value,
    label: el.label.value,
    summary: el.summary.value,
    link: el.link.value,
  });
  if (!checked.ok || !checked.payload) {
    el.formError.textContent = checked.error ?? "Invalid form values.";
    return;
  }
  setBusy(true);
  try {
    const reply = await invokeBridge("record", checked.payload);
    if (!reply.ok) {
      el.formError.textContent = reply.error ?? "Could not record verdict.";
      return;
    }
    showToast("Verdict recorded.");
    await applyLoadReply(reply);
  } catch (err) {
    el.formError.textContent = errMsg(err, "Could not record verdict.");
  } finally {
    setBusy(false);
  }
});

const panels = initTriagePanels({
  invokeBridge,
  postToHost,
  setBusy,
  showToast,
  applyLoadReply,
  reloadAll: loadAll,
  getSelectedSig: () => state.selectedSig,
  canCapture: () => Boolean(state.selectedSig && state.hasDetailReports),
  getCurrentSlug: () => el.slug.value,
  onSetupOpen: () => void setupPanel.loadSetupState(),
  onDevicesHide: () => devicesPanel?.onHide(),
});

const setupPanel = initSetupPanel({
  invokeBridge,
  postToHost,
  setBusy,
  showToast,
  reloadAll: loadAll,
  showOnlyPanel: panels.showOnlyPanel,
});

const devicesPanel = initDevicesPanel({
  invokeBridge,
  showOnlyPanel: panels.showOnlyPanel,
});

void loadAll();
