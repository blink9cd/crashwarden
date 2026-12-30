/**
 * The page's calls to its backend, one at a time, and the one line that says what a slow one
 * is doing: on a busy computer these can hold the page's controls for minutes.
 */

import { serialQueue } from "./devices_state.js";
import { makeNode } from "./triage_panels.js";

/** What each slow action says it is doing. */
const WORDS = new Map([
  ["reinstall-crashkeep", "Reinstalling crashkeep."],
  ["install-agent", "Installing the agent."],
  ["reinstall-agent", "Reinstalling the agent."],
  ["uninstall-agent", "Uninstalling the agent."],
  ["save-config", "Saving configuration."],
  ["record", "Recording the verdict."],
  ["record-bucket", "Recording the bucket."],
  ["scrub-excerpt", "Scrubbing the report."],
  ["device-pull", "Starting a pull."],
  ["device-add", "Looking for devices."],
]);
/** What `device-add` says once a found device was picked. */
const ADDING = "Adding the device.";
const PATIENCE = "This can take several minutes on a busy computer.";

/**
 * The page's way to call its backend: `post` once every call before has ended, with a line in
 * `region`, a status region always on the page, from the asking until a slow call ends or
 * fails.
 * @param {HTMLElement} region
 * @param {(action: string, request: Record<string, unknown>) => Promise<any>} post
 * @returns {(action: string, request: Record<string, unknown>) => Promise<any>}
 */
export function slowCallBridge(region, post) {
  const queue = serialQueue();
  /** @type {HTMLElement[]} the lines of the slow calls not yet ended, the running one first */
  let lines = [];

  /** Show the first line alone, touching nothing when it is the one already said. */
  function paint() {
    if (region.children[0] !== lines[0]) {
      region.replaceChildren(...lines.slice(0, 1));
    }
  }

  return async function invoke(action, request) {
    const words = WORDS.get(action);
    if (!words) {
      return queue(() => post(action, request));
    }
    // Of the slow actions only `device-add` names an id, that of a found device picked.
    const said = request.id ? ADDING : words;
    const line = makeNode("div", "toast top-toast", `${said} ${PATIENCE}`);
    lines.push(line);
    paint();
    try {
      return await queue(() => post(action, request));
    } finally {
      lines = lines.filter((other) => other !== line);
      paint();
    }
  };
}
