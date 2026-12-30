/**
 * A small stand-in for the DOM and the bridge, as much as the Devices panel's tests need.
 */
import assert from "node:assert/strict";
import { setImmediate } from "node:timers";
import { initDevicesPanel } from "./devices_panel.js";
import { serialQueue } from "./devices_state.js";

/** As much of an element as the panel uses, with a browser's own focus rules. */
class FakeElement {
  constructor(tag) {
    Object.assign(this, { tag, children: [], parent: null, text: "" });
    Object.assign(this, { hidden: false, className: "", value: "" });
    Object.assign(this, { dataset: {}, attributes: {}, listeners: {} });
  }
  get textContent() {
    return this.text + this.children.map((c) => c.textContent).join("");
  }
  set textContent(value) {
    this.replaceChildren();
    this.text = String(value);
  }
  append(...nodes) {
    for (const node of nodes) {
      node.remove();
      node.parent = this;
      this.children.push(node);
    }
  }
  remove() {
    if (this.contains(page.focused)) page.focused = page.root;
    if (this.parent) {
      this.parent.children = this.parent.children.filter((c) => c !== this);
    }
    this.parent = null;
  }
  replaceChildren(...nodes) {
    this.text = "";
    for (const child of [...this.children]) child.remove();
    this.append(...nodes);
  }
  all() {
    return [this, ...this.children.flatMap((child) => child.all())];
  }
  contains(node) {
    return this.all().includes(node);
  }
  closest(selector) {
    assert.equal(selector, "[hidden]");
    return this.hidden ? this : (this.parent?.closest(selector) ?? null);
  }
  querySelectorAll(selector) {
    assert.equal(selector, "[data-call]");
    return this.all().filter((node) => node.dataset.call !== undefined);
  }
  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }
  getAttribute(name) {
    return this.attributes[name] ?? null;
  }
  addEventListener(kind, listener) {
    this.listeners[kind] = listener;
  }
  fire(kind, fields = {}) {
    const event = { prevented: false, ...fields };
    event.preventDefault = () => (event.prevented = true);
    this.listeners[kind]?.(event);
    return event;
  }
  focus() {
    if (page.root.contains(this) && !this.closest("[hidden]")) {
      page.focused = this;
    }
  }
}

export const page = { root: null, focused: null, byId: new Map() };
const IDS = [
  "devices-panel",
  "devices-toggle-btn",
  "devices-heading",
  "devices-summary",
  "device-add-btn",
  "device-pull-btn",
  "devices-message",
  "devices-archiving",
  "device-choices",
  "device-list",
];

globalThis.document = {
  createElement: (tag) => new FakeElement(tag),
  getElementById: (id) => page.byId.get(id) ?? null,
  get activeElement() {
    return page.focused;
  },
};

/** Let every promise already able to settle do so. */
export const settle = () => new Promise((resolve) => setImmediate(resolve));

/** A fresh page and panel over `answers`: a reply, or a function giving one, per action. */
export function makePanel(answers) {
  page.root = new FakeElement("body");
  page.focused = page.root;
  page.byId = new Map(IDS.map((id) => [id, new FakeElement(id)]));
  const el = (id) => page.byId.get(id);
  const panel = el("devices-panel");
  panel.hidden = true;
  panel.append(...IDS.slice(2).map(el));
  page.root.append(el("devices-toggle-btn"), panel);
  const kit = { calls: [], waits: [], clock: 0, answers, el, panel };
  const usual = { ok: true, running: false, agent: "on", archiving: true };
  // One call at a time, as the page's own bridge runs them.
  const queue = serialQueue();
  const controls = initDevicesPanel({
    invokeBridge: (action, request) =>
      queue(async () => {
        kit.calls.push(request);
        assert.equal(request.action, action);
        const answer = kit.answers[action];
        const said = await (typeof answer === "function"
          ? answer(request)
          : answer);
        return action === "devices" ? { ...usual, devices: [], ...said } : said;
      }),
    showOnlyPanel: (active) => (panel.hidden = active !== panel),
    wait: (ms) => new Promise((done) => kit.waits.push({ ms, done })),
    now: () => kit.clock,
  });
  kit.open = async (adding = false) => {
    controls.open(adding);
    await settle();
  };
  kit.setUnsupported = controls.setUnsupported;
  kit.onHide = controls.onHide;
  kit.press = async (node) => {
    node.focus();
    node.fire("click");
    await settle();
  };
  kit.tick = async () => {
    const { ms, done } = kit.waits.shift();
    kit.clock += ms;
    done();
    await settle();
  };
  kit.named = (name) =>
    panel
      .all()
      .find(
        (node) =>
          (node.getAttribute("aria-label") ?? node.textContent) === name &&
          ["button", "input"].includes(node.tag) &&
          !node.closest("[hidden]"),
      );
  kit.message = () => el("devices-message").textContent;
  kit.count = (action) => kit.calls.filter((c) => c.action === action).length;
  kit.off = (node) => node.getAttribute("aria-disabled") === "true";
  return kit;
}

/** Invented devices, and devicepull's answers about them. */
export const SINCE = "2021-03-04T05:06:07+00:00";
export const LATER = "2021-03-04T05:06:09+00:00";
export const phone = {
  id: "fake-0001",
  label: "Phone",
  enabled: true,
  last_attempt: null,
  last_success: null,
  files_added: 0,
  problem: null,
};
export const tablet = { ...phone, id: "fake-0002", label: "<b>Tablet</b>" };

export const added = (pull) => ({
  ok: true,
  outcome: "added",
  message: "Phone was added.",
  device: { id: phone.id, model: "Phone" },
  choices: [],
  pull,
  since: SINCE,
});
export const pulled = (pull) => ({
  ok: true,
  pull,
  message: "Copying.",
  since: SINCE,
});

/** Type `name` into the open rename form for `label` and submit it. */
export async function saveName(kit, label, name) {
  const field = kit.named(`Name for ${label}`);
  field.value = name;
  const event = field.parent.parent.fire("submit");
  assert.equal(event.prevented, true);
  await settle();
}
