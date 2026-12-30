/**
 * Clipboard copy helper for the Crashwarden triage page.
 *
 * Uses the async Clipboard API only inside a secure context; otherwise runs
 * `document.execCommand("copy")` synchronously within the user gesture and
 * restores focus only to an enabled, non-body element.
 */

/**
 * Copy `text` via a hidden textarea synchronously, preserving focus.
 * @param {string} text
 * @returns {boolean}
 */
function copyViaExecCommand(text) {
  const prev = document.activeElement;
  const area = Object.assign(document.createElement("textarea"), {
    value: text,
    readOnly: true,
  });
  area.className = "sr-only";
  document.body.append(area);
  let copied = false;
  try {
    area.focus();
    area.setSelectionRange(0, text.length);
    copied = document.execCommand("copy");
  } catch {
    copied = false;
  }
  area.remove();
  if (
    prev instanceof HTMLElement &&
    prev !== document.body &&
    !("disabled" in prev && prev.disabled)
  ) {
    prev.focus();
  }
  return copied;
}

/**
 * Copy `text` to the clipboard, falling back to a hidden textarea for WKWebView.
 * @param {string} text
 * @returns {Promise<boolean>}
 */
export async function copyText(text) {
  if (window.isSecureContext && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Fall back to execCommand when WKWebView rejects Clipboard API.
    }
  }
  return copyViaExecCommand(text);
}
