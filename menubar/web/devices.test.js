import assert from "node:assert/strict";
import test from "node:test";
import {
  FOLLOW_EVERY_MS,
  FOLLOW_FOR_MS,
  SETTLE_MS,
  describeDevice,
  distinctNames,
  followPull,
  needsAnotherPull,
  newResults,
  serialQueue,
  settled,
  summarizeDevices,
} from "./devices_state.js";

const phone = {
  id: "a",
  label: "Phone",
  enabled: true,
  last_attempt: null,
  last_success: null,
  files_added: 0,
  problem: null,
};
const SINCE = "2021-03-04T05:06:07+00:00";
const EARLIER = "2021-03-04T05:06:06+00:00";

test("describeDevice says the one thing that matters", () => {
  assert.deepEqual(describeDevice(phone, true), {
    text: "Waiting for its first copy…",
    retry: false,
  });
  assert.deepEqual(describeDevice(phone, false), {
    text: "Not copied yet",
    retry: true,
  });
  assert.deepEqual(describeDevice({ ...phone, enabled: false }, false), {
    text: "Switched off",
    retry: false,
  });
  assert.deepEqual(
    describeDevice({ ...phone, problem: "Unlock the device." }, false),
    { text: "Unlock the device.", retry: true },
  );
  const copied = describeDevice({ ...phone, last_success: SINCE }, false);
  assert.match(copied.text, /^Last copied /);
  assert.equal(copied.retry, false);
});

test("a problem or the switch never hides the last copy", () => {
  const when = `Last copied ${new Date(SINCE).toLocaleString()}`;
  const copied = { ...phone, last_success: SINCE };
  const failing = { ...copied, problem: "Unlock the device." };
  assert.deepEqual(describeDevice(failing, false), {
    text: `Unlock the device. ${when}`,
    retry: true,
  });
  for (const row of [copied, failing]) {
    assert.deepEqual(describeDevice({ ...row, enabled: false }, false), {
      text: `Switched off. ${when}`,
      retry: false,
    });
  }
});

test("a problem that is not a whole sentence is ended before the last copy", () => {
  const when = `Last copied ${new Date(SINCE).toLocaleString()}`;
  const lines = [
    ["error 0xe8000003", "error 0xe8000003."],
    ["tool: no answer\n", "tool: no answer."],
    ["Unlock it.", "Unlock it."],
    ["Locked!", "Locked!"],
    ["Is it on?", "Is it on?"],
  ];
  for (const [problem, ended] of lines) {
    const row = { ...phone, problem, last_success: SINCE };
    assert.equal(describeDevice(row, false).text, `${ended} ${when}`);
  }
});

test("a switched-off device offers no retry, whatever its last try said", () => {
  const off = { ...phone, enabled: false, problem: "Unlock the device." };
  assert.equal(describeDevice(off, false).retry, false);
  assert.equal(describeDevice(off, true).retry, false);
});

test("a result counts only when tried since the request", () => {
  const reply = (at) => ({ devices: [{ ...phone, last_attempt: at }] });
  assert.equal(settled(reply(null), "a", SINCE), false);
  assert.equal(settled(reply(EARLIER), "a", SINCE), false);
  assert.equal(settled(reply(SINCE), "a", SINCE), true);
  assert.equal(settled(reply(SINCE), "gone", SINCE), false);
});

test("a pull the device missed is asked for again, once the first ends", () => {
  const reply = { running: false, agent: "on", devices: [phone] };
  assert.equal(needsAnotherPull(reply, "a", SINCE), true);
  assert.equal(
    needsAnotherPull({ ...reply, running: true }, "a", SINCE),
    false,
  );
  assert.equal(
    needsAnotherPull({ ...reply, running: null }, "a", SINCE),
    false,
  );
  assert.equal(needsAnotherPull({ ...reply, agent: "off" }, "a", SINCE), false);
  const done = { ...reply, devices: [{ ...phone, last_attempt: SINCE }] };
  assert.equal(needsAnotherPull(done, "a", SINCE), false);
});

test("serialQueue runs one call at a time and survives a failure", async () => {
  const run = serialQueue();
  const order = [];
  const step = (name, fail) => async () => {
    order.push(`start ${name}`);
    await Promise.resolve();
    order.push(`end ${name}`);
    if (fail) throw new Error(name);
    return name;
  };
  const first = run(step("one", true));
  const second = run(step("two", false));
  await assert.rejects(first, /one/);
  assert.equal(await second, "two");
  assert.deepEqual(order, ["start one", "end one", "start two", "end two"]);
});

test("summarizeDevices counts the devices and says why nothing is copied", () => {
  const reply = { running: false, agent: "on", devices: [] };
  assert.equal(summarizeDevices(reply), "No devices");
  const one = { ...reply, devices: [phone] };
  assert.equal(summarizeDevices(one), "1 device");
  assert.equal(
    summarizeDevices({ ...one, devices: [phone, phone] }),
    "2 devices",
  );
  assert.equal(
    summarizeDevices({ ...one, running: true }),
    "1 device, pull in progress",
  );
  assert.equal(
    summarizeDevices({ ...one, running: true }, false),
    "1 device, a pull was running when last checked",
  );
  assert.equal(
    summarizeDevices({ ...one, agent: "off" }),
    "1 device, daily pulls are switched off",
  );
});

test("newResults names each device whose result just landed", () => {
  const tablet = { ...phone, id: "b", label: "Tablet" };
  const before = { devices: [phone, tablet] };
  const failed = { ...phone, last_attempt: SINCE, problem: "Unlock it." };
  assert.equal(newResults(null, { devices: [failed] }), "");
  assert.equal(newResults(before, before), "");
  assert.equal(
    newResults(before, { devices: [failed, tablet] }),
    "Phone: Unlock it.",
  );
  const copied = { ...tablet, last_attempt: SINCE, last_success: SINCE };
  assert.match(
    newResults(before, { devices: [failed, copied] }),
    /^Phone: Unlock it\.\nTablet: Last copied /,
  );
  assert.equal(
    newResults({ devices: [failed] }, { devices: [failed, tablet] }),
    "",
  );
  const twin = { ...tablet, id: "fake-0002", label: "Phone" };
  assert.equal(
    newResults(before, {
      devices: [{ ...failed, id: "fake-0001" }, twin],
    }),
    "Phone (id ending 0001): Unlock it.",
  );
});

test("distinctNames tells two of the same name apart", () => {
  assert.deepEqual(
    distinctNames([
      { id: "fake-0001", name: "Phone" },
      { id: "fake-0002", name: "Phone" },
      { id: "fake-0003", name: "Tablet" },
    ]),
    ["Phone (id ending 0001)", "Phone (id ending 0002)", "Tablet"],
  );
});

/** Follow `ids` over scripted answers on a clock that moves only when waited on. */
async function followOver(replies, { ids = ["a"], ...changes } = {}) {
  const seen = { asked: 0, again: 0, waits: [] };
  let clock = 0;
  const end = await followPull({
    ids,
    since: SINCE,
    ask: async () => replies[Math.min(seen.asked++, replies.length - 1)],
    pullAgain: async () => {
      seen.again += 1;
      return true;
    },
    wait: async (ms) => {
      seen.waits.push(ms);
      clock += ms;
    },
    now: () => clock,
    active: () => true,
    ...changes,
  });
  return { end, clock, ...seen };
}

const idle = { running: false, agent: "on", devices: [phone] };
const going = { ...idle, running: true };
const tried = { ...idle, devices: [{ ...phone, last_attempt: SINCE }] };
/** Idle answers up to the first one that may count as ended. */
const idleLong = Array(Math.ceil(SETTLE_MS / FOLLOW_EVERY_MS)).fill(idle);

test("followPull asks every 2 seconds until the run ends with a result", async () => {
  const seen = await followOver([
    going,
    null,
    { ...tried, running: true },
    tried,
  ]);
  assert.equal(seen.end, "done");
  assert.deepEqual(seen.waits, Array(4).fill(FOLLOW_EVERY_MS));
  assert.equal(FOLLOW_EVERY_MS, 2000);
  assert.equal(seen.again, 0);
});

test("followPull pulls once more for a missed device, never twice", async () => {
  const caught = await followOver([...idleLong, going, tried]);
  assert.deepEqual([caught.end, caught.again], ["done", 1]);
  const missed = await followOver([idle]);
  assert.deepEqual([missed.end, missed.again], ["missed", 1]);
  const off = await followOver([{ ...idle, agent: "off" }]);
  assert.deepEqual([off.end, off.again], ["missed", 0]);
  const refused = await followOver([idle], { pullAgain: async () => false });
  assert.equal(refused.end, "stopped");
});

test("followPull gives a pull just started 15 seconds to show it is running", async () => {
  assert.equal(SETTLE_MS, 15_000);
  const slow = [...idleLong.slice(1), going, tried];
  const first = await followOver(slow);
  assert.deepEqual([first.end, first.again], ["done", 0]);
  const both = await followOver([...idleLong, ...slow]);
  assert.deepEqual([both.end, both.again], ["done", 1]);
  const never = await followOver([idle]);
  assert.equal(never.clock, 2 * idleLong.length * FOLLOW_EVERY_MS);
  assert.ok(never.clock >= 2 * SETTLE_MS);
});

test("followPull is done at once when the results have landed", async () => {
  const seen = await followOver([tried]);
  assert.deepEqual([seen.end, seen.clock], ["done", FOLLOW_EVERY_MS]);
});

test("followPull waits for no device that is gone or switched off", async () => {
  const gone = await followOver([idle], { ids: ["gone"] });
  assert.deepEqual([gone.end, gone.again], ["done", 0]);
  const off = { ...idle, devices: [{ ...phone, enabled: false }] };
  assert.equal((await followOver([off])).end, "done");
});

test("followPull gives up at 5 minutes", async () => {
  const seen = await followOver([going]);
  assert.equal(seen.end, "late");
  assert.equal(FOLLOW_FOR_MS, 300_000);
  assert.equal(seen.clock, FOLLOW_FOR_MS);
  assert.equal(seen.asked, FOLLOW_FOR_MS / FOLLOW_EVERY_MS);
});

test("followPull stops asking once the panel is closed", async () => {
  const before = await followOver([going], { active: () => false });
  assert.deepEqual([before.end, before.asked], ["stopped", 0]);
  let looks = 0;
  const during = await followOver([idle], { active: () => ++looks < 2 });
  assert.deepEqual([during.end, during.asked, during.again], ["stopped", 1, 0]);
});

test("followPull reads an unknown run as neither ended nor missed", async () => {
  const unknown = { ...idle, running: null };
  const late = await followOver([unknown]);
  assert.deepEqual([late.end, late.again], ["late", 0]);
  assert.equal(late.clock, FOLLOW_FOR_MS);
  const landed = await followOver([{ ...tried, running: null }, tried]);
  assert.deepEqual([landed.end, landed.asked, landed.again], ["done", 2, 0]);
});
