/**
 * DOM and bridge tests for setup_panel.js (100% branch, line, and function coverage).
 */
import assert from "node:assert/strict";
import test from "node:test";
import { setImmediate } from "node:timers";
import { initSetupPanel } from "./setup_panel.js";

const settle = () => new Promise((resolve) => setImmediate(resolve));

class FakeEl {
  constructor(tag) {
    Object.assign(this, {
      tag,
      children: [],
      parent: null,
      text: "",
      hidden: false,
      disabled: false,
      className: "",
      value: "",
      type: "",
      placeholder: "",
      attributes: {},
      listeners: {},
    });
  }
  get textContent() {
    return this.text + this.children.map((c) => c.textContent).join("");
  }
  set textContent(v) {
    this.replaceChildren();
    this.text = String(v);
  }
  append(...nodes) {
    for (const n of nodes) {
      n.parent = this;
      this.children.push(n);
    }
  }
  appendChild(n) {
    this.append(n);
    return n;
  }
  replaceChildren(...nodes) {
    this.text = "";
    this.children = [];
    this.append(...nodes);
  }
  all() {
    return [this, ...this.children.flatMap((c) => c.all())];
  }
  querySelectorAll(sel) {
    const tags = sel.split(",").map((s) => s.trim().toLowerCase());
    return this.all().filter((n) => tags.includes(n.tag.toLowerCase()));
  }
  setAttribute(k, v) {
    this.attributes[k] = String(v);
  }
  addEventListener(k, fn) {
    this.listeners[k] = fn;
  }
  fire(k) {
    this.listeners[k]?.({ preventDefault() {} });
  }
}

function makeDom(answers) {
  const byId = new Map([
    ["setup-panel", new FakeEl("section")],
    ["setup-agents", new FakeEl("div")],
    ["crashkeep-banner", new FakeEl("section")],
    ["reinstall-list", new FakeEl("div")],
  ]);
  byId.get("setup-panel").hidden = true;
  byId.get("crashkeep-banner").hidden = true;
  globalThis.document = {
    createElement: (tag) => new FakeEl(tag),
    getElementById: (id) => byId.get(id) ?? null,
  };
  const calls = [];
  const hostCalls = [];
  const toasts = [];
  let busyCount = 0;
  let reloaded = 0;
  const panel = initSetupPanel({
    invokeBridge: async (action, req) => {
      calls.push({ action, req });
      const ans = answers[action];
      return typeof ans === "function" ? await ans(req) : ans;
    },
    postToHost: async (action, req) => {
      hostCalls.push({ action, req });
      const ans = answers[action];
      return typeof ans === "function" ? await ans(req) : ans;
    },
    setBusy: (b) => {
      busyCount += b ? 1 : -1;
    },
    showToast: (t) => toasts.push(t),
    reloadAll: async () => {
      reloaded += 1;
    },
    showOnlyPanel: (active) => {
      byId.get("setup-panel").hidden = active !== byId.get("setup-panel");
    },
  });
  const findBtn = (root, text) =>
    root.all().find((n) => n.tag === "button" && n.textContent === text);
  const findBtns = (root, text) =>
    root.all().filter((n) => n.tag === "button" && n.textContent === text);
  const findInput = (root, name) =>
    root
      .all()
      .find((n) => n.tag === "input" && n.attributes["data-field"] === name);
  return {
    byId,
    panel,
    calls,
    hostCalls,
    toasts,
    findBtn,
    findBtns,
    findInput,
    getBusy: () => busyCount,
    getReloaded: () => reloaded,
  };
}

const SAMPLE_STATE = {
  ok: true,
  reinstall_notices: [{ agent: "crashkeep", note: "new folder; reinstall" }],
  agents: {
    crashkeep: {
      available: true,
      configured: true,
      installed: true,
      needs_reinstall: true,
      reinstall_reason: "new folder; reinstall",
      config: {
        archive: "/archive",
        daily_at: "08:00",
        inbox: "/inbox",
        sources: ["~/Library/Logs/DiagnosticReports"],
        extra_sources: ["/extra"],
      },
      defaults: {
        daily_at: "09:00",
        sources: ["~/Library/Logs/DiagnosticReports"],
      },
    },
    crashsieve: {
      available: true,
      configured: false,
      installed: false,
      needs_reinstall: false,
      reinstall_reason: null,
      config: {},
      defaults: { daily_at: "09:15", store: "", ledger: "", evidence_root: "" },
    },
    devicepull: {
      available: true,
      configured: true,
      installed: false,
      needs_reinstall: false,
      reinstall_reason: null,
      config: { daily_at: "09:30" },
      defaults: { daily_at: "09:30" },
    },
  },
};

test("setup_panel renders banner, cards, native pickers, confirm, and actions", async () => {
  let confirmReply = { confirmed: true };
  let folderReply = { path: "/picked/dir" };
  const fileReply = { path: "/picked/store.toml" };
  const kit = makeDom({
    "setup-state": SAMPLE_STATE,
    "install-agent": SAMPLE_STATE,
    "reinstall-agent": { ...SAMPLE_STATE, reinstall_notices: [] },
    "uninstall-agent": SAMPLE_STATE,
    "save-config": { ...SAMPLE_STATE, reinstalled: true },
    "choose-folder": () => folderReply,
    "choose-file": () => fileReply,
    confirm: () => confirmReply,
  });

  // Reinstall banner with one-click reinstall.
  kit.panel.renderReinstallBanner(SAMPLE_STATE);
  assert.equal(kit.byId.get("crashkeep-banner").hidden, false);
  const bannerBtn = kit.findBtn(
    kit.byId.get("reinstall-list"),
    "Reinstall crashkeep",
  );
  assert.ok(bannerBtn);
  bannerBtn.fire("click");
  await settle();
  assert.equal(kit.calls[0].action, "reinstall-agent");
  assert.equal(kit.calls[0].req.agent, "crashkeep");
  assert.equal(kit.byId.get("crashkeep-banner").hidden, true);
  assert.equal(kit.getReloaded(), 1);

  // Open setup panel and load cards.
  kit.panel.open();
  await settle();
  assert.equal(kit.byId.get("setup-panel").hidden, false);
  const cards = kit.byId.get("setup-agents").children;
  assert.equal(cards.length, 3);

  // Crashkeep card: choose archive & inbox, clear inbox, add/remove source & extra source, save, reinstall, uninstall.
  const ckCard = cards[0];
  kit.findBtns(ckCard, "Choose…")[0].fire("click");
  await settle();
  assert.equal(kit.findInput(ckCard, "archive").value, "/picked/dir");
  kit.findBtns(ckCard, "Choose…")[1].fire("click");
  await settle();
  assert.equal(kit.findInput(ckCard, "inbox").value, "/picked/dir");
  folderReply = { path: null };
  kit.findBtns(ckCard, "Choose…")[0].fire("click");
  kit.findBtns(ckCard, "Choose…")[1].fire("click");
  await settle();
  folderReply = { path: "/picked/dir" };
  kit.findBtn(ckCard, "Clear").fire("click");
  assert.equal(kit.findInput(ckCard, "inbox").value, "");
  kit.findBtns(ckCard, "Add folder…")[0].fire("click");
  await settle();
  // Adding the same folder twice is a no-op.
  kit.findBtns(ckCard, "Add folder…")[0].fire("click");
  await settle();
  kit.findBtns(ckCard, "Add folder…")[1].fire("click");
  await settle();
  kit.findBtns(ckCard, "Remove")[0].fire("click");
  kit.findBtn(ckCard, "Save").fire("click");
  await settle();
  assert.ok(
    kit.calls.some(
      (c) => c.action === "save-config" && c.req.agent === "crashkeep",
    ),
  );

  // Reinstall button on installed card.
  kit
    .findBtn(kit.byId.get("setup-agents").children[0], "Reinstall")
    .fire("click");
  await settle();

  // Uninstall canceled via confirm (including re-entrant click) does not call uninstall-agent.
  confirmReply = { confirmed: false };
  const uBtn = kit.findBtn(kit.byId.get("setup-agents").children[0], "Uninstall");
  uBtn.fire("click");
  uBtn.fire("click");
  await settle();
  assert.equal(
    kit.calls.some((c) => c.action === "uninstall-agent"),
    false,
  );

  // Uninstall confirmed calls uninstall-agent.
  confirmReply = { confirmed: true };
  uBtn.fire("click");
  await settle();
  assert.equal(
    kit.calls.some((c) => c.action === "uninstall-agent"),
    true,
  );

  // Crashsieve card: choose existing store, new in folder, ledger/evidence pickers & clear, install.
  const csCard = kit.byId.get("setup-agents").children[1];
  kit.findBtn(csCard, "Choose…").fire("click");
  await settle();
  assert.equal(kit.findInput(csCard, "store").value, "/picked/store.toml");
  kit.findBtn(csCard, "New in folder…").fire("click");
  await settle();
  assert.equal(
    kit.findInput(csCard, "store").value,
    "/picked/dir/signatures.toml",
  );
  kit.findBtn(csCard, "Folder…").fire("click");
  await settle();
  assert.equal(
    kit.findInput(csCard, "ledger").value,
    "/picked/dir/triage-ledger.md",
  );
  kit.findBtns(csCard, "Choose…")[1].fire("click");
  await settle();
  assert.equal(kit.findInput(csCard, "evidence_root").value, "/picked/dir");
  folderReply = { path: null };
  kit.findBtn(csCard, "Folder…").fire("click");
  kit.findBtns(csCard, "Choose…")[1].fire("click");
  await settle();
  folderReply = { path: "/picked/dir" };
  kit.findBtns(csCard, "Clear")[0].fire("click");
  kit.findBtns(csCard, "Clear")[1].fire("click");
  assert.equal(kit.findInput(csCard, "ledger").value, "");
  assert.equal(kit.findInput(csCard, "evidence_root").value, "");
  kit.findBtn(csCard, "Install").fire("click");
  await settle();
  assert.ok(
    kit.calls.some(
      (c) => c.action === "install-agent" && c.req.agent === "crashsieve",
    ),
  );

  // Devicepull card: save and install.
  const dpCard = kit.byId.get("setup-agents").children[2];
  kit.findBtn(dpCard, "Save").fire("click");
  await settle();
  assert.ok(
    kit.calls.some(
      (c) => c.action === "save-config" && c.req.agent === "devicepull",
    ),
  );
  kit.panel.setBusy(true);
  kit.panel.setBusy(false);
  assert.equal(kit.getBusy(), 0);
});

test("setup_panel handles bridge errors, invalid form, and unavailable agent", async () => {
  const kit = makeDom({
    "setup-state": {
      ok: true,
      reinstall_notices: [],
      agents: {
        crashkeep: { available: false },
        crashsieve: {
          available: true,
          configured: false,
          installed: false,
          config: {},
          defaults: { daily_at: "09:15" },
        },
        devicepull: {
          available: true,
          configured: false,
          installed: false,
          config: {},
          defaults: { daily_at: "09:30" },
        },
      },
    },
    "install-agent": { ok: false, error: "install boom" },
    "reinstall-agent": () => {
      throw new Error("bridge down");
    },
    "choose-folder": () => {
      throw new Error("picker failed");
    },
    "choose-file": { path: null },
    confirm: () => {
      throw new Error("confirm failed");
    },
  });

  await kit.panel.loadSetupState();
  const csCard = kit.byId.get("setup-agents").children[1];
  // Empty store triggers validation toast without bridge call (both Install and Save).
  kit.findBtn(csCard, "Install").fire("click");
  kit.findBtn(csCard, "Save").fire("click");
  await settle();
  assert.equal(kit.calls.filter((c) => c.action === "install-agent").length, 0);

  // Set store and trigger backend error reply (with and without error message).
  const storeInput = kit.findInput(csCard, "store");
  storeInput.value = "/tmp/s.toml";
  storeInput.fire("input");
  kit.findBtn(csCard, "Install").fire("click");
  await settle();
  assert.ok(kit.toasts.some((t) => t.includes("install boom")));

  // Unsupported agent (e.g. devicepull on Windows) shows macOS-only notice,
  // crashkeep hides daily_at, and Windows path separators/copy are used.
  const winKit = makeDom({
    "setup-state": {
      ok: true,
      platform: "win32",
      reinstall_notices: [],
      agents: {
        crashkeep: {
          available: true,
          configured: true,
          installed: false,
          config: { archive: "C:\\archive", sources: ["C:\\dumps"] },
          defaults: {},
        },
        crashsieve: {
          available: true,
          configured: false,
          installed: false,
          config: {},
          defaults: { daily_at: "09:15" },
        },
        devicepull: { available: false, unsupported: true },
      },
    },
    "install-agent": { ok: true, platform: "win32", agents: {} },
    "choose-folder": { path: "C:\\picked" },
  });
  winKit.panel.setPlatform("win32");
  winKit.panel.setPlatform("");
  await winKit.panel.loadSetupState();
  const [winCk, winCs, winDp] = winKit.byId.get("setup-agents").children;
  assert.match(winCk.children[1].textContent, /Windows/);
  assert.equal(winKit.findInput(winCk, "daily_at"), undefined);
  assert.equal(
    winKit.findInput(winCk, "archive").placeholder,
    "C:\\path\\to\\crash-archive",
  );
  winKit.findBtn(winCk, "Install").fire("click");
  await settle();
  assert.equal(winKit.calls.at(-1).req.daily_at, undefined);
  winKit.findBtn(winCs, "New in folder…").fire("click");
  await settle();
  assert.equal(
    winKit.findInput(winCs, "store").value,
    "C:\\picked\\signatures.toml",
  );
  assert.match(winDp.children[2].textContent, /Only available on macOS/);

  // Confirm throwing an error shows toast and skips uninstall.
  const instKit = makeDom({
    "setup-state": {
      ok: true,
      reinstall_notices: [],
      agents: {
        devicepull: {
          available: true,
          configured: true,
          installed: true,
          config: { daily_at: "09:30" },
        },
      },
    },
    confirm: () => {
      throw "non-error-confirm";
    },
  });
  await instKit.panel.loadSetupState();
  instKit
    .findBtn(instKit.byId.get("setup-agents").children[2], "Uninstall")
    .fire("click");
  await settle();
  assert.ok(instKit.toasts.some((t) => t.includes("Confirmation canceled.")));

  // Missing error field fallback on ok:false reply, and missing agents map.
  const fallbackKit = makeDom({
    "setup-state": { ok: false },
    "reinstall-agent": { ok: false },
  });
  await fallbackKit.panel.loadSetupState();
  assert.ok(
    fallbackKit.toasts.some((t) => t.includes("Could not load setup state.")),
  );
  fallbackKit.panel.renderReinstallBanner({
    reinstall_notices: [{ agent: "crashkeep", note: "drift" }],
  });
  fallbackKit
    .findBtn(fallbackKit.byId.get("reinstall-list"), "Reinstall crashkeep")
    .fire("click");
  await settle();
  assert.ok(
    fallbackKit.toasts.some((t) => t.includes("reinstall-agent failed.")),
  );

  // ok:true with no agents key renders 3 unavailable cards.
  const emptyAgentsKit = makeDom({ "setup-state": { ok: true } });
  await emptyAgentsKit.panel.loadSetupState();
  assert.equal(emptyAgentsKit.byId.get("setup-agents").children.length, 3);

  // Picker error and null path are handled cleanly.
  kit.findBtn(csCard, "Choose…").fire("click");
  await settle();
  kit.findBtn(csCard, "New in folder…").fire("click");
  await settle();
  assert.ok(kit.toasts.some((t) => t.includes("picker failed")));

  // Banner reinstall exception shows toast.
  kit.panel.renderReinstallBanner({
    reinstall_notices: [{ agent: "devicepull", note: "reinstall needed" }],
  });
  kit
    .findBtn(kit.byId.get("reinstall-list"), "Reinstall devicepull")
    .fire("click");
  await settle();
  assert.ok(kit.toasts.some((t) => t.includes("bridge down")));

  // setup-state error reply & thrown error.
  const badKit = makeDom({ "setup-state": { ok: false, error: "no state" } });
  await badKit.panel.loadSetupState();
  assert.ok(badKit.toasts.some((t) => t.includes("no state")));

  const throwKit = makeDom({
    "setup-state": () => {
      throw new Error("offline");
    },
  });
  await throwKit.panel.loadSetupState();
  assert.ok(throwKit.toasts.some((t) => t.includes("offline")));
});
