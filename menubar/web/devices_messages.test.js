/**
 * What the Devices panel goes on saying when an answer is late, missing or shared by two
 * devices, driven through the stand-ins in `devices_fakes.js`.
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

const none = { ok: false, outcome: "none", message: "Connect it." };
const twins = [phone, { ...phone, id: "fake-0002" }];
const failRead = () => Promise.reject(new Error("Timed out."));

/** Whether the line for an empty list is on the page. */
const showsEmptyLine = (kit) => {
  const [line] = kit.el("device-list").children;
  return /choose Add device/.test(line.textContent) && !line.hidden;
};

test("a pull still going at 5 minutes keeps Pull now waiting", async () => {
  let running = true;
  const kit = makePanel({
    devices: () => ({ running, devices: [phone] }),
    "device-switch": { ok: true },
  });
  await kit.open();
  const summary = kit.el("devices-summary");
  assert.equal(summary.textContent, "1 device, pull in progress");
  while (kit.waits.length > 0) await kit.tick();
  assert.equal(
    summary.textContent,
    "1 device, a pull was running when last checked",
  );
  assert.equal(kit.off(kit.el("device-pull-btn")), true);
  await kit.press(kit.el("device-pull-btn"));
  assert.equal(kit.count("device-pull"), 0);
  running = false;
  await kit.press(kit.named("Copy reports from Phone"));
  assert.equal(summary.textContent, "1 device");
  assert.equal(kit.off(kit.el("device-pull-btn")), false);
});

test("reopening keeps Pull now waiting until an answer says otherwise", async () => {
  let answer = () => ({ running: true, devices: [phone] });
  const kit = makePanel({ devices: () => answer() });
  await kit.open();
  await kit.press(kit.el("devices-toggle-btn"));
  answer = failRead;
  await kit.open();
  assert.equal(kit.message(), "Timed out.");
  assert.equal(kit.off(kit.el("device-pull-btn")), true);
  assert.match(kit.el("devices-summary").textContent, /when last checked$/);
});

test("a result that landed while the panel was closed is not announced", async () => {
  let row = phone;
  const kit = makePanel({ devices: () => ({ devices: [row] }) });
  await kit.open();
  await kit.press(kit.el("devices-toggle-btn"));
  row = { ...phone, last_attempt: LATER, problem: "Unlock it." };
  await kit.open();
  assert.equal(kit.message(), "");
});

test("a run first seen after a change is followed, with no pull of its own", async () => {
  let running = false;
  const kit = makePanel({
    devices: () => ({ running, devices: [phone] }),
    "device-switch": { ok: true },
  });
  await kit.open();
  assert.deepEqual(kit.waits, []);
  running = true;
  await kit.press(kit.named("Copy reports from Phone"));
  assert.equal(kit.waits.length, 1);
  assert.equal(kit.off(kit.el("device-pull-btn")), true);
  running = false;
  await kit.tick();
  assert.equal(kit.off(kit.el("device-pull-btn")), false);
  assert.deepEqual(kit.waits, []);
  assert.equal(kit.count("device-pull"), 0);
});

test("a run not known to be going is not followed", async () => {
  const kit = makePanel({ devices: { running: null, devices: [phone] } });
  await kit.open();
  assert.deepEqual(kit.waits, []);
  assert.equal(kit.off(kit.el("device-pull-btn")), false);
});

test("an added device is announced and followed though its list was not read", async () => {
  let answer = () => ({});
  const kit = makePanel({
    "device-add": added("started"),
    devices: () => answer(),
  });
  await kit.open();
  answer = failRead;
  await kit.press(kit.el("device-add-btn"));
  assert.match(kit.message(), /^Phone was added\. .*Timed out\.$/);
  assert.equal(kit.waits.length, 1);
  await kit.tick();
  assert.match(kit.message(), /^Phone was added\. .*Timed out\.$/);
  answer = () => ({ running: true, devices: [phone] });
  await kit.tick();
  assert.equal(kit.message(), "Phone was added.");
  assert.doesNotMatch(kit.el("devices-message").className, /error/);
  assert.ok(kit.named("Rename Phone"));
});

test("an added device whose list was not read is not told to connect", async () => {
  let answer = () => ({});
  const kit = makePanel({
    "device-add": added("started"),
    devices: () => answer(),
  });
  await kit.open();
  answer = failRead;
  await kit.press(kit.el("device-add-btn"));
  assert.match(kit.message(), /^Phone was added\. .*Timed out\.$/);
  assert.equal(showsEmptyLine(kit), false);
  await kit.tick();
  assert.equal(showsEmptyLine(kit), false);
});

test("a switch or remove that worked is said though the list was not read", async () => {
  const presses = [
    [["Copy reports from Phone"], "Phone is switched off."],
    [
      ["Remove Phone", "Remove"],
      "Phone was removed. Reports already copied are kept.",
    ],
  ];
  for (const [names, words] of presses) {
    let answer = () => ({ devices: [phone, tablet] });
    const kit = makePanel({
      "device-switch": { ok: true },
      "device-remove": { ok: true },
      devices: () => answer(),
    });
    await kit.open();
    answer = failRead;
    for (const name of names) await kit.press(kit.named(name));
    assert.equal(
      kit.message(),
      `${words} The devices could not be read again: Timed out.`,
    );
    assert.deepEqual(kit.waits, []);
  }
});

test("an accepted Pull now is said and followed though the list was not read", async () => {
  let answer = () => ({ devices: [phone] });
  const kit = makePanel({
    "device-pull": pulled("running"),
    devices: () => answer(),
  });
  await kit.open();
  answer = failRead;
  await kit.press(kit.el("device-pull-btn"));
  assert.equal(
    kit.message(),
    "Copying. The devices could not be read again: Timed out.",
  );
  assert.equal(kit.waits.length, 1);
  answer = () => ({ devices: [phone] });
  await kit.tick();
  assert.equal(kit.message(), "Copying.");
  assert.doesNotMatch(kit.el("devices-message").className, /error/);
  // The devices known before are still awaited, so the one the run missed is pulled for.
  while (kit.count("device-pull") === 1) await kit.tick();
  assert.equal(kit.count("device-pull"), 2);
});

test("a Pull now before any list was read is still followed", async () => {
  const kit = makePanel({
    "device-pull": pulled("started"),
    devices: failRead,
  });
  await kit.open();
  await kit.press(kit.el("device-pull-btn"));
  assert.match(kit.message(), /^Copying\. .*Timed out\.$/);
  assert.equal(kit.waits.length, 1);
});

test("a result already in Pull now's own answer stays said", async () => {
  let row = phone;
  const kit = makePanel({
    "device-pull": () => {
      row = { ...phone, last_attempt: LATER, problem: "Unlock it." };
      return pulled("started");
    },
    devices: () => ({ devices: [row] }),
  });
  await kit.open();
  await kit.press(kit.el("device-pull-btn"));
  assert.equal(kit.message(), "Phone: Unlock it.");
});

test("5 minutes without knowing whether a pull runs says just that", async () => {
  const kit = makePanel({
    "device-pull": pulled("started"),
    devices: { running: null, devices: [phone] },
  });
  await kit.open();
  await kit.press(kit.el("device-pull-btn"));
  while (kit.waits.length > 0) await kit.tick();
  assert.equal(kit.clock, 300_000);
  assert.equal(
    kit.message(),
    "The pull's result is not known yet. Open this panel again later to see it.",
  );
  assert.equal(kit.count("device-pull"), 1);
});

test("a saved name closes the form though the list was not read", async () => {
  let answer = () => ({ devices: [phone] });
  const kit = makePanel({
    "device-rename": { ok: true },
    devices: () => answer(),
  });
  await kit.open();
  await kit.press(kit.named("Rename Phone"));
  answer = failRead;
  await saveName(kit, "Phone", "Mine");
  assert.match(kit.message(), /^Name saved\. .*Timed out\.$/);
  assert.equal(kit.named("Name for Phone"), undefined);
  assert.equal(page.focused, kit.named("Rename Phone"));
});

test("an answer clears the error an earlier one left, and no other", async () => {
  let answer = () => ({ running: true, devices: [phone] });
  const kit = makePanel({
    devices: () => answer(),
    "device-switch": { ok: false, error: "Locked." },
  });
  await kit.open();
  const good = answer;
  answer = failRead;
  await kit.tick();
  assert.equal(kit.message(), "Timed out.");
  answer = good;
  await kit.tick();
  assert.equal(kit.message(), "");
  assert.doesNotMatch(kit.el("devices-message").className, /error/);
  await kit.press(kit.named("Copy reports from Phone"));
  await kit.tick();
  assert.equal(kit.message(), "Locked.");
});

test("reopening during an add gives no advice to connect a device", async () => {
  let finish;
  const kit = makePanel({
    "device-add": () => new Promise((done) => (finish = done)),
  });
  await kit.open();
  assert.equal(showsEmptyLine(kit), true);
  await kit.press(kit.el("device-add-btn"));
  await kit.press(kit.el("devices-toggle-btn"));
  await kit.open();
  // The page's own line says what is going on (`slow_calls.test.js`).
  assert.equal(kit.message(), "");
  assert.equal(showsEmptyLine(kit), false);
  finish(none);
  await settle();
  assert.equal(kit.message(), "Connect it.");
  await kit.press(kit.el("devices-toggle-btn"));
  await kit.open();
  assert.equal(kit.message(), "");
});

test("Save waits while a call runs, like the other controls", async () => {
  let finish;
  const kit = makePanel({
    devices: { devices: [phone] },
    "device-pull": new Promise((done) => (finish = done)),
  });
  await kit.open();
  await kit.press(kit.named("Rename Phone"));
  assert.equal(kit.off(kit.named("Save")), false);
  await kit.press(kit.el("device-pull-btn"));
  assert.equal(kit.off(kit.named("Save")), true);
  finish(pulled("off"));
  await settle();
  assert.equal(kit.off(kit.named("Save")), false);
});

test("a search's own message replaces the line for an empty list", async () => {
  const kit = makePanel({ "device-add": none });
  await kit.open();
  assert.equal(showsEmptyLine(kit), true);
  await kit.press(kit.el("device-add-btn"));
  assert.equal(kit.el("device-add-btn").textContent, "Look again");
  assert.equal(showsEmptyLine(kit), false);
  kit.answers["device-add"] = failRead;
  await kit.press(kit.el("device-add-btn"));
  assert.equal(kit.message(), "Timed out.");
  assert.equal(showsEmptyLine(kit), false);
  await kit.press(kit.el("devices-toggle-btn"));
  await kit.open();
  assert.equal(showsEmptyLine(kit), true);
});

test("two devices of one name are told apart wherever they are named", async () => {
  let rows = twins;
  const kit = makePanel({
    devices: () => ({ devices: rows }),
    "device-switch": { ok: true },
    "device-remove": () => {
      rows = [phone];
      return { ok: true };
    },
  });
  await kit.open();
  const [first, second] = kit.el("device-list").children;
  assert.match(first.textContent, /^Phone \(id ending 0001\)/);
  assert.match(second.textContent, /^Phone \(id ending 0002\)/);
  for (const control of ["Try again for", "Rename", "Remove"]) {
    assert.ok(kit.named(`${control} Phone (id ending 0001)`), control);
  }
  await kit.press(kit.named("Copy reports from Phone (id ending 0002)"));
  assert.match(kit.message(), /^Phone \(id ending 0002\) is switched off/);
  await kit.press(kit.named("Rename Phone (id ending 0002)"));
  const field = kit.named("Name for Phone (id ending 0002)");
  assert.equal(field.value, "Phone");
  field.parent.parent.fire("keydown", { key: "Escape" });
  await kit.press(kit.named("Remove Phone (id ending 0002)"));
  await kit.press(kit.named("Remove"));
  assert.match(kit.message(), /^Phone \(id ending 0002\) was removed\./);
  assert.ok(kit.named("Rename Phone"));
  rows = [{ ...phone, last_attempt: SINCE, problem: "Unlock it." }];
  await kit.press(kit.named("Copy reports from Phone"));
  assert.match(kit.message(), /^Phone is switched off/);
});

test("hiding the panel clears a queued addNext and skips adding after busy ends", async () => {
  let finishPull;
  const kit = makePanel({
    devices: { devices: [phone] },
    "device-pull": () =>
      new Promise((resolve) => {
        finishPull = () => resolve(pulled("off"));
      }),
    "device-add": { ok: false, outcome: "none", message: "Connect it." },
  });
  await kit.open();
  void kit.press(kit.el("device-pull-btn"));
  await settle();
  // Queue addNext while pull is busy, then hide the panel externally before pull resolves.
  await kit.open(true);
  kit.panel.hidden = true;
  finishPull();
  await settle();
  assert.equal(kit.count("device-add"), 0);
  // Also cover onHide clearing a queued addNext even if reopened before busy ends.
  void kit.press(kit.el("device-pull-btn"));
  await settle();
  await kit.open(true);
  kit.onHide();
  finishPull();
  await settle();
  assert.equal(kit.count("device-add"), 0);
});
