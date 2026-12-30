/**
 * What the Devices panel shows and does next, worked out from devicepull's own answer.
 */

/**
 * @typedef {object} DeviceRow
 * @property {string} id
 * @property {string} label
 * @property {boolean} enabled
 * @property {string | null} last_attempt
 * @property {string | null} last_success
 * @property {number} files_added
 * @property {string | null} problem
 */
/**
 * @typedef {object} DevicesReply
 * @property {boolean | null} running
 * @property {string} agent
 * @property {DeviceRow[]} devices
 */

/** How often a followed pull is asked about, and for how long at most. */
export const FOLLOW_EVERY_MS = 2000;
export const FOLLOW_FOR_MS = 5 * 60 * 1000;
/**
 * How long a pull just asked for may read as not running before it counts as ended:
 * launchd holds a job back for up to 10 seconds after its last start.
 */
export const SETTLE_MS = 15 * 1000;
/** How much of an id tells two devices of one model apart. */
const ID_TAIL = 4;

/**
 * `problem` ended as a sentence, so another can follow it. Most are one already, but
 * devicepull passes on a tool error it does not know just as it came.
 * @param {string} problem
 */
function endSentence(problem) {
  const text = problem.trimEnd();
  return /[.!?]$/.test(text) ? text : `${text}.`;
}

/**
 * One device's line, and whether it offers Try again.
 * @param {DeviceRow} device
 * @param {boolean} running
 * @returns {{ text: string, retry: boolean }}
 */
export function describeDevice(device, running) {
  const copied = device.last_success
    ? `Last copied ${new Date(device.last_success).toLocaleString()}`
    : "";
  if (!device.enabled) {
    const text = copied ? `Switched off. ${copied}` : "Switched off";
    return { text, retry: false };
  }
  if (device.problem) {
    const text = copied
      ? `${endSentence(device.problem)} ${copied}`
      : device.problem;
    return { text, retry: true };
  }
  if (copied) {
    return { text: copied, retry: false };
  }
  return running
    ? { text: "Waiting for its first copy…", retry: false }
    : { text: "Not copied yet", retry: true };
}

/**
 * Whether device `id` has been tried at or after `since`.
 * @param {{ devices: DeviceRow[] }} reply
 * @param {string} id
 * @param {string} since
 */
export function settled(reply, id, since) {
  const tried = reply.devices.find((device) => device.id === id)?.last_attempt;
  return Boolean(tried) && Date.parse(String(tried)) >= Date.parse(since);
}

/**
 * Whether the run that was going when `id` was added has ended without trying it.
 * @param {DevicesReply} reply
 * @param {string} id
 * @param {string} since
 */
export function needsAnotherPull(reply, id, since) {
  return (
    reply.running === false &&
    reply.agent === "on" &&
    !settled(reply, id, since)
  );
}

/**
 * A runner that starts each call only when the one before it has ended. The host refuses a
 * second backend action while one runs, and polling would meet the page's own calls.
 */
export function serialQueue() {
  /** @type {Promise<unknown>} */
  let last = Promise.resolve();
  /**
   * @template T
   * @param {() => Promise<T>} call
   * @returns {Promise<T>}
   */
  return function run(call) {
    const next = last.then(call, call);
    last = next.catch(() => undefined);
    return next;
  };
}

/**
 * The panel's heading line: how many devices, and what is going on with pulls.
 * @param {DevicesReply} reply
 * @param {boolean} [watched] whether the pull is still being asked about
 */
export function summarizeDevices(reply, watched = true) {
  const count = reply.devices.length;
  const parts = [
    count === 0 ? "No devices" : `${count} device${count === 1 ? "" : "s"}`,
  ];
  if (reply.running) {
    parts.push(
      watched ? "pull in progress" : "a pull was running when last checked",
    );
  }
  if (reply.agent === "off") {
    parts.push("daily pulls are switched off");
  }
  return parts.join(", ");
}

/**
 * One line for each device tried since the last answer; empty when there is none, or no
 * earlier answer to compare with.
 * @param {{ devices: DeviceRow[] } | null} before
 * @param {{ devices: DeviceRow[] }} after
 */
export function newResults(before, after) {
  if (!before) {
    return "";
  }
  const known = new Map(before.devices.map((row) => [row.id, row]));
  const names = deviceNames(after.devices);
  return after.devices
    .map((row, i) => ({ row, name: names[i] }))
    .filter(
      ({ row }) =>
        row.last_attempt &&
        row.last_attempt !== known.get(row.id)?.last_attempt,
    )
    .map(({ row, name }) => `${name}: ${describeDevice(row, false).text}`)
    .join("\n");
}

/**
 * What to call each device, with the end of its id where two share a name.
 * @param {ReadonlyArray<{ id: string, name: string }>} devices
 */
export function distinctNames(devices) {
  const names = devices.map((device) => device.name);
  return names.map((name, i) =>
    names.indexOf(name) === names.lastIndexOf(name)
      ? name
      : `${name} (id ending ${devices[i].id.slice(-ID_TAIL)})`,
  );
}

/**
 * What to call each added device.
 * @param {ReadonlyArray<DeviceRow>} devices
 */
export const deviceNames = (devices) =>
  distinctNames(devices.map(({ id, label }) => ({ id, name: label })));

/**
 * @typedef {object} Following
 * @property {string[]} ids the devices whose results are awaited
 * @property {string} since when the pull was asked for
 * @property {() => Promise<DevicesReply | null>} ask null when the answer could not be had
 * @property {() => Promise<boolean>} pullAgain whether another pull is now going
 * @property {(ms: number) => Promise<void>} wait
 * @property {() => number} now in milliseconds
 * @property {() => boolean} active false once nobody is looking any more
 */

/**
 * Ask about a pull until it ends with every awaited device tried. A run that was already
 * going read the old device list, so a device it missed gets one more pull, never two. Until
 * `SETTLE_MS` after a pull was asked for, one that is not running may only be about to start.
 * @param {Following} following
 * @returns {Promise<"done" | "missed" | "late" | "stopped">}
 */
export async function followPull(following) {
  const { ids, since, ask, pullAgain, wait, now, active } = following;
  let begun = now();
  const deadline = begun + FOLLOW_FOR_MS;
  let pulledAgain = false;
  while (now() < deadline) {
    await wait(FOLLOW_EVERY_MS);
    if (!active()) {
      return "stopped";
    }
    const reply = await ask();
    if (!active()) {
      return "stopped";
    }
    if (reply?.running !== false) {
      continue;
    }
    const left = reply.devices.filter(
      (row) =>
        ids.includes(row.id) && row.enabled && !settled(reply, row.id, since),
    );
    if (left.length === 0) {
      return "done";
    }
    if (now() - begun < SETTLE_MS) {
      continue;
    }
    if (
      pulledAgain ||
      !left.some((row) => needsAnotherPull(reply, row.id, since))
    ) {
      return "missed";
    }
    pulledAgain = true;
    if (!(await pullAgain())) {
      return "stopped";
    }
    begun = now();
  }
  return "late";
}
