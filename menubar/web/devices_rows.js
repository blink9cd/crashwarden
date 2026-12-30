/**
 * One device's row in the Devices panel: its state, its controls, and the two forms that take
 * their place while renaming or removing.
 *
 * A row is changed in place, since a pull redraws it every 2 seconds while a name may be half
 * typed. Labels come from a device, so all text is set with textContent. A control that must
 * wait is marked aria-disabled rather than disabled, which would drop the keyboard's place.
 */

import { describeDevice } from "./devices_state.js";
import { makeNode } from "./triage_panels.js";

/** @typedef {import('./devices_state.js').DeviceRow} DeviceRow */
/**
 * @typedef {object} RowActions
 * @property {() => void} pull
 * @property {(device: DeviceRow, name: string) => Promise<boolean>} rename whether it was saved
 * @property {(device: DeviceRow, called: string) => void} flip `called` tells it from its twins
 * @property {(device: DeviceRow, called: string) => void} remove
 */

const MAX_NAME = 40;
/** What becomes of the reports already copied from a removed device. */
export const KEEP_NOTE = "Reports already copied are kept.";

/**
 * Run `act` on a click, unless the control is marked as waiting. The click's own effect is
 * always stopped, so a switch moves only when devicepull says so.
 * @param {HTMLElement} node
 * @param {"pull" | "change"} call pull controls also wait while a pull is going
 * @param {() => void} act
 */
export function onPress(node, call, act) {
  node.dataset.call = call;
  node.addEventListener("click", (event) => {
    event.preventDefault();
    if (node.getAttribute("aria-disabled") !== "true") {
      act();
    }
  });
}

/**
 * @param {string} text
 * @param {string} [kind]
 */
export function makeButton(text, kind = "btn-secondary") {
  const btn = /** @type {HTMLButtonElement} */ (
    makeNode("button", `btn ${kind} btn-small`, text)
  );
  btn.type = "button";
  return btn;
}

/** @param {string} type */
function makeInput(type) {
  const input = /** @type {HTMLInputElement} */ (makeNode("input", "", ""));
  input.type = type;
  return input;
}

/**
 * @param {HTMLElement} node
 * @param {() => void} close
 */
function closeOnEscape(node, close) {
  node.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      close();
    }
  });
}

/**
 * The row's name form.
 * @param {(name: string) => void} save
 * @param {() => void} cancel
 */
function makeRenameForm(save, cancel) {
  const node = makeNode("form", "device-actions", "");
  const field = makeInput("text");
  field.maxLength = MAX_NAME;
  field.autocomplete = "off";
  const label = makeNode("label", "device-name-field", "Name");
  label.append(field);
  const saveBtn = makeButton("Save", "btn-primary");
  saveBtn.type = "submit";
  // Only shown as waiting here: Enter submits too, so it is the save that refuses.
  saveBtn.dataset.call = "change";
  const cancelBtn = makeButton("Cancel");
  cancelBtn.addEventListener("click", cancel);
  const hint = "Leave it empty to use the device's own name.";
  node.append(label, saveBtn, cancelBtn, makeNode("span", "meta-text", hint));
  node.addEventListener("submit", (event) => {
    event.preventDefault();
    save(field.value.trim());
  });
  closeOnEscape(node, cancel);
  return { node, field };
}

/**
 * The row's question before removing.
 * @param {() => void} remove
 * @param {() => void} keep
 */
function makeRemoveQuestion(remove, keep) {
  const question = `Remove this device? ${KEEP_NOTE}`;
  const node = makeNode("div", "device-actions", "");
  node.setAttribute("role", "group");
  node.setAttribute("aria-label", question);
  const removeBtn = makeButton("Remove", "btn-primary");
  onPress(removeBtn, "change", remove);
  const keepBtn = makeButton("Keep");
  keepBtn.addEventListener("click", keep);
  node.append(makeNode("span", "", question), removeBtn, keepBtn);
  closeOnEscape(node, keep);
  return { node, keepBtn };
}

/**
 * One device's row, which `update` changes in place.
 * @param {DeviceRow} first
 * @param {RowActions} actions
 */
export function makeDeviceRow(first, actions) {
  let device = first;
  let called = first.label;
  const node = makeNode("li", "device-row", "");
  const name = makeNode("strong", "device-name", "");
  const line = makeNode("span", "check-detail", "");
  const info = makeNode("div", "device-info", "");
  info.append(name, line);

  const retryBtn = makeButton("Try again");
  onPress(retryBtn, "pull", actions.pull);
  const toggle = makeInput("checkbox");
  toggle.setAttribute("role", "switch");
  onPress(toggle, "change", () => actions.flip(device, called));
  const toggleLabel = makeNode("label", "check-inline", "");
  toggleLabel.append(toggle, makeNode("span", "", "Copy reports"));
  const renameBtn = makeButton("Rename");
  const removeBtn = makeButton("Remove");
  const main = makeNode("div", "device-actions", "");
  main.append(retryBtn, toggleLabel, renameBtn, removeBtn);

  const rename = makeRenameForm(
    async (typed) => {
      if (await actions.rename(device, typed)) {
        // The reader may have moved on while it was saved.
        const stillHere = node.contains(document.activeElement);
        show(main, stillHere ? renameBtn : null);
      }
    },
    () => show(main, renameBtn),
  );
  const question = makeRemoveQuestion(
    () => actions.remove(device, called),
    () => show(main, removeBtn),
  );
  const parts = [main, rename.node, question.node];

  /**
   * Show one of the row's parts, and put the keyboard on `target` in it.
   * @param {HTMLElement} part
   * @param {HTMLElement | null} target
   */
  function show(part, target) {
    for (const each of parts) {
      each.hidden = each !== part;
    }
    target?.focus();
  }

  renameBtn.addEventListener("click", () => {
    rename.field.value = device.label;
    show(rename.node, rename.field);
  });
  removeBtn.addEventListener("click", () =>
    show(question.node, question.keepBtn),
  );
  show(main, null);
  node.append(info, ...parts);

  /**
   * @param {DeviceRow} next
   * @param {boolean} running
   * @param {string} title the device's name, told apart from any other of the same name
   */
  function update(next, running, title) {
    device = next;
    called = title;
    const said = describeDevice(device, running);
    name.textContent = called;
    line.textContent = said.text;
    retryBtn.hidden = !said.retry;
    toggle.checked = device.enabled;
    retryBtn.setAttribute("aria-label", `Try again for ${called}`);
    toggle.setAttribute("aria-label", `Copy reports from ${called}`);
    renameBtn.setAttribute("aria-label", `Rename ${called}`);
    removeBtn.setAttribute("aria-label", `Remove ${called}`);
    rename.field.setAttribute("aria-label", `Name for ${called}`);
  }
  return { node, update };
}
