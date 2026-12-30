import assert from "node:assert/strict";
import test from "node:test";
import { copyText } from "./clipboard.js";

class FakeHTMLElement {
  constructor(tag, { disabled } = {}) {
    this.tag = tag;
    if (disabled !== undefined) this.disabled = disabled;
    this.style = { cssText: "" };
    this.value = "";
    this.readOnly = false;
    this.focused = 0;
    this.removed = 0;
    this.selection = null;
  }
  focus() {
    this.focused += 1;
  }
  setSelectionRange(start, end) {
    this.selection = [start, end];
  }
  remove() {
    this.removed += 1;
  }
}

/**
 * Run `fn` with fake browser globals for `copyText`.
 * @param {object} opts
 * @param {boolean} [opts.isSecureContext]
 * @param {((text: string) => Promise<void>) | null} [opts.writeText]
 * @param {() => boolean} [opts.execCommand]
 * @param {unknown} [opts.activeElement]
 * @param {(ctx: { body: FakeHTMLElement, created: FakeHTMLElement[] }) => Promise<void>} fn
 */
async function withEnv(
  {
    isSecureContext = true,
    writeText = null,
    execCommand = () => true,
    activeElement = null,
  },
  fn,
) {
  const prevWindow = globalThis.window;
  const prevDocument = globalThis.document;
  const prevNavigator = globalThis.navigator;
  const prevHTMLElement = globalThis.HTMLElement;
  const body = new FakeHTMLElement("body");
  body.appended = [];
  body.append = (node) => body.appended.push(node);
  const created = [];

  globalThis.HTMLElement = FakeHTMLElement;
  globalThis.window = { isSecureContext };
  Object.defineProperty(globalThis, "navigator", {
    value:
      writeText === "no-write"
        ? { clipboard: {} }
        : writeText
          ? { clipboard: { writeText } }
          : {},
    configurable: true,
    writable: true,
  });
  globalThis.document = {
    body,
    activeElement: activeElement === "body" ? body : activeElement,
    createElement(tag) {
      const node = new FakeHTMLElement(tag);
      created.push(node);
      return node;
    },
    execCommand,
  };
  try {
    await fn({ body, created });
  } finally {
    globalThis.window = prevWindow;
    globalThis.document = prevDocument;
    globalThis.HTMLElement = prevHTMLElement;
    Object.defineProperty(globalThis, "navigator", {
      value: prevNavigator,
      configurable: true,
      writable: true,
    });
  }
}

test("copyText uses navigator.clipboard.writeText in a secure context", async () => {
  const calls = [];
  await withEnv(
    {
      isSecureContext: true,
      writeText: async (text) => {
        calls.push(text);
      },
    },
    async ({ created }) => {
      assert.equal(await copyText("excerpt"), true);
      assert.deepEqual(calls, ["excerpt"]);
      assert.equal(created.length, 0);
    },
  );
});

test("copyText runs execCommand synchronously when not in a secure context", async () => {
  let ranSync = false;
  const prevBtn = new FakeHTMLElement("button");
  await withEnv(
    {
      isSecureContext: false,
      writeText: async () => {
        throw new Error("should not call clipboard API");
      },
      activeElement: prevBtn,
      execCommand: () => {
        ranSync = true;
        return true;
      },
    },
    async ({ created }) => {
      const promise = copyText("hello");
      assert.equal(ranSync, true);
      assert.equal(await promise, true);
      assert.equal(created.length, 1);
      assert.deepEqual(created[0].selection, [0, 5]);
      assert.equal(created[0].removed, 1);
      assert.equal(prevBtn.focused, 1);
    },
  );
});

test("copyText falls back to execCommand when writeText rejects or is missing", async () => {
  await withEnv(
    {
      isSecureContext: true,
      writeText: async () => {
        throw new Error("denied");
      },
      execCommand: () => false,
      activeElement: "body",
    },
    async ({ body }) => {
      assert.equal(await copyText("abc"), false);
      assert.equal(body.focused, 0);
    },
  );

  const disabledBtn = new FakeHTMLElement("button", { disabled: true });
  await withEnv(
    {
      isSecureContext: true,
      writeText: null,
      execCommand: () => {
        throw new Error("unsupported");
      },
      activeElement: disabledBtn,
    },
    async () => {
      assert.equal(await copyText("abc"), false);
      assert.equal(disabledBtn.focused, 0);
    },
  );

  await withEnv(
    {
      isSecureContext: true,
      writeText: "no-write",
      activeElement: new FakeHTMLElement("button", { disabled: false }),
      execCommand: () => true,
    },
    async () => {
      assert.equal(await copyText("ok"), true);
    },
  );

  await withEnv(
    {
      isSecureContext: false,
      activeElement: null,
      execCommand: () => true,
    },
    async () => {
      assert.equal(await copyText("ok"), true);
    },
  );
});
