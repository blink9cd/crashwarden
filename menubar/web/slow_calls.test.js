/**
 * The line that says what a slow action is doing, over the stand-ins in `devices_fakes.js`.
 */
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { settle } from "./devices_fakes.js";
import { slowCallBridge } from "./slow_calls.js";

const BUSY = "This can take several minutes on a busy computer.";

/** A bridge over a line on a page, each call held until the test ends it. */
function makeBridge() {
  const region = globalThis.document.createElement("div");
  const posted = [];
  const invoke = slowCallBridge(
    region,
    (action, request) =>
      new Promise((done, fail) => posted.push({ action, request, done, fail })),
  );
  return { region, posted, invoke };
}

test("each slow action says what is running, and only while it runs", async () => {
  const cases = [
    ["reinstall-crashkeep", {}, "Reinstalling crashkeep."],
    ["record", {}, "Recording the verdict."],
    ["record-bucket", {}, "Recording the bucket."],
    ["scrub-excerpt", {}, "Scrubbing the report."],
    ["device-pull", {}, "Starting a pull."],
    ["device-add", {}, "Looking for devices."],
    ["device-add", { id: "fake-0001" }, "Adding the device."],
  ];
  for (const [action, request, words] of cases) {
    const { region, posted, invoke } = makeBridge();
    const asked = invoke(action, request);
    // Said at once, before the call's own turn comes.
    assert.equal(region.textContent, `${words} ${BUSY}`);
    assert.equal(region.children[0].className, "toast top-toast");
    await settle();
    assert.deepEqual([posted[0].action, posted[0].request], [action, request]);
    posted[0].done("the reply");
    assert.equal(await asked, "the reply");
    assert.deepEqual(region.children, []);
  }
});

test("a slow action that fails takes its line away and passes the failure on", async () => {
  const { region, posted, invoke } = makeBridge();
  const asked = invoke("record", {});
  await settle();
  posted[0].fail(new Error("Timed out."));
  await assert.rejects(asked, /Timed out\./);
  assert.deepEqual(region.children, []);
});

test("an action that is not slow says nothing", async () => {
  const { region, posted, invoke } = makeBridge();
  const asked = invoke("detail", {});
  await settle();
  assert.deepEqual(region.children, []);
  posted[0].done("the reply");
  assert.equal(await asked, "the reply");
});

test("calls run one at a time, and the line names the one running", async () => {
  const { region, posted, invoke } = makeBridge();
  const first = invoke("device-pull", {});
  const line = region.children[0];
  const second = invoke("record", {});
  await settle();
  assert.equal(posted.length, 1);
  // Left as it was, so a screen reader does not say it again.
  assert.equal(region.children[0], line);
  posted[0].done();
  await first;
  await settle();
  assert.equal(region.textContent, `Recording the verdict. ${BUSY}`);
  assert.equal(posted.length, 2);
  posted[1].done();
  await second;
  assert.deepEqual(region.children, []);
});

test("the line's place is a status region that is always on the page", () => {
  const dir = path.dirname(fileURLToPath(import.meta.url));
  const html = fs.readFileSync(path.join(dir, "index.html"), "utf8");
  // Hidden, it could not announce the words that arrive as it is shown.
  assert.match(html, /<div id="working-line" role="status"><\/div>/);
});
