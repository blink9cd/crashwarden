/**
 * The Devices panel: its calls to devicepull, one at a time, and what their answers show.
 * Every row shows devicepull's own answer, never what was clicked (`devices_rows.js`).
 */

import {
  deviceNames,
  distinctNames,
  followPull,
  newResults,
  summarizeDevices,
} from "./devices_state.js";
import {
  KEEP_NOTE,
  makeButton,
  makeDeviceRow,
  onPress,
} from "./devices_rows.js";
import { byId, makeNode } from "./triage_panels.js";

/** @typedef {import('./devices_state.js').DevicesReply} DevicesReply */
/**
 * @typedef {object} DevicesDeps
 * @property {(action: string, request: Record<string, unknown>) => Promise<any>} invokeBridge
 * @property {(active: HTMLElement | null) => void} showOnlyPanel
 * @property {(ms: number) => Promise<void>} [wait]
 * @property {() => number} [now]
 */
const FAILED = "The request failed.";
/** The pull answers that mean a run is going, so there is a result to wait for. */
const GOING = ["started", "running"];

/** What to say when a followed pull ends without every result. */
const END_WORDS = {
  late: "The pull is still running. Open this panel again later to see its result.",
  unknown:
    "The pull's result is not known yet. Open this panel again later to see it.",
  missed:
    "The pull ended before every device was tried. Choose Pull now to try again.",
};

/**
 * @param {number} ms
 * @returns {Promise<void>}
 */
// Tests replace the wait, so the real timer never runs under them.
/* node:coverage ignore next 2 */
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** @param {unknown} err */
const errorText = (err) => (err instanceof Error ? err.message : FAILED);

/**
 * Wire the panel; `open(true)` also starts looking for a device to add.
 * @param {DevicesDeps} deps
 */
export function initDevicesPanel(deps) {
  const { invokeBridge, showOnlyPanel, wait = sleep, now = Date.now } = deps;
  const toggleBtn = /** @type {HTMLButtonElement} */ (
    byId("devices-toggle-btn")
  );
  const panel = byId("devices-panel");
  const heading = byId("devices-heading");
  const summary = byId("devices-summary");
  const addBtn = byId("device-add-btn");
  const pullBtn = byId("device-pull-btn");
  const message = byId("devices-message");
  const archiving = byId("devices-archiving");
  const choiceList = byId("device-choices");
  const deviceList = byId("device-list");
  const emptyRow = makeNode(
    "li",
    "meta-text",
    "Connect a device with a cable, unlock it, then choose Add device.",
  );

  /** @type {Map<string, ReturnType<typeof makeDeviceRow>>} */
  const rows = new Map();
  /** @type {DevicesReply | null} the last answer, kept while the panel is closed */
  let last = null;
  /** The next answer is the first since opening, so nothing in it has just landed. */
  let justOpened = true;
  /** @type {"add" | "other" | null} the changing call now going */
  let busy = null;
  /** The menu asked to add while another call was going. */
  let addNext = false;
  /** @type {string | null} what the next answer puts back over a failure to get one */
  let restore = null;
  let following = false;
  let unsupported = false;
  /** Goes up with each follow and each opening, so an older follow knows to stop. */
  let turn = 0;

  /** @param {boolean} flag */
  function setUnsupported(flag) {
    unsupported = Boolean(flag);
    toggleBtn.hidden = unsupported;
    toggleBtn.disabled = unsupported;
    if (unsupported && !panel.hidden) {
      addNext = false;
      showOnlyPanel(null);
    }
  }

  /**
   * @param {string} text
   * @param {boolean} [bad]
   */
  function say(text, bad = false) {
    message.textContent = text;
    message.className = bad
      ? "setup-result setup-result-error"
      : "setup-result";
    restore = null;
    emptyRow.hidden = false;
  }

  /**
   * Say how looking for a device went, in place of the empty list's own advice; while it
   * goes, the page's own line says so (`slow_calls.js`) and this is empty.
   * @param {string} text
   * @param {boolean} [bad]
   */
  function saySearch(text, bad = false) {
    say(text, bad);
    emptyRow.hidden = true;
  }

  /**
   * Say that the devices could not be read, until an answer comes. The empty list's own
   * advice stays as it was: a failed read says nothing new about whether it applies.
   * @param {unknown} err
   * @param {string} [done] what did work, and stays said
   */
  function sayUnread(err, done = restore ?? "") {
    const reason = errorText(err);
    const adviceHidden = emptyRow.hidden;
    say(
      done ? `${done} The devices could not be read again: ${reason}` : reason,
      true,
    );
    restore = done;
    emptyRow.hidden = adviceHidden;
  }

  /** Show what the last answer said of pulls, and mark the controls that must wait. */
  function paint() {
    const counted = last ? summarizeDevices(last, following) : "";
    // A live region: writing the same words again could have them read out again.
    if (summary.textContent !== counted) {
      summary.textContent = counted;
    }
    const pulling = last?.running === true;
    for (const each of panel.querySelectorAll("[data-call]")) {
      const node = /** @type {HTMLElement} */ (each);
      const waits =
        unsupported ||
        busy !== null ||
        (pulling && node.dataset.call === "pull");
      node.setAttribute("aria-disabled", String(waits));
    }
  }

  /**
   * Make `change`, moving the keyboard to the heading when it took away the focused control.
   * @param {() => void} change
   */
  function keepingFocus(change) {
    const held = document.activeElement;
    const ours = panel.contains(held);
    change();
    if (ours && (!panel.contains(held) || held?.closest("[hidden]"))) {
      heading.focus();
    }
  }

  /** @param {DevicesReply} reply */
  function drawRows(reply) {
    const ids = new Set(reply.devices.map((device) => device.id));
    for (const [id, row] of rows) {
      if (!ids.has(id)) {
        row.node.remove();
        rows.delete(id);
      }
    }
    emptyRow.remove();
    const names = deviceNames(reply.devices);
    for (const [i, device] of reply.devices.entries()) {
      let row = rows.get(device.id);
      if (!row) {
        row = makeDeviceRow(device, actions);
        rows.set(device.id, row);
        deviceList.append(row.node);
      }
      row.update(device, reply.running === true, names[i]);
    }
    if (reply.devices.length === 0) {
      deviceList.append(emptyRow);
    }
  }

  /** @param {DevicesReply & { archiving?: boolean, unsupported?: boolean }} reply */
  function draw(reply) {
    if (reply.unsupported === true) {
      last = reply;
      justOpened = false;
      unsupported = true;
      toggleBtn.hidden = true;
      toggleBtn.disabled = true;
      archiving.hidden = true;
      keepingFocus(() => {
        rows.clear();
        deviceList.replaceChildren();
      });
      say("Devices (iPhone, iPad, Apple TV) is only available on macOS.");
      paint();
      return;
    }
    const landed = newResults(justOpened ? null : last, reply);
    justOpened = false;
    last = reply;
    archiving.hidden = reply.archiving !== false;
    keepingFocus(() => drawRows(reply));
    if (restore !== null) {
      say(restore);
    }
    if (landed) {
      say(landed);
    }
    if (reply.running === true && !following) {
      void follow([], new Date(now()).toISOString());
    }
    paint();
  }

  /**
   * Ask for `action`, and throw its reason when it did not work.
   * @param {string} action
   * @param {Record<string, unknown>} [fields]
   */
  async function ask(action, fields = {}) {
    const reply = await invokeBridge(action, { action, ...fields });
    if (!reply.ok) {
      throw new Error(reply.error ?? FAILED);
    }
    return reply;
  }

  async function refresh() {
    const reply = await ask("devices");
    draw(reply);
    return reply;
  }

  /**
   * @param {string} [done] what did work, and stays said if the devices cannot be read
   * @returns {Promise<any>} the answer, or null once its failure is shown
   */
  async function tryRefresh(done) {
    try {
      return await refresh();
    } catch (err) {
      sayUnread(err, done);
      return null;
    }
  }

  /**
   * Read the devices while `words` stand, leaving the controls usable. A failure is added
   * to those words, and goes unsaid once others have replaced them.
   * @param {string} words
   */
  async function readBehind(words) {
    try {
      await refresh();
    } catch (err) {
      if (message.textContent === words) {
        sayUnread(err, words);
      }
    }
  }

  /**
   * Say that a change was made, whether or not the devices can be read again.
   * @param {string} words
   */
  async function refreshAfter(words) {
    if (await tryRefresh(words)) {
      say(words);
    }
  }

  /**
   * Make one changing call at a time, showing its failure and then the devices as they are.
   * @param {"add" | "other"} kind
   * @param {() => Promise<void>} call
   * @returns {Promise<boolean>} whether it worked
   */
  async function act(kind, call) {
    if (busy) {
      return false;
    }
    busy = kind;
    paint();
    let worked = true;
    try {
      await call();
    } catch (err) {
      worked = false;
      await tryRefresh();
      // Said last, so the failure that was asked about is the one left showing.
      (kind === "add" ? saySearch : say)(errorText(err), true);
    }
    busy = null;
    paint();
    if (addNext) {
      addNext = false;
      if (!panel.hidden) void add({});
    }
    return worked;
  }

  /** @returns {Promise<boolean>} whether the second pull is going */
  async function pullAgain() {
    try {
      const reply = await ask("device-pull");
      if (GOING.includes(reply.pull)) {
        return true;
      }
      say(reply.message);
    } catch (err) {
      say(errorText(err), true);
    }
    return false;
  }

  /**
   * @param {string[]} ids
   * @param {string} since
   */
  async function follow(ids, since) {
    if (panel.hidden) {
      return;
    }
    const mine = ++turn;
    following = true;
    paint();
    const end = await followPull({
      ids,
      since,
      ask: () => tryRefresh(),
      pullAgain,
      wait,
      now,
      active: () => mine === turn && !panel.hidden,
    });
    if (mine !== turn) {
      return;
    }
    following = false;
    paint();
    if (end === "late") {
      say(last?.running === true ? END_WORDS.late : END_WORDS.unknown);
    } else if (end === "missed") {
      say(END_WORDS.missed);
    }
  }

  /** @param {ReadonlyArray<{ id: string, model: string | null }>} choices */
  function showChoices(choices) {
    const labels = distinctNames(
      choices.map(({ id, model }) => ({ id, name: model || "Unknown model" })),
    );
    const buttons = choices.map((choice, i) => {
      const btn = makeButton("Add", "btn-primary");
      btn.setAttribute("aria-label", `Add ${labels[i]}`);
      onPress(btn, "change", () => void add({ id: choice.id }));
      return btn;
    });
    const items = buttons.map((btn, i) => {
      const item = makeNode("li", "device-row", "");
      item.append(makeNode("strong", "device-name", labels[i]), btn);
      return item;
    });
    keepingFocus(() => {
      choiceList.hidden = choices.length === 0;
      choiceList.replaceChildren(...items);
    });
    if (document.activeElement === addBtn) {
      buttons[0]?.focus();
    }
  }

  /** @param {{ id?: string }} chosen the found device to add, or none to look for one */
  async function add(chosen) {
    if (busy) {
      addNext = busy !== "add";
      return;
    }
    await act("add", async () => {
      saySearch("");
      const reply = await invokeBridge("device-add", {
        action: "device-add",
        ...chosen,
      });
      showChoices(reply.outcome === "choose" ? reply.choices : []);
      addBtn.textContent =
        reply.outcome === "none" ? "Look again" : "Add device";
      const words = reply.message ?? reply.error ?? FAILED;
      if (reply.outcome !== "added") {
        if (reply.outcome !== "choose") {
          // An add cut off by a time limit may have added the device all the same.
          await tryRefresh();
        }
        saySearch(words, !["choose", "none"].includes(reply.outcome));
        if (reply.outcome === "choose" && justOpened) {
          void readBehind(words);
        }
        return;
      }
      await refreshAfter(words);
      if (GOING.includes(reply.pull)) {
        void follow([reply.device.id], reply.since);
      }
    });
  }

  /** @type {import('./devices_rows.js').RowActions} */
  const actions = {
    pull: () =>
      void act("other", async () => {
        const reply = await ask("device-pull");
        say(reply.message);
        // Not refreshAfter: a result already in this answer must stay said.
        await tryRefresh(reply.message);
        if (GOING.includes(reply.pull)) {
          // Without a new answer, the devices known before are the ones to wait for.
          const ids = last?.devices.map((row) => row.id) ?? [];
          void follow(ids, reply.since);
        }
      }),
    rename: (device, name) =>
      act("other", async () => {
        await ask("device-rename", { id: device.id, name });
        await refreshAfter("Name saved.");
      }),
    flip: (device, called) =>
      void act("other", async () => {
        const enabled = !device.enabled;
        await ask("device-switch", { id: device.id, enabled });
        await refreshAfter(`${called} is switched ${enabled ? "on" : "off"}.`);
      }),
    remove: (device, called) =>
      void act("other", async () => {
        await ask("device-remove", { id: device.id });
        await refreshAfter(`${called} was removed. ${KEEP_NOTE}`);
      }),
  };

  /** @param {boolean} startAdding */
  function open(startAdding) {
    if (panel.hidden) {
      turn += 1;
      following = false;
      justOpened = true;
      (busy === "add" ? saySearch : say)("");
      paint();
      showChoices([]);
      addBtn.textContent = "Add device";
      showOnlyPanel(panel);
      if (!startAdding) {
        void tryRefresh();
      }
    }
    if (startAdding) {
      addBtn.focus();
      // The add reads the devices once it has searched. Calls run one at a time, so on a
      // busy computer a read before it would only keep the search waiting.
      void add({});
    }
  }

  onPress(addBtn, "change", () => void add({}));
  onPress(pullBtn, "pull", actions.pull);
  toggleBtn.addEventListener("click", () => {
    if (panel.hidden) {
      open(false);
    } else {
      addNext = false;
      showOnlyPanel(null);
    }
  });
  const onHide = () => {
    addNext = false;
  };
  return { open, setUnsupported, onHide };
}
