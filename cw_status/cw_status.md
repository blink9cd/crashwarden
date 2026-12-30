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
| `exit_code` | `0`, `1`, `2`, or `75`, as below |
| `verdict` | `healthy`, `needs attention` or `cannot judge`, the exit code's word; `off` for an off report |
| `summary` | the text of the first reason behind the exit code, or `healthy`; `off (switched off)` for an off report |
| `rows` | `[[label, value], ...]` |
| `reasons` | `[{"kind": ..., "text": ...}, ...]`, each kind `needs attention` or `cannot judge`, and nothing else; a timed-out one reads as any other `cannot judge`, so only `exit_code` `75` says that slowness is all that is wrong |

A command that knows what a client may keep quiet prints `marked_json(report, marks,
partial=..., unreachable=...)` instead, which adds keys an older reader ignores:

| Key | Where | Value |
| --- | --- | --- |
| `cause` | a reason | what the reason is known by: the same text for as long as one failure lasts, with no age, moving size, or run time that changes by itself, and different for a new failure |
| `causes` | a reason | a list, only when the reason sums up several failures: the cause of each, so a client can keep each quiet on its own; `cause` still names them together |
| `late` | a reason | `true` when the reason is only a read that ran out of time, in place of `cause` |
| `snooze` | a reason | the id of the device whose snooze clears it |
| `partial` | the object | `true` when the command did not look at everything, so a problem the answer does not name may still be there; always so with a late reason |
| `unreachable` | the object | a list, only when there are any: the ids of the devices whose last attempt did not reach them. A problem of one of them that the answer does not name may still be there, and every other is judged as ever; a device's causes start with its id and a colon |

A line that ends by asking for a reinstall (`reinstall it`, `run --mode install again`) reads
`open Setup in Crashwarden to reinstall it` in this object alone, since a tray never sends its user to
a terminal; its cause stays the tool's own line, and the text form keeps the command.

`marks` maps a reason's text to its `Mark(cause, causes=(), snooze="", lines=())`; a reason with no mark is known by
its own text. `steady_error` takes the parts that change by themselves, such as a temporary
file's name, out of an error before it becomes a cause.

## The text form

`text_lines(lines, marks=..., unread=..., late=..., notes=...)` lays out the text form: the verdict's
lines, then the launchd reads that failed under `Could not read:`, the late reads under
`Ran out of time:`, and the notes under `Notes:`, each heading only when it has lines. A program
reading the text can so tell a real problem from a read that got no answer or from information:
`agent_status` takes either kind of read for a partial answer. A failed read still fails the
status, so with no other line the text opens with `launchd could not be read` (`UNREAD_ONLY`). `headline(text)` is the first line that is no heading.

A reader of the text knows a failure by its line, and has no `causes`. So a line whose mark has
`lines` is printed as those, one for each failure it sums up, and a second failure never stands
behind the first. That holds up to the number a command keeps a line for (20 in crashkeep and
devicepull). The rest share one line with their count, and a reader that takes a count for a
number that moves by itself, as a line-based monitor does through `agent_status`, stays silent when it grows.

The exit code follows the worst reason: `2` when any reason cannot judge, else `1` when any
needs attention, else `0`. A reason only because a check ran out of time is marked
`timed_out`, and decides nothing while any other reason stands: the exit code is `75`
(`EXIT_TIMED_OUT`), with the verdict `cannot judge`, only when every reason is one. That rule
is the shared `status_report` library's, whose names this module re-exports. A `Reason` with any other kind raises `ValueError` when it is
built, so no report can hold a kind a reader does not know.

## The off report

An agent the user switched off is not broken, so its status is neither healthy nor a
reason. `off_report(tool, rows=())` builds a report marked `off=True`: exit code `0`,
verdict `off` (`OFF_VERDICT`), summary `off (switched off)` (`OFF_SUMMARY`), its rows kept
and no reasons. A `StatusReport` built with `off=True` and any reason raises `ValueError`,
because a reason would give it a failing exit code beside the verdict `off`. For every
report not marked off, `report.verdict` is its exit code's word.

Nothing here bounds how long a status command takes. A program that runs one should bound its
own wait, and treat a command it had to stop as it treats exit `75`: slow, which says nothing
about the agent.

## From a text verdict

`report_from_lines(tool, code, lines, *, notes=(), late=())` maps a command's existing text verdict
onto a report, so a command can answer in JSON before it gathers rows of its own:

| Exit code | The report |
| --- | --- |
| `0` | No reasons; each line is a `("status", line)` row |
| `1` | Each line is a `needs attention` reason |
| `2` | Each line is a `cannot judge` reason |
| `75` | Each line, if any, is a `cannot judge` reason marked `timed_out`, ahead of the `late` ones; the commands give none, and the `late` lines are the whole answer |
| Anything else | Raises `ValueError` |

A failing code with no lines gets one reason naming the code (`75` only when it has no `late`
lines either), so the report's exit code is always the command's own.

`late` holds a line for each check that only ran out of time. Each becomes a `cannot judge`
reason marked `timed_out`, after the code's own, so it never changes a code of `1` or `2`; with
code `0` it raises `ValueError`, since a verdict missing a check is not healthy.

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
