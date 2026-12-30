/**
 * Setup & Config cards inside the Doctor & Setup drawer, plus the generalized reinstall banner.
 * Builds every element via DOM nodes and textContent only (never innerHTML).
 */

import {
  AGENT_ORDER,
  agentBadge,
  agentMeta,
  effectiveFields,
  joinPath,
  normalizeNotices,
  pathPlaceholder,
  uninstallConfirmWords,
  validateAgentForm,
} from "./setup_state.js";
import { byId, makeNode } from "./triage_panels.js";

/**
 * @typedef {object} SetupPanelDeps
 * @property {(action: string, request: Record<string, unknown>) => Promise<any>} invokeBridge
 * @property {(action: string, request: Record<string, unknown>) => Promise<any>} postToHost
 * @property {(busy: boolean) => void} setBusy
 * @property {(text: string) => void} showToast
 * @property {() => Promise<void>} reloadAll
 * @property {(panel: HTMLElement | null) => void} showOnlyPanel
 */

/**
 * Format an unknown thrown value as a user-visible message.
 * @param {unknown} err
 * @param {string} fallback
 */
function errorMessage(err, fallback) {
  return err instanceof Error ? err.message : fallback;
}

/**
 * Create a button element safely with textContent.
 * @param {string} label
 * @param {string} cls
 * @param {() => void} onClick
 */
function makeButton(label, cls, onClick) {
  const btn = /** @type {HTMLButtonElement} */ (makeNode("button", cls, label));
  btn.type = "button";
  btn.addEventListener("click", onClick);
  return btn;
}

/**
 * Wire the Setup & Config cards and generalized reinstall banner.
 * @param {SetupPanelDeps} deps
 */
export function initSetupPanel(deps) {
  const dom = {
    setupPanel: byId("setup-panel"),
    agentsRoot: byId("setup-agents"),
    banner: byId("crashkeep-banner"),
    reinstallList: byId("reinstall-list"),
  };
  let platform = "darwin";

  /** @param {string} next */
  function setPlatform(next) {
    platform = next || "darwin";
  }

  /** @param {boolean} busy */
  function setBusy(busy) {
    for (const root of [dom.agentsRoot, dom.reinstallList]) {
      for (const ctrl of root.querySelectorAll("button, input")) {
        /** @type {HTMLButtonElement | HTMLInputElement} */ (ctrl).disabled =
          busy;
      }
    }
  }

  /** Pick a folder or file via the native PageAppLive bridge. */
  async function pickNativePath(action, request) {
    try {
      const reply = await deps.postToHost(action, request);
      return typeof reply?.path === "string" && reply.path ? reply.path : null;
    } catch (err) {
      deps.showToast(errorMessage(err, "Could not open picker."));
      return null;
    }
  }

  /** Run a lifecycle or config action and refresh state. */
  async function runAgentAction(action, request, successMessage) {
    deps.setBusy(true);
    try {
      const reply = await deps.invokeBridge(action, request);
      if (!reply?.ok) {
        deps.showToast(reply?.error ?? `${action} failed.`);
        return;
      }
      renderAgents(reply);
      renderReinstallBanner(reply);
      deps.showToast(successMessage);
      await deps.reloadAll();
    } catch (err) {
      deps.showToast(errorMessage(err, `${action} failed.`));
    } finally {
      deps.setBusy(false);
    }
  }

  let confirming = false;

  /** @param {string} agent */
  async function confirmAndUninstall(agent) {
    if (confirming) return;
    confirming = true;
    deps.setBusy(true);
    let confirmed = false;
    try {
      const reply = await deps.postToHost(
        "confirm",
        uninstallConfirmWords(agent, platform),
      );
      confirmed = Boolean(reply?.confirmed);
    } catch (err) {
      deps.showToast(errorMessage(err, "Confirmation canceled."));
      return;
    } finally {
      confirming = false;
      deps.setBusy(false);
    }
    if (!confirmed) {
      return;
    }
    await runAgentAction(
      "uninstall-agent",
      { action: "uninstall-agent", agent },
      `${agent} agent uninstalled.`,
    );
  }

  /** Render generalized reinstall notices for any of the three agents. */
  function renderReinstallBanner(reply) {
    const notices = normalizeNotices(reply);
    dom.reinstallList.replaceChildren();
    dom.banner.hidden = notices.length === 0;
    for (const notice of notices) {
      const row = makeNode("div", "banner-row", "");
      const body = makeNode("div", "banner-body", "");
      body.append(
        makeNode("strong", "", `${notice.agent} needs attention: `),
        makeNode("span", "", notice.note),
      );
      const btn = makeButton(
        `Reinstall ${notice.agent}`,
        "btn btn-accent btn-small",
        () => {
          void runAgentAction(
            "reinstall-agent",
            { action: "reinstall-agent", agent: notice.agent },
            `${notice.agent} reinstalled.`,
          );
        },
      );
      row.append(body, btn);
      dom.reinstallList.appendChild(row);
    }
  }

  /** Build a labeled text input with optional native picker/clear buttons. */
  function makeFieldRow(
    agent,
    labelText,
    fieldName,
    initialValue,
    placeholder,
    buttons = [],
  ) {
    const inputId = `setup-${agent}-${fieldName.replaceAll("_", "-")}`;
    const wrap = makeNode("div", "field", "");
    const label = /** @type {HTMLLabelElement} */ (
      makeNode("label", "", labelText)
    );
    label.htmlFor = inputId;
    const row = makeNode("div", "setup-path-row", "");
    const input = /** @type {HTMLInputElement} */ (
      Object.assign(document.createElement("input"), {
        id: inputId,
        type: "text",
        value: initialValue,
        placeholder,
      })
    );
    input.setAttribute("data-field", fieldName);
    row.append(input, ...buttons);
    wrap.append(label, row);
    return { wrap, input };
  }

  /**
   * Build a Clear button that empties `input`.
   * @param {() => HTMLInputElement} getInput
   */
  const clearBtn = (getInput) =>
    makeButton("Clear", "btn btn-small", () => {
      getInput().value = "";
    });

  /** Build a folder-picker button that assigns the chosen path to `onPick`. */
  function folderPickBtn(label, onPick) {
    return makeButton(label, "btn btn-small", async () => {
      const picked = await pickNativePath("choose-folder", {});
      if (picked) {
        onPick(picked);
      }
    });
  }

  /** Build an editable folder list with Add and Remove buttons. */
  function makeFolderList(labelText, items) {
    const wrap = makeNode("div", "field", "");
    const header = makeNode("div", "setup-list-header", "");
    const list = makeNode("ul", "setup-source-list", "");
    const paint = () => {
      list.replaceChildren();
      items.forEach((folder, idx) => {
        const li = makeNode("li", "setup-source-row", "");
        li.append(
          makeNode("code", "setup-source-path", folder),
          makeButton("Remove", "btn btn-small", () => {
            items.splice(idx, 1);
            paint();
          }),
        );
        list.appendChild(li);
      });
    };
    header.append(
      makeNode("label", "", labelText),
      makeButton("Add folder…", "btn btn-small", async () => {
        const picked = await pickNativePath("choose-folder", {});
        if (picked && !items.includes(picked)) {
          items.push(picked);
          paint();
        }
      }),
    );
    paint();
    wrap.append(header, list);
    return wrap;
  }

  /** Build one Setup & Config card for `agent`. */
  function buildAgentCard(agent, agentState) {
    const meta = agentMeta(agent, platform);
    const badge = agentBadge(agentState);
    const card = makeNode("section", "card setup-card", "");
    const header = makeNode("div", "card-header", "");
    const titleWrap = makeNode("div", "setup-card-title", "");
    titleWrap.append(
      makeNode("h3", "", `${meta.title} (${agent})`),
      makeNode("span", badge.cls, badge.label),
    );
    header.appendChild(titleWrap);
    card.append(header, makeNode("p", "meta-text", meta.subtitle));
    if (agentState?.unsupported) {
      card.appendChild(makeNode("p", "meta-text", "Only available on macOS."));
      return card;
    }
    if (!agentState?.available) {
      card.appendChild(
        makeNode("p", "meta-text", `${agent}.py was not found beside menubar.`),
      );
      return card;
    }

    const initial = effectiveFields(agent, agentState);
    const ph = (name) => pathPlaceholder(name, platform);
    /** @type {() => Record<string, any>} */
    let readFields;

    if (agent === "crashkeep") {
      const archiveRow = makeFieldRow(
        agent,
        "Archive folder",
        "archive",
        initial.archive,
        ph("crash-archive"),
        [folderPickBtn("Choose…", (p) => (archiveRow.input.value = p))],
      );
      const dailyRow =
        platform === "win32"
          ? null
          : makeFieldRow(
              agent,
              "Daily run time (HH:MM)",
              "daily_at",
              initial.daily_at,
              "12:00",
            );
      const inboxRow = makeFieldRow(
        agent,
        "Inbox folder (optional)",
        "inbox",
        initial.inbox,
        "Leave empty to disable inbox",
        [
          folderPickBtn("Choose…", (p) => (inboxRow.input.value = p)),
          clearBtn(() => inboxRow.input),
        ],
      );
      const sources = [...initial.sources];
      const extraSources = [...initial.extra_sources];
      card.append(
        archiveRow.wrap,
        ...(dailyRow ? [dailyRow.wrap] : []),
        inboxRow.wrap,
        makeFolderList("Watched sources", sources),
        makeFolderList("Extra sources", extraSources),
      );
      readFields = () => ({
        archive: archiveRow.input.value,
        daily_at: dailyRow ? dailyRow.input.value : "",
        inbox: inboxRow.input.value,
        sources,
        extra_sources: extraSources,
      });
    } else if (agent === "crashsieve") {
      let createStore = false;
      const storePick = makeButton("Choose…", "btn btn-small", async () => {
        const picked = await pickNativePath("choose-file", {
          extensions: ["toml"],
        });
        if (picked) {
          createStore = false;
          storeRow.input.value = picked;
        }
      });
      const storeNew = folderPickBtn("New in folder…", (p) => {
        createStore = true;
        storeRow.input.value = joinPath(p, "signatures.toml", platform);
      });
      const storeRow = makeFieldRow(
        agent,
        "Signature store file (.toml)",
        "store",
        initial.store,
        ph("signatures.toml"),
        [storePick, storeNew],
      );
      storeRow.input.addEventListener("input", () => (createStore = false));
      const dailyRow = makeFieldRow(
        agent,
        "Daily alert time (HH:MM)",
        "daily_at",
        initial.daily_at,
        "12:15",
      );
      const ledgerRow = makeFieldRow(
        agent,
        "Ledger file (optional)",
        "ledger",
        initial.ledger,
        ph("triage-ledger.md"),
        [
          folderPickBtn(
            "Folder…",
            (p) =>
              (ledgerRow.input.value = joinPath(
                p,
                "triage-ledger.md",
                platform,
              )),
          ),
          clearBtn(() => ledgerRow.input),
        ],
      );
      const evidenceRow = makeFieldRow(
        agent,
        "Evidence root folder (optional)",
        "evidence_root",
        initial.evidence_root,
        ph("evidence"),
        [
          folderPickBtn("Choose…", (p) => (evidenceRow.input.value = p)),
          clearBtn(() => evidenceRow.input),
        ],
      );
      card.append(
        storeRow.wrap,
        dailyRow.wrap,
        ledgerRow.wrap,
        evidenceRow.wrap,
      );
      readFields = () => ({
        store: storeRow.input.value,
        create_store: createStore,
        daily_at: dailyRow.input.value,
        ledger: ledgerRow.input.value,
        evidence_root: evidenceRow.input.value,
      });
    } else {
      const dailyRow = makeFieldRow(
        agent,
        "Daily pull time (HH:MM)",
        "daily_at",
        initial.daily_at,
        "12:40",
      );
      card.append(dailyRow.wrap);
      readFields = () => ({ daily_at: dailyRow.input.value });
    }

    const submitAgent = (forInstall, action, msg) => () => {
      const checked = validateAgentForm(agent, readFields(), { forInstall });
      if (!checked.ok || !checked.payload) {
        deps.showToast(String(checked.error));
        return;
      }
      void runAgentAction(action, checked.payload, msg);
    };
    const actions = makeNode("div", "drawer-actions setup-card-actions", "");
    actions.appendChild(
      makeButton(
        "Save",
        "btn btn-secondary btn-small",
        submitAgent(false, "save-config", `${agent} configuration saved.`),
      ),
    );
    if (agentState.installed) {
      actions.append(
        makeButton("Reinstall", "btn btn-primary btn-small", () => {
          void runAgentAction(
            "reinstall-agent",
            { action: "reinstall-agent", agent },
            `${agent} reinstalled.`,
          );
        }),
        makeButton("Uninstall", "btn btn-secondary btn-small", () => {
          void confirmAndUninstall(agent);
        }),
      );
    } else {
      actions.appendChild(
        makeButton(
          "Install",
          "btn btn-primary btn-small",
          submitAgent(true, "install-agent", `${agent} installed.`),
        ),
      );
    }
    card.appendChild(actions);
    return card;
  }

  /** @param {any} reply */
  function renderAgents(reply) {
    if (typeof reply.platform === "string" && reply.platform) {
      platform = reply.platform;
    }
    const agents = reply.agents ?? {};
    dom.agentsRoot.replaceChildren();
    for (const agent of AGENT_ORDER) {
      dom.agentsRoot.appendChild(buildAgentCard(agent, agents[agent]));
    }
  }

  async function loadSetupState() {
    deps.setBusy(true);
    try {
      const reply = await deps.invokeBridge("setup-state", {
        action: "setup-state",
      });
      if (!reply?.ok) {
        deps.showToast(reply?.error ?? "Could not load setup state.");
        return;
      }
      renderAgents(reply);
      renderReinstallBanner(reply);
    } catch (err) {
      deps.showToast(errorMessage(err, "Could not load setup state."));
    } finally {
      deps.setBusy(false);
    }
  }

  function open() {
    deps.showOnlyPanel(dom.setupPanel);
    void loadSetupState();
  }

  return { open, loadSetupState, renderReinstallBanner, setBusy, setPlatform };
}
