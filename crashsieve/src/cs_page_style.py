"""The sweep page's one style block, a constant so the page's policy can pin its hash.

The page runs no script, so its groups switch with CSS alone: one visually hidden radio input
per group sits ahead of the sidebar and the main column, and a checked input shows its panel
and highlights its label through the general sibling combinator. The per-group rules are
generated here from ``GROUPS`` once, at import, so the text (and its hash) is fixed for a
release and never depends on a sweep. The text must never hold ``</style``, which would
end the element early; a test holds that.

Every color is a token, defined in ``LIGHT`` and redefined in ``DARK``; the tests check the
contrast of each text and background pair the page uses, in both palettes.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from cs_page_model import BUCKET_GROUPS, GROUPS

#: The light palette, on the bare root so the page reads correctly with no preference.
LIGHT: Final[Mapping[str, str]] = MappingProxyType(
    {
        "bg": "#f6f8fa",
        "fg": "#1f2328",
        "muted": "#59636e",
        "card": "#ffffff",
        "border": "#d1d9e0",
        "accent": "#008080",
        "on-accent": "#ffffff",
        "accent-bg": "#e0f4f4",
        "accent-fg": "#007373",
        "pill-bg": "#eaeef2",
        "code-bg": "#f6f8fa",
        "ok-bg": "#dafbe1",
        "ok-fg": "#116329",
        "warn-bg": "#fff8c5",
        "warn-fg": "#7d4e00",
        "bad-bg": "#ffebe9",
        "bad-fg": "#a40e26",
        "dot-ok": "#1a7f37",
        "dot-warn": "#9a6700",
        "dot-bad": "#cf222e",
        "shadow": "0 1px 2px rgba(31, 35, 40, 0.06)",
    }
)
#: The dark palette, applied under the system's dark preference; the same token names.
DARK: Final[Mapping[str, str]] = MappingProxyType(
    {
        "bg": "#0d1117",
        "fg": "#e6edf3",
        "muted": "#9198a1",
        "card": "#151b23",
        "border": "#3d444d",
        "accent": "#2bb5b5",
        "on-accent": "#0d1117",
        "accent-bg": "#132b2b",
        "accent-fg": "#2bb5b5",
        "pill-bg": "#262c36",
        "code-bg": "#0d1117",
        "ok-bg": "#12261e",
        "ok-fg": "#56d364",
        "warn-bg": "#2e2208",
        "warn-fg": "#e3b341",
        "bad-bg": "#3c1618",
        "bad-fg": "#ff7b72",
        "dot-ok": "#3fb950",
        "dot-warn": "#d29922",
        "dot-bad": "#f85149",
        "shadow": "0 1px 2px rgba(0, 0, 0, 0.3)",
    }
)

_SANS: Final = '-apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif'
_MONO: Final = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
#: The small, bold, rounded label shape a count, a status and a chip share.
_PILL: Final = "font-size: 0.75rem; font-weight: 600; padding: 0.05rem 0.5rem;"


def _tokens(palette: Mapping[str, str]) -> str:
    """*palette* as custom property declarations."""
    return " ".join(f"--{name}: {value};" for name, value in palette.items())


#: Page frame, header and sidebar. `--frame` and `--gutter` are the body column's width and
#: side padding; the header reads both, so its band spans the window while its contents
#: line up with the centered column below it on any width.
_FRAME: Final = f"""* {{ box-sizing: border-box; }}
body {{ --frame: 80rem; --gutter: 1.5rem; margin: 0; background: var(--bg); color: var(--fg);
  font: 15px/1.5 {_SANS}; }}
a {{ color: var(--accent-fg); }}
.top {{ padding: 1.25rem max(var(--gutter), calc((100% - var(--frame)) / 2 + var(--gutter)))
  1rem; background: var(--card);
  border-bottom: 1px solid var(--border); }}
.top h1 {{ display: flex; align-items: center; gap: 0.45rem; margin: 0; font-size: 1.6rem;
  font-weight: 650; letter-spacing: -0.01em; }}
.mark {{ flex: none; width: 1.2em; height: 1.2em; }}
.built {{ margin: 0.35rem 0 0; color: var(--fg); font-size: 1.05rem; font-weight: 600; }}
.swept {{ margin: 0.15rem 0 0; color: var(--muted); overflow-wrap: anywhere; }}
.saved {{ margin: 0.15rem 0 0; color: var(--muted); font-size: 0.875rem; }}
.shell {{ display: grid; grid-template-columns: 16rem minmax(0, 1fr); gap: 2rem;
  max-width: var(--frame); margin: 0 auto; padding: var(--gutter); }}
.tab-input {{ position: absolute; width: 1px; height: 1px; margin: 0; overflow: hidden;
  clip: rect(0 0 0 0); white-space: nowrap; opacity: 0; pointer-events: none; }}
.side h2 {{ margin: 0 0 0.5rem; color: var(--muted); font-size: 0.75rem; font-weight: 600;
  letter-spacing: 0.06em; text-transform: uppercase; }}
.health {{ list-style: none; margin: 0 0 1.75rem; padding: 0; }}
.h {{ padding: 0.5rem 0; border-bottom: 1px solid var(--border); }}
.h:last-child {{ border-bottom: 0; }}
.hhead {{ display: flex; align-items: center; gap: 0.5rem; }}
.dot {{ flex: none; width: 0.5rem; height: 0.5rem; border-radius: 50%; }}
.h0 .dot {{ background: var(--dot-ok); }}
.h1 .dot {{ background: var(--dot-warn); }}
.h2 .dot {{ background: var(--dot-bad); }}
.hoff .dot {{ background: var(--muted); }}
.hwait .dot {{ background: var(--muted); }}
.hname {{ font-weight: 600; }}
.state {{ margin-left: auto; border-radius: 999px; {_PILL} }}
.h0 .state {{ background: var(--ok-bg); color: var(--ok-fg); }}
.h1 .state {{ background: var(--warn-bg); color: var(--warn-fg); }}
.h2 .state {{ background: var(--bad-bg); color: var(--bad-fg); }}
.hoff .state {{ background: var(--pill-bg); color: var(--muted); }}
.hwait .state {{ background: var(--pill-bg); color: var(--muted); }}
.hline {{ display: block; margin: 0.2rem 0 0 1rem; color: var(--muted);
  font-size: 0.8125rem; overflow-wrap: anywhere; }}
.h > details > summary {{ display: flex; align-items: center; gap: 0.5rem;
  cursor: pointer; }}
.h > details > summary::after {{ content: "+"; color: var(--muted); font-weight: 600; }}
.h > details[open] > summary::after {{ content: "-"; }}
.h > details > .caption {{ margin: 0.5rem 0 0.25rem 1rem; }}
.h > details > .cmd {{ margin: 0 0 0 1rem; }}
.tabs {{ display: flex; flex-direction: column; gap: 0.125rem; }}
.tab {{ display: flex; align-items: center; justify-content: space-between; gap: 0.5rem;
  padding: 0.45rem 0.75rem; border-radius: 8px; cursor: pointer; }}
.tab:hover {{ background: var(--pill-bg); }}
.tab.zero {{ color: var(--muted); }}
label[for="g-waiting"] {{ margin-bottom: 0.75rem; }}
.count {{ min-width: 1.6rem; text-align: center; border-radius: 999px;
  background: var(--pill-bg); {_PILL} }}
"""

#: The main column: panels, cards and their parts.
_MAIN: Final = f"""main {{ min-width: 0; overflow-wrap: anywhere; }}
.panel {{ display: none; }}
.panel > h2 {{ margin: 0 0 1rem; font-size: 1.25rem; font-weight: 650; }}
.sig, .burst, .bad {{ margin-bottom: 0.75rem; background: var(--card);
  border: 1px solid var(--border); border-radius: 8px; box-shadow: var(--shadow); }}
.sig > summary {{ position: relative; padding: 0.75rem 1rem 0.75rem 2.25rem;
  list-style: none; cursor: pointer; }}
.sig > summary::-webkit-details-marker {{ display: none; }}
.sig > summary::before {{ content: ""; position: absolute; left: 1rem; top: 1.2rem;
  width: 0.4rem; height: 0.4rem; border: solid var(--muted); border-width: 2px 2px 0 0;
  transform: rotate(45deg); }}
.sig[open] > summary::before {{ transform: rotate(135deg); }}
.sig > :not(summary) {{ margin: 0 1rem 0.75rem 2.25rem; }}
.line1 {{ display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; }}
.line2 {{ display: block; margin-top: 0.2rem; color: var(--muted); font-size: 0.8125rem; }}
.proc {{ font-size: 1.0625rem; font-weight: 600; }}
.pill {{ border-radius: 999px; background: var(--pill-bg); color: var(--muted); {_PILL} }}
.pill.deleted {{ background: var(--ok-bg); color: var(--ok-fg); }}
.pill.retired {{ background: var(--warn-bg); color: var(--warn-fg); }}
.chip {{ border-radius: 6px; background: var(--accent-bg); color: var(--accent-fg); {_PILL} }}
.chip.warn {{ background: var(--warn-bg); color: var(--warn-fg); }}
.summary {{ color: var(--muted); }}
.caption {{ margin-bottom: 0.25rem; color: var(--muted); font-size: 0.75rem;
  font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; }}
pre.cmd {{ padding: 0.6rem 0.75rem; background: var(--code-bg); border-radius: 8px;
  border: 1px solid var(--border); font: 0.8125rem/1.5 {_MONO};
  white-space: pre-wrap; overflow-wrap: anywhere; }}
.size {{ border-radius: 999px; {_PILL} }}
.size-critical {{ background: var(--bad-fg); color: var(--on-accent); }}
.size-high {{ background: var(--bad-bg); color: var(--bad-fg); }}
.size-medium {{ background: var(--warn-bg); color: var(--warn-fg); }}
.size-low {{ background: var(--pill-bg); color: var(--muted); }}
.party {{ border-radius: 999px; {_PILL} }}
.party-first {{ background: var(--accent-bg); color: var(--accent-fg); }}
.party-third {{ background: var(--pill-bg); color: var(--muted); }}
.access {{ border-radius: 999px; {_PILL} }}
.access-exec, .access-write {{ background: var(--bad-bg); color: var(--bad-fg); }}
.access-read {{ background: var(--warn-bg); color: var(--warn-fg); }}
.chip.launched {{ background: var(--pill-bg); color: var(--fg); }}
.err {{ display: block; margin-top: 0.3rem; font: 0.8125rem/1.5 {_MONO};
  white-space: pre-wrap; overflow-wrap: anywhere; }}
.panel > h3.os {{ margin: 1.25rem 0 0.5rem; color: var(--muted); font-size: 0.8125rem;
  font-weight: 600; }}
.stack {{ margin: 0; padding: 0.4rem 0.75rem; list-style: none; background: var(--code-bg);
  border-radius: 8px; font: 0.75rem/1.5 {_MONO}; white-space: pre-wrap;
  overflow-wrap: anywhere; }}
.record {{ padding: 0.75rem; border: 1px solid var(--border); border-radius: 8px; }}
.record h4 {{ margin: 0 0 0.25rem; font-size: 0.9375rem; }}
.record p {{ margin: 0 0 0.5rem; }}
.verdicts {{ margin: 0; padding: 0 0 0 1rem; font-size: 0.8125rem; }}
.verdicts code {{ font: 0.8125rem/1.5 {_MONO}; }}
.proc code, .label code, .summary code {{ font-family: {_MONO}; font-size: 0.9em;
  padding: 0 0.2em; background: var(--code-bg); border-radius: 4px; }}
.summary strong {{ color: var(--fg); font-weight: 600; }}
.all > summary {{ color: var(--accent-fg); cursor: pointer; }}
.siglist {{ margin: 0; padding: 0; list-style: none; }}
.siglist > li {{ padding: 0.35rem 0; border-top: 1px solid var(--border);
  font-size: 0.8125rem; }}
.siglist .proc {{ font-size: 0.875rem; }}
.reports {{ padding: 0; list-style: none; }}
.reports > li {{ padding: 0.5rem 0; border-top: 1px solid var(--border); }}
.time {{ margin-right: 0.5rem; color: var(--muted); font: 0.8125rem/1.5 {_MONO}; }}
.file {{ font-weight: 500; }}
.term {{ margin-left: 0.5rem; color: var(--muted); }}
.frames {{ margin: 0.35rem 0 0; padding: 0 0 0 0.75rem; list-style: none;
  border-left: 2px solid var(--border); font: 0.8125rem/1.6 {_MONO};
  white-space: pre-wrap; overflow-wrap: anywhere; }}
.earlier {{ color: var(--muted); font-size: 0.8125rem; }}
.burst {{ padding: 0.75rem 1rem; }}
.unreadable {{ margin: 0; padding: 0; list-style: none; }}
.bad {{ padding: 0.6rem 1rem; }}
.bad .file, .bad .reason {{ display: block; }}
.bad .reason {{ color: var(--muted); font-size: 0.8125rem; }}
.simulated {{ margin: 0; padding: 0; list-style: none; }}
.sim {{ padding: 0.6rem 1rem; }}
.sim .proc, .sim .reason {{ display: block; }}
.sim .reason {{ color: var(--muted); font-size: 0.8125rem; }}
.dropped {{ padding: 0.5rem 0.75rem; border-radius: 8px; background: var(--warn-bg);
  color: var(--warn-fg); font-weight: 600; }}
.empty {{ padding: 3rem 0; text-align: center; color: var(--muted); }}
"""

#: The chevron turns smoothly only for a reader who has not asked for less motion.
_MOTION: Final = """@media (prefers-reduced-motion: no-preference) {
  .sig > summary::before { transition: transform 0.15s; }
}
"""

#: Below 48rem the sidebar stacks above the list and the groups wrap as pills.
_PHONE: Final = """@media (max-width: 48rem) {
  body { --gutter: 1rem; }
  .shell { grid-template-columns: minmax(0, 1fr); gap: 1.25rem; }
  .tabs { flex-direction: row; flex-wrap: wrap; gap: 0.375rem; }
  .tab { border: 1px solid var(--border); border-radius: 999px; padding: 0.3rem 0.75rem; }
  label[for="g-waiting"] { margin: 0 0.5rem 0 0; }
}
"""


def _palettes() -> str:
    """Both palettes: light on the bare root, dark under the system's dark preference."""
    return (
        f":root {{ {_tokens(LIGHT)} }}\n"
        "@media (prefers-color-scheme: dark) {\n"
        f"  :root {{ color-scheme: dark; {_tokens(DARK)} }}\n"
        "}\n"
    )


def _group_rules(key: str) -> str:
    """Group *key*'s rules: show its panel, highlight its label and count, ring its focus."""
    tab = f'#g-{key}:checked ~ nav label[for="g-{key}"]'
    return (
        f"#g-{key}:checked ~ main #p-{key} {{ display: block; }}\n"
        f"{tab} {{ background: var(--accent-bg); color: var(--accent-fg); "
        "font-weight: 600; }\n"
        f"{tab} .count {{ background: var(--accent); color: var(--on-accent); }}\n"
        f'#g-{key}:focus-visible ~ nav label[for="g-{key}"] '
        "{ outline: 2px solid var(--accent); outline-offset: 2px; }\n"
    )


#: The whole style block's text, as the page ships it between its style tags.
STYLE: Final[str] = (
    _palettes()
    + _FRAME
    + _MAIN
    + _MOTION
    + _PHONE
    + "".join(_group_rules(key) for key, _ in GROUPS)
)
#: The style of a page with bucket rules: ``STYLE`` and its two bucket groups' rules. A
#: page with no rules keeps ``STYLE`` itself, so its bytes and its policy's hash are the
#: ones they were before buckets existed.
BUCKETED_STYLE: Final[str] = STYLE + "".join(
    _group_rules(key) for key, _ in BUCKET_GROUPS
)
