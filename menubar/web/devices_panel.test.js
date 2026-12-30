/**
 * The Devices panel driven through a small stand-in for the DOM and the bridge: what each
 * answer shows, what each press asks for, and where the keyboard is left.
 */
import assert from "node:assert/strict";
import test from "node:test";
import {
  LATER,
  SINCE,
  added,
  makePanel,
  page,
  phone,
  pulled,
  saveName,
  settle,
  tablet,
} from "./devices_fakes.js";

test("with no devices the panel says how to add one", async () => {
  const kit = makePanel({ devices: { archiving: false } });
  await kit.press(kit.el("devices-toggle-btn"));
  assert.equal(kit.panel.hidden, false);
  assert.equal(kit.el("devices-summary").textContent, "No devices");
  assert.match(kit.el("device-list").textContent, /choose Add device/);
  assert.equal(kit.el("devices-archiving").hidden, false);
  await kit.press(kit.el("devices-toggle-btn"));
  assert.equal(kit.panel.hidden, true);
  assert.deepEqual(kit.waits, []);
});

test("every device gets a row, its label shown as plain text", async () => {
  const kit = makePanel({ devices: { devices: [phone, tablet] } });
  await kit.open();
  const list = kit.el("device-list");
  assert.equal(list.children.length, 2);
  assert.match(list.children[1].textContent, /<b>Tablet<\/b>/);
  assert.equal(kit.el("devices-archiving").hidden, true);
  assert.ok(kit.named("Rename Phone"));
});

test("a switched-off device offers no Try again after a failed copy", async () => {
  const failed = { ...phone, problem: "Unlock it.", last_attempt: SINCE };
  const kit = makePanel({ devices: { devices: [failed] } });
  await kit.open();
  assert.ok(kit.named("Try again for Phone"));
  const off = { ...failed, enabled: false };
  const other = makePanel({ devices: { devices: [off] } });
  await other.open();
  assert.equal(other.named("Try again for Phone"), undefined);
  assert.match(other.el("device-list").textContent, /Switched off/);
});

test("the menu opens the panel, adds, and follows the first copy", async () => {
  let row = phone;
  let running = true;
  const kit = makePanel({
    "device-add": added("started"),
    devices: () => ({ running, devices: [row] }),
  });
  await kit.open(true);
  // The search is asked for first: on a busy Mac each call before it is a wait.
  assert.deepEqual(kit.calls[0], { action: "device-add" });
  assert.equal(page.focused, kit.el("device-add-btn"));
  assert.equal(kit.message(), "Phone was added.");
  assert.equal(kit.off(kit.el("device-pull-btn")), true);
  await kit.press(kit.el("device-pull-btn"));
  assert.equal(kit.count("device-pull"), 0);
  while (kit.waits.length > 1) await kit.tick();
  row = { ...phone, last_attempt: LATER, problem: "Unlock it." };
  running = false;
  await kit.tick();
  assert.equal(kit.message(), "Phone: Unlock it.");
  assert.equal(kit.off(kit.el("device-pull-btn")), false);
  assert.deepEqual(kit.waits, []);
});

test("several found devices become a list to pick from", async () => {
  const kit = makePanel({
    devices: { devices: [phone] },
    "device-add": (request) =>
      request.id
        ? added("off")
        : {
            ok: false,
            outcome: "choose",
            message: "Choose one.",
            choices: [
              { id: "fake-0001", model: "Phone" },
              { id: "fake-0002", model: "Tablet" },
              { id: "fake-0003", model: null },
            ],
          },
  });
  await kit.open();
  await kit.press(kit.el("device-add-btn"));
  const choices = kit.el("device-choices");
  assert.equal(choices.hidden, false);
  assert.equal(choices.children.length, 3);
  assert.ok(kit.named("Add Unknown model"));
  assert.equal(page.focused, kit.named("Add Phone"));
  await kit.press(kit.named("Add Tablet"));
  assert.deepEqual(kit.calls.at(-2), { action: "device-add", id: "fake-0002" });
  assert.equal(choices.hidden, true);
  assert.equal(page.focused, kit.el("devices-heading"));
  assert.deepEqual(kit.waits, []);
});

test("nothing found shows the steps and offers to look again", async () => {
  const kit = makePanel({
    "device-add": { ok: false, outcome: "none", message: "Connect it." },
  });
  await kit.open();
  const addBtn = kit.el("device-add-btn");
  await kit.press(addBtn);
  assert.equal(kit.message(), "Connect it.");
  assert.equal(addBtn.textContent, "Look again");
  assert.doesNotMatch(kit.el("devices-message").className, /error/);
  kit.answers["device-add"] = { ok: false, outcome: "refused", message: "No." };
  await kit.press(addBtn);
  assert.equal(kit.message(), "No.");
  assert.match(kit.el("devices-message").className, /error/);
  kit.answers["device-add"] = { ok: false, error: "Broken." };
  await kit.press(addBtn);
  assert.equal(kit.message(), "Broken.");
  kit.answers["device-add"] = { ok: false };
  await kit.press(addBtn);
  assert.equal(kit.message(), "The request failed.");
});

test("a device added by a call that then failed shows at once", async () => {
  const failures = [
    { ok: false, error: "devicepull add-device timed out after 220s" },
    { ok: false, outcome: "refused", message: "Not this one." },
    { ok: false, outcome: "none", message: "Connect it." },
    () => Promise.reject(new Error("Gone.")),
  ];
  const words = [/timed out/, /^Not this/, /^Connect/, /^Gone/];
  for (const [i, failure] of failures.entries()) {
    let rows = [];
    const kit = makePanel({
      devices: () => ({ devices: rows }),
      "device-add": (request) => {
        rows = [phone];
        return typeof failure === "function" ? failure(request) : failure;
      },
    });
    await kit.open();
    await kit.press(kit.el("device-add-btn"));
    assert.ok(kit.named("Rename Phone"));
    assert.match(kit.message(), words[i]);
    assert.equal(kit.count("devices"), 2);
  }
});

test("choosing between found devices reads nothing again", async () => {
  const kit = makePanel({
    "device-add": {
      ok: false,
      outcome: "choose",
      message: "Choose one.",
      choices: [{ id: "fake-0001", model: "Phone" }],
    },
  });
  await kit.open();
  await kit.press(kit.el("device-add-btn"));
  assert.equal(kit.count("devices"), 1);
  assert.equal(kit.message(), "Choose one.");
});

test("a menu press during another call adds once that call ends", async () => {
  let finish;
  const kit = makePanel({
    "device-pull": new Promise((done) => (finish = done)),
    "device-add": added("off"),
    devices: { devices: [phone] },
  });
  await kit.open();
  await kit.press(kit.el("device-pull-btn"));
  assert.equal(kit.off(kit.el("device-add-btn")), true);
  await kit.open(true);
  assert.equal(kit.count("device-add"), 0);
  finish(pulled("off"));
  await settle();
  assert.equal(kit.count("device-add"), 1);
});

const choose = {
  ok: false,
  outcome: "choose",
  message: "Choose one.",
  choices: [{ id: "fake-0002", model: "Tablet" }],
};

test("a search from the menu goes first, then the devices are read once", async () => {
  let finish;
  const kit = makePanel({
    "device-add": new Promise((done) => (finish = done)),
    devices: { devices: [phone] },
  });
  await kit.open(true);
  assert.equal(kit.message(), "");
  assert.equal(kit.count("devices"), 0);
  finish(choose);
  await settle();
  assert.equal(kit.count("devices"), 1);
  assert.ok(kit.named("Rename Phone"));
  assert.ok(kit.named("Add Tablet"));
  assert.equal(kit.message(), "Choose one.");
});

test("found devices stay offered when the ones set up cannot be read", async () => {
  const kit = makePanel({
    "device-add": choose,
    devices: () => Promise.reject(new Error("Timed out.")),
  });
  await kit.open(true);
  assert.match(kit.message(), /^Choose one\. .*Timed out\.$/);
  assert.ok(kit.named("Add Tablet"));
});

test("a failed read says nothing over the add begun meanwhile", async () => {
  let fail;
  const kit = makePanel({
    "device-add": (request) => (request.id ? added("off") : choose),
    devices: () => new Promise((_, reject) => (fail = reject)),
  });
  await kit.open(true);
  await kit.press(kit.named("Add Tablet"));
  assert.equal(kit.message(), "");
  kit.answers.devices = { devices: [phone] };
  kit.answers["device-add"] = new Promise(() => {});
  fail(new Error("Timed out."));
  await settle();
  assert.equal(kit.message(), "");
});

test("a second press while adding asks for nothing more", async () => {
  let finish;
  const kit = makePanel({
    "device-add": new Promise((done) => (finish = done)),
  });
  await kit.open(true);
  await kit.open(true);
  await kit.press(kit.el("device-add-btn"));
  finish({ ok: false, outcome: "none", message: "Connect it." });
  await settle();
  assert.equal(kit.count("device-add"), 1);
});

test("Pull now pulls once more for a missed device, then says so", async () => {
  const kit = makePanel({
    "device-pull": pulled("running"),
    devices: { devices: [phone] },
  });
  await kit.open();
  await kit.press(kit.el("device-pull-btn"));
  assert.equal(kit.message(), "Copying.");
  while (kit.count("device-pull") === 1) await kit.tick();
  assert.ok(kit.clock >= 15_000);
  assert.equal(kit.message(), "Copying.");
  while (kit.waits.length > 0) await kit.tick();
  assert.equal(kit.count("device-pull"), 2);
  assert.match(kit.message(), /ended before every device was tried/);
  assert.deepEqual(kit.waits, []);
});

test("a second pull that does not start says why and stops", async () => {
  const refusals = [
    [{ ok: false, pull: "failed", error: "No agent." }, "No agent."],
    [{ ok: true, pull: "off", message: "Pulls are off." }, "Pulls are off."],
  ];
  for (const [refusal, words] of refusals) {
    const kit = makePanel({
      "device-pull": () =>
        kit.count("device-pull") === 1 ? pulled("started") : refusal,
      devices: { devices: [phone] },
    });
    await kit.open();
    await kit.press(kit.named("Try again for Phone"));
    while (kit.waits.length > 0) await kit.tick();
    assert.equal(kit.message(), words);
    assert.deepEqual(kit.waits, []);
    assert.equal(kit.off(kit.el("device-pull-btn")), false);
  }
});

test("a run going at opening is watched for at most 5 minutes", async () => {
  const kit = makePanel({ devices: { running: true, devices: [phone] } });
  await kit.open();
  assert.equal(kit.off(kit.el("device-pull-btn")), true);
  assert.equal(kit.off(kit.el("device-add-btn")), false);
  while (kit.waits.length > 0) await kit.tick();
  assert.equal(kit.clock, 300_000);
  assert.equal(
    kit.message(),
    "The pull is still running. Open this panel again later to see its result.",
  );
});

test("closing the panel stops the asking; reopening starts afresh", async () => {
  const kit = makePanel({ devices: { running: true, devices: [phone] } });
  await kit.open();
  const [old] = kit.waits.splice(0);
  await kit.press(kit.el("devices-toggle-btn"));
  const asked = kit.calls.length;
  await kit.open();
  assert.equal(kit.calls.length, asked + 1);
  old.done();
  await settle();
  assert.equal(kit.calls.length, asked + 1);
  assert.equal(kit.waits.length, 1);
  kit.panel.hidden = true;
  await kit.tick();
  assert.equal(kit.calls.length, asked + 1);
  assert.deepEqual(kit.waits, []);
});

test("an add that ends after the panel closed is not followed", async () => {
  let finish;
  const kit = makePanel({
    "device-add": new Promise((done) => (finish = done)),
  });
  await kit.open(true);
  await kit.press(kit.el("devices-toggle-btn"));
  finish(added("started"));
  await settle();
  assert.deepEqual(kit.waits, []);
});

test("an answer that fails is shown, and a follow asks again", async () => {
  let answer = () => ({ running: true, devices: [phone] });
  const kit = makePanel({ devices: () => answer() });
  await kit.open();
  answer = () => Promise.reject(new Error("Timed out."));
  await kit.tick();
  assert.equal(kit.message(), "Timed out.");
  answer = () => Promise.reject("odd");
  await kit.tick();
  assert.equal(kit.message(), "The request failed.");
  assert.equal(kit.waits.length, 1);
  const broken = makePanel({ devices: { ok: false, error: "Bad config." } });
  await broken.open();
  assert.equal(broken.message(), "Bad config.");
  const mute = makePanel({ devices: { ok: false } });
  await mute.open();
  assert.equal(mute.message(), "The request failed.");
  assert.deepEqual(broken.waits, []);
});

test("Rename saves the typed name and keeps the keyboard's place", async () => {
  let row = phone;
  const kit = makePanel({
    devices: () => ({ devices: [row] }),
    "device-rename": (request) => {
      row = { ...row, label: request.name || "iPhone" };
      return { ok: true };
    },
  });
  await kit.open();
  await kit.press(kit.named("Rename Phone"));
  const field = kit.named("Name for Phone");
  assert.equal(page.focused, field);
  assert.equal(field.value, "Phone");
  assert.equal(field.maxLength, 40);
  await saveName(kit, "Phone", " Desk phone ");
  assert.deepEqual(kit.calls.at(-2), {
    action: "device-rename",
    id: "fake-0001",
    name: "Desk phone",
  });
  assert.equal(page.focused, kit.named("Rename Desk phone"));
  await kit.press(kit.named("Rename Desk phone"));
  const elsewhere = kit.el("devices-toggle-btn");
  elsewhere.focus();
  await saveName(kit, "Desk phone", "");
  assert.equal(kit.calls.at(-2).name, "");
  assert.ok(kit.named("Rename iPhone"));
  assert.equal(page.focused, elsewhere);
});

test("a rename that fails keeps what was typed", async () => {
  const kit = makePanel({
    devices: { devices: [phone] },
    "device-rename": { ok: false, error: "Too long." },
  });
  await kit.open();
  await kit.press(kit.named("Rename Phone"));
  const field = kit.named("Name for Phone");
  await saveName(kit, "Phone", "Mine");
  assert.equal(kit.message(), "Too long.");
  assert.equal(kit.named("Name for Phone").value, "Mine");
  field.parent.parent.fire("keydown", { key: "a" });
  assert.ok(kit.named("Name for Phone"));
  field.parent.parent.fire("keydown", { key: "Escape" });
  assert.equal(page.focused, kit.named("Rename Phone"));
  await kit.press(kit.named("Rename Phone"));
  assert.equal(field.value, "Phone");
  await kit.press(kit.named("Cancel"));
  assert.equal(page.focused, kit.named("Rename Phone"));
});

test("a name saved during another call waits, still typed", async () => {
  const kit = makePanel({
    devices: { devices: [phone] },
    "device-pull": new Promise(() => {}),
  });
  await kit.open();
  await kit.press(kit.named("Rename Phone"));
  await kit.press(kit.el("device-pull-btn"));
  await saveName(kit, "Phone", "Mine");
  assert.equal(kit.count("device-rename"), 0);
  assert.equal(kit.named("Name for Phone").value, "Mine");
});

test("an open rename is not disturbed by a pull's answers", async () => {
  const kit = makePanel({ devices: { running: true, devices: [phone] } });
  await kit.open();
  await kit.press(kit.named("Rename Phone"));
  const field = kit.named("Name for Phone");
  field.value = "Half ty";
  await kit.tick();
  assert.equal(kit.named("Name for Phone"), field);
  assert.equal(field.value, "Half ty");
  assert.equal(page.focused, field);
});

test("the switch shows what devicepull says, never the click", async () => {
  let row = phone;
  const kit = makePanel({
    devices: () => ({ devices: [row] }),
    "device-switch": (request) => {
      row = { ...row, enabled: request.enabled };
      return { ok: true };
    },
  });
  await kit.open();
  const toggle = kit.named("Copy reports from Phone");
  assert.equal(toggle.checked, true);
  assert.equal(toggle.fire("click").prevented, true);
  assert.equal(toggle.checked, true);
  await settle();
  assert.equal(toggle.checked, false);
  assert.equal(kit.calls.at(-2).enabled, false);
  assert.equal(kit.message(), "Phone is switched off.");
  await kit.press(toggle);
  assert.equal(kit.message(), "Phone is switched on.");
  kit.answers["device-switch"] = { ok: false, error: "Locked." };
  await kit.press(toggle);
  assert.equal(toggle.checked, true);
  assert.equal(kit.message(), "Locked.");
});

test("Remove asks first, and Keep or Escape changes nothing", async () => {
  let rows = [phone, tablet];
  const kit = makePanel({
    devices: () => ({ devices: rows }),
    "device-remove": () => {
      rows = [tablet];
      return { ok: true };
    },
  });
  await kit.open();
  await kit.press(kit.named("Remove Phone"));
  assert.match(
    kit.el("device-list").children[0].textContent,
    /Remove this device\? Reports already copied are kept\./,
  );
  assert.equal(page.focused, kit.named("Keep"));
  await kit.press(kit.named("Keep"));
  assert.equal(page.focused, kit.named("Remove Phone"));
  await kit.press(kit.named("Remove Phone"));
  kit.named("Keep").parent.fire("keydown", { key: "Escape" });
  assert.equal(page.focused, kit.named("Remove Phone"));
  assert.equal(kit.count("device-remove"), 0);
  await kit.press(kit.named("Remove Phone"));
  await kit.press(kit.named("Remove"));
  assert.deepEqual(kit.calls.at(-2), {
    action: "device-remove",
    id: "fake-0001",
  });
  assert.equal(kit.el("device-list").children.length, 1);
  assert.equal(page.focused, kit.el("devices-heading"));
  assert.match(kit.message(), /^Phone was removed\. .* kept\.$/);
});

test("unsupported platform hides Devices button and disables controls", async () => {
  const kit = makePanel({ devices: { unsupported: true, devices: [] } });
  await kit.open();
  assert.equal(kit.el("devices-toggle-btn").hidden, true);
  assert.match(kit.message(), /only available on macOS/);
  assert.equal(kit.off(kit.el("device-add-btn")), true);
  kit.setUnsupported(true);
  assert.equal(kit.panel.hidden, true);
  kit.setUnsupported(false);
  assert.equal(kit.el("devices-toggle-btn").hidden, false);
});
