# cw_status

The one status report crashkeep's, crashsieve's, and devicepull's `--mode status --format
json` print, so a program reading it, such as a menu-bar app, reads one shape from all
three. It is a library, not a
command: it has no command line, and nothing in it turns an input into an output a human
could run by hand.

## Why it exists

Each command already judges its own health and says so in text, with an exit code of `0`
(healthy), `1` (needs attention) or `2` (cannot judge). A program reading three text forms
would parse three sets of sentences, and break when any one of them is reworded. This
module holds the JSON shape once, so the commands cannot drift apart from each other or
from the programs reading them.

## The JSON object

`report_json(report)` returns one line of ASCII JSON (`ensure_ascii`, so a line break or a
non-ASCII letter in any text is escaped inside the line), its keys always in this order:

| Key | Value |
| --- | --- |
| `format` | `JSON_FORMAT`, the version of this shape |
| `tool` | the command's name |
| `exit_code` | `0`, `1` or `2`, from the worst reason |
| `verdict` | `healthy`, `needs attention` or `cannot judge`, the exit code's word; `off` for an off report |
| `summary` | the first reason's text, or `healthy`; `off (switched off)` for an off report |
| `rows` | `[[label, value], ...]` |
| `reasons` | `[{"kind": ..., "text": ...}, ...]`, each kind `needs attention` or `cannot judge` |

The exit code follows the worst reason: `2` when any reason cannot judge, else `1` when any
needs attention, else `0`. A `Reason` with any other kind raises `ValueError` when it is
built, so no report can hold a kind a reader does not know.

## The off report

An agent the user switched off is not broken, so its status is neither healthy nor a
reason. `off_report(tool, rows=())` builds a report marked `off=True`: exit code `0`,
verdict `off` (`OFF_VERDICT`), summary `off (switched off)` (`OFF_SUMMARY`), its rows kept
and no reasons. A `StatusReport` built with `off=True` and any reason raises `ValueError`,
because a reason would give it a failing exit code beside the verdict `off`. For every
report not marked off, `report.verdict` is its exit code's word.

Nothing here bounds how long a status command takes. Each tool's `launchctl` call has its
own timeout (`launchd_agent`'s `LAUNCHCTL_TIMEOUT_S`); a program that runs a status command
should still bound its own wait, and show a command it had to stop as cannot judge.

## From a text verdict

`report_from_lines(tool, code, lines, *, notes=())` maps a command's existing text verdict
onto a report, so a command can answer in JSON before it gathers rows of its own:

| Exit code | The report |
| --- | --- |
| `0` | No reasons; each line is a `("status", line)` row |
| `1` | Each line is a `needs attention` reason |
| `2` | Each line is a `cannot judge` reason |
| Anything else | Raises `ValueError` |

A failing code with no lines gets one reason naming the code, so the report's exit code is
always the command's own.

`notes` are lines a command prints after its verdict for information only, such as
crashkeep's discovery note. Each becomes a `("discovery", note)` row (`NOTE_LABEL`), after
any `status` rows, whatever the code, and never a reason, so it never changes the exit code.
With no notes, the report holds only the rows and reasons the lines give.

## How the commands reach it

crashkeep's `ck_libs`, crashsieve's `cs_libs`, and devicepull's `dp_libs` each name
`cw_status` in their library tables, beside `cw_launcher`, so their bounded searches find
this folder next to the commands' own folders in both layouts.

## Tests

`test_cw_status.py` builds reports from invented rows and reasons: the exit code from each
mix of reasons, the keys and their order, the summary, both refusals, one ASCII line for
non-ASCII text, the off report's verdict, summary, rows and refusal, the notes' rows, and a
property test that any lines and notes with any of the three codes round-trip through
`json.loads` with that exit code, each note a `discovery` row.

```bash
python cw_status/test_cw_status.py
```
