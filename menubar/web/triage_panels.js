/**
 * Interactive panels for Setup/Doctor, Bulk-Record Bucket, Ledger, Capture, and
 * Sourcewarden confirmation inside Crashwarden's PageAppLive window.
 */

import {
  summarizeDoctorChecks,
  validateBucketRecordForm,
  validateCaptureForm,
  validateSourcewardenConfirm,
} from "./triage_state.js";

/**
 * @typedef {object} PanelDeps
 * @property {(action: string, request: Record<string, unknown>) => Promise<any>} invokeBridge
 * @property {(action: string, request: Record<string, unknown>) => Promise<any>} [postToHost]
 * @property {(busy: boolean) => void} setBusy
 * @property {(text: string) => void} showToast
 * @property {(reply: any) => Promise<void>} applyLoadReply
 * @property {() => Promise<void>} reloadAll
 * @property {() => string | null} getSelectedSig
 * @property {() => boolean} canCapture
 * @property {() => string} getCurrentSlug
 * @property {() => void} [onSetupOpen]
 * @property {() => void} [onDevicesHide]
 */

const ALLOWED_STATUSES = new Set(["ok", "warn", "fail"]);

/**
 * Require a DOM element by ID.
 * @template {HTMLElement} T
 * @param {string} id
 * @returns {T}
 */
export function byId(id) {
  const node = document.getElementById(id);
  if (!node) throw new Error(`Missing required element #${id}`);
  return /** @type {T} */ (node);
}

/**
 * Create a styled text element safely via textContent.
 * @param {string} tag
 * @param {string} className
 * @param {string} text
 */
export function makeNode(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.textContent = text;
  return node;
}

/**
 * Wire all secondary panels and detail-pane controls.
 * @param {PanelDeps} deps
 */
export function initTriagePanels(deps) {
  const dom = {
    devicesBtn: /** @type {HTMLButtonElement} */ (byId("devices-toggle-btn")),
    setupBtn: /** @type {HTMLButtonElement} */ (byId("setup-toggle-btn")),
    bucketBtn: /** @type {HTMLButtonElement} */ (byId("bucket-toggle-btn")),
    ledgerBtn: /** @type {HTMLButtonElement} */ (byId("ledger-toggle-btn")),
    devicesPanel: byId("devices-panel"),
    setupPanel: byId("setup-panel"),
    bucketPanel: byId("bucket-panel"),
    ledgerPanel: byId("ledger-panel"),
    doctorRunBtn: /** @type {HTMLButtonElement} */ (byId("doctor-run-btn")),
    initCsBtn: /** @type {HTMLButtonElement} */ (byId("init-cs-btn")),
    initForce: /** @type {HTMLInputElement} */ (byId("init-force-check")),
    setupResult: byId("setup-result"),
    doctorSummary: byId("doctor-summary"),
    doctorChecks: byId("doctor-checks"),
    bucketForm: /** @type {HTMLFormElement} */ (byId("bucket-form")),
    bucketSelect: /** @type {HTMLSelectElement} */ (byId("bucket-select")),
    bucketVerdict: /** @type {HTMLSelectElement} */ (byId("bucket-verdict")),
    bucketSlug: /** @type {HTMLInputElement} */ (byId("bucket-slug")),
    bucketLabel: /** @type {HTMLInputElement} */ (byId("bucket-label")),
    bucketSummary: /** @type {HTMLTextAreaElement} */ (byId("bucket-summary")),
    bucketLink: /** @type {HTMLInputElement} */ (byId("bucket-link")),
    bucketError: byId("bucket-error"),
    bucketSaveBtn: /** @type {HTMLButtonElement} */ (byId("bucket-save-btn")),
    ledgerMeta: byId("ledger-meta"),
    ledgerSyncBtn: /** @type {HTMLButtonElement} */ (byId("ledger-sync-btn")),
    ledgerContent: byId("ledger-content"),
    captureBtn: /** @type {HTMLButtonElement} */ (byId("capture-btn")),
    swPanel: byId("sourcewarden-panel"),
    swList: byId("sourcewarden-leads-list"),
  };

  const panels = /** @type {const} */ ([
    [dom.devicesPanel, dom.devicesBtn],
    [dom.setupPanel, dom.setupBtn],
    [dom.bucketPanel, dom.bucketBtn],
    [dom.ledgerPanel, dom.ledgerBtn],
  ]);

  /** @param {HTMLElement | null} active */
  function showOnlyPanel(active) {
    for (const [panel, btn] of panels) {
      const open = panel === active;
      panel.hidden = !open;
      btn.setAttribute("aria-expanded", String(open));
    }
    if (active !== dom.devicesPanel) deps.onDevicesHide?.();
  }

  const busyButtons = [
    dom.setupBtn,
    dom.bucketBtn,
    dom.ledgerBtn,
    dom.doctorRunBtn,
    dom.initCsBtn,
    dom.initForce,
    dom.ledgerSyncBtn,
  ];

  /** @param {boolean} busy */
  function setPanelBusy(busy) {
    for (const ctrl of busyButtons) ctrl.disabled = busy;
    for (const field of dom.bucketForm.elements) {
      /** @type {HTMLInputElement} */ (field).disabled = busy;
    }
    dom.captureBtn.disabled = busy || !deps.canCapture();
    for (const btn of dom.swList.querySelectorAll("button")) {
      const button = /** @type {HTMLButtonElement} */ (btn);
      if (button.dataset.confirmed !== "true") button.disabled = busy;
    }
  }

  /** @param {string[]} buckets */
  function setBuckets(buckets) {
    const list = buckets.length > 0 ? buckets : ["wild"];
    const previous = dom.bucketSelect.value;
    dom.bucketSelect.replaceChildren();
    for (const name of list) {
      dom.bucketSelect.append(makeNode("option", "", name));
    }
    if (list.includes(previous)) dom.bucketSelect.value = previous;
  }

  /** @param {any} doc */
  function renderDoctor(doc) {
    const counts = summarizeDoctorChecks(doc);
    dom.doctorSummary.textContent = `${counts.ok} ok, ${counts.warn} warn, ${counts.fail} fail`;
    dom.doctorChecks.replaceChildren();
    const groups = [
      ["crashsieve", doc.crashsieve],
      ["devicepull", doc.devicepull],
    ];
    for (const [tool, report] of groups) {
      if (!report) {
        continue;
      }
      const checks = Array.isArray(report.checks) ? report.checks : [];
      for (const check of checks) {
        const li = document.createElement("li");
        li.className = "check-row";
        const rawStatus = String(check.status ?? "warn");
        const status = ALLOWED_STATUSES.has(rawStatus) ? rawStatus : "warn";
        li.append(
          makeNode("span", `badge badge-${status}`, status),
          makeNode("strong", "check-name", `${tool}.${check.name ?? "check"}`),
          makeNode("span", "check-detail", String(check.detail ?? "")),
        );
        dom.doctorChecks.appendChild(li);
      }
      if (report.error) {
        const li = document.createElement("li");
        li.className = "check-row";
        li.append(
          makeNode("span", "badge badge-fail", "fail"),
          makeNode("strong", "check-name", String(tool)),
          makeNode("span", "check-detail", String(report.error)),
        );
        dom.doctorChecks.appendChild(li);
      }
    }
  }

  async function runDoctor() {
    deps.setBusy(true);
    try {
      const reply = await deps.invokeBridge("doctor", { action: "doctor" });
      if (!reply.ok) {
        deps.showToast(reply.error ?? "Doctor failed.");
        return;
      }
      renderDoctor(reply);
    } catch (err) {
      deps.showToast(err instanceof Error ? err.message : "Doctor failed.");
    } finally {
      deps.setBusy(false);
    }
  }

  /** @param {any} reply */
  function formatInitSummary(reply) {
    const parts = [];
    if (reply.crashsieve) {
      const cs = reply.crashsieve;
      if (!cs.ok) {
        parts.push(`crashsieve failed: ${cs.error ?? "unknown error"}`);
      } else {
        const created = Array.isArray(cs.created) ? cs.created.length : 0;
        const kept = Array.isArray(cs.kept) ? cs.kept.length : 0;
        parts.push(`crashsieve: ${created} created, ${kept} kept`);
      }
    }
    return parts.join(" | ") || reply.error || "Setup init finished.";
  }

  /**
   * Ask the native host to confirm a destructive action.
   * @param {{ title: string, message: string, confirm: string }} prompt
   * @returns {Promise<boolean>}
   */
  async function confirmAction(prompt) {
    if (!deps.postToHost) {
      return false;
    }
    try {
      const reply = await deps.postToHost("confirm", prompt);
      return Boolean(reply?.confirmed);
    } catch (err) {
      deps.showToast(
        err instanceof Error ? err.message : "Confirmation canceled.",
      );
      return false;
    }
  }

  let confirming = false;
  /** @param {{ title: string, message: string, confirm: string }} prompt */
  async function guardedConfirm(prompt) {
    if (confirming) return false;
    confirming = true;
    deps.setBusy(true);
    let ok = false;
    try { ok = await confirmAction(prompt); } finally { confirming = false; if (!ok) deps.setBusy(false); }
    return ok;
  }
  async function runInit() {
    const force = dom.initForce.checked;
    if (force) {
      if (!(await guardedConfirm({ title: "Overwrite buckets.toml?", message: "This replaces your existing buckets.toml with starter rules. crashsieve.toml is kept.", confirm: "Overwrite" }))) return;
    } else {
      deps.setBusy(true);
    }
    try {
      const reply = await deps.invokeBridge("init-setup", {
        action: "init-setup",
        target: "crashsieve",
        force,
      });
      if (reply.ok && force) dom.initForce.checked = false;
      const summary = formatInitSummary(reply);
      dom.setupResult.textContent = summary;
      dom.setupResult.className = reply.ok
        ? "setup-result"
        : "setup-result setup-result-error";
      dom.setupResult.hidden = false;
      deps.showToast(summary);
      if (reply.ok) {
        const created = reply.crashsieve?.created;
        if (Array.isArray(created) && created.length > 0) {
          await deps.reloadAll();
        }
        await runDoctor();
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Init failed.";
      dom.setupResult.textContent = msg;
      dom.setupResult.className = "setup-result setup-result-error";
      dom.setupResult.hidden = false;
      deps.showToast(msg);
    } finally {
      deps.setBusy(false);
    }
  }

  async function loadLedger() {
    deps.setBusy(true);
    try {
      const reply = await deps.invokeBridge("ledger-view", {
        action: "ledger-view",
      });
      if (!reply.ok) {
        dom.ledgerMeta.textContent = reply.error ?? "Could not read ledger.";
        return;
      }
      renderLedger(reply);
    } catch (err) {
      dom.ledgerMeta.textContent =
        err instanceof Error ? err.message : "Could not read ledger.";
    } finally {
      deps.setBusy(false);
    }
  }

  /** @param {any} reply */
  function renderLedger(reply) {
    if (!reply.configured) {
      dom.ledgerMeta.textContent = "No ledger configured yet.";
      dom.ledgerContent.textContent =
        "Set a Ledger file in the Doctor & Setup panel to enable ledger viewing and sync.";
      return;
    }
    dom.ledgerMeta.textContent = reply.exists
      ? String(reply.ledger_path ?? "")
      : `Configured file not found: ${reply.ledger_path ?? ""}`;
    dom.ledgerContent.textContent = reply.exists
      ? String(reply.content ?? "")
      : "(Ledger file does not exist yet)";
  }

  /**
   * Render matching Sourcewarden leads with one-click Confirm buttons.
   * @param {ReadonlyArray<{ id: string, function: string }>} leads
   * @param {string} signature
   */
  function renderSourcewardenLeads(leads, signature) {
    dom.swList.replaceChildren();
    if (!Array.isArray(leads) || leads.length === 0) {
      dom.swPanel.hidden = true;
      return;
    }
    dom.swPanel.hidden = false;
    for (const lead of leads) {
      const li = document.createElement("li");
      li.className = "sw-lead-row";
      const info = makeNode("div", "sw-lead-info", "");
      info.append(
        makeNode("code", "", lead.id),
        makeNode("span", "sw-lead-fn", lead.function),
      );
      const btn = /** @type {HTMLButtonElement} */ (
        makeNode(
          "button",
          "btn btn-accent btn-small",
          "Confirm in Sourcewarden",
        )
      );
      btn.type = "button";
      btn.addEventListener("click", async () => {
        const checked = validateSourcewardenConfirm({
          lead: lead.id,
          signature,
        });
        if (!checked.ok || !checked.payload) {
          deps.showToast(checked.error ?? "Invalid lead confirmation.");
          return;
        }
        deps.setBusy(true);
        try {
          const reply = await deps.invokeBridge(
            "confirm-sourcewarden",
            checked.payload,
          );
          if (!reply.ok) {
            deps.showToast(reply.error ?? "Sourcewarden confirmation failed.");
            return;
          }
          deps.showToast(
            reply.output || `Confirmed lead ${lead.id} in Sourcewarden.`,
          );
          btn.dataset.confirmed = "true";
          btn.disabled = true;
          btn.textContent = "Confirmed";
        } catch (err) {
          deps.showToast(
            err instanceof Error
              ? err.message
              : "Sourcewarden confirmation failed.",
          );
        } finally {
          deps.setBusy(false);
        }
      });
      li.append(info, btn);
      dom.swList.appendChild(li);
    }
  }

  dom.setupBtn.addEventListener("click", () => {
    const opening = dom.setupPanel.hidden;
    showOnlyPanel(opening ? dom.setupPanel : null);
    if (opening) {
      deps.onSetupOpen?.();
      void runDoctor();
    }
  });
  dom.bucketBtn.addEventListener("click", () => {
    showOnlyPanel(dom.bucketPanel.hidden ? dom.bucketPanel : null);
  });
  dom.ledgerBtn.addEventListener("click", () => {
    const opening = dom.ledgerPanel.hidden;
    showOnlyPanel(opening ? dom.ledgerPanel : null);
    if (opening) {
      void loadLedger();
    }
  });

  dom.doctorRunBtn.addEventListener("click", () => void runDoctor());
  dom.initCsBtn.addEventListener("click", () => void runInit());

  dom.ledgerSyncBtn.addEventListener("click", async () => {
    deps.setBusy(true);
    try {
      const reply = await deps.invokeBridge("ledger-sync", {
        action: "ledger-sync",
      });
      if (!reply.ok) {
        deps.showToast(reply.error ?? "Ledger sync failed.");
        return;
      }
      renderLedger(reply);
      deps.showToast(reply.message || "Ledger regenerated.");
    } catch (err) {
      deps.showToast(
        err instanceof Error ? err.message : "Ledger sync failed.",
      );
    } finally {
      deps.setBusy(false);
    }
  });

  dom.captureBtn.addEventListener("click", async () => {
    const sig = deps.getSelectedSig();
    if (!sig) {
      return;
    }
    const checked = validateCaptureForm({
      signature: sig,
      entry: deps.getCurrentSlug(),
      to: "",
    });
    if (!checked.ok || !checked.payload) {
      deps.showToast(checked.error ?? "Enter a valid entry slug first.");
      return;
    }
    deps.setBusy(true);
    try {
      const reply = await deps.invokeBridge("capture", checked.payload);
      if (!reply.ok) {
        deps.showToast(reply.error ?? "Evidence capture failed.");
        return;
      }
      deps.showToast(
        reply.output ||
          (reply.conflicts ? "Captured with conflicts." : "Evidence captured."),
      );
    } catch (err) {
      deps.showToast(
        err instanceof Error ? err.message : "Evidence capture failed.",
      );
    } finally {
      deps.setBusy(false);
    }
  });

  dom.bucketForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (confirming) return;
    dom.bucketError.textContent = "";
    const checked = validateBucketRecordForm({
      bucket: dom.bucketSelect.value,
      verdict: dom.bucketVerdict.value,
      entry: dom.bucketSlug.value,
      label: dom.bucketLabel.value,
      summary: dom.bucketSummary.value,
      link: dom.bucketLink.value,
    });
    if (!checked.ok || !checked.payload) {
      dom.bucketError.textContent = checked.error ?? "Invalid bucket fields.";
      return;
    }
    if (!(await guardedConfirm({ title: `Bulk-record "${checked.payload.bucket}" bucket?`, message: `Attach every unrecorded signature in "${checked.payload.bucket}" to entry "${checked.payload.entry}" as ${checked.payload.verdict}.`, confirm: "Bulk-Record" }))) return;
    try {
      const reply = await deps.invokeBridge("record-bucket", checked.payload);
      if (!reply.ok) {
        dom.bucketError.textContent =
          reply.error ?? "Bulk bucket record failed.";
        return;
      }
      deps.showToast(reply.message || "Bucket recorded.");
      showOnlyPanel(null);
      await deps.applyLoadReply(reply);
    } catch (err) {
      dom.bucketError.textContent =
        err instanceof Error ? err.message : "Bulk bucket record failed.";
    } finally {
      deps.setBusy(false);
    }
  });

  return { setPanelBusy, setBuckets, renderSourcewardenLeads, showOnlyPanel };
}
