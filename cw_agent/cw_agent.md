# cw_agent

The two things a crashwarden status asks launchd about its agent: whether the agent is
switched off (`read_switch`), and whether it is loaded (`read_state`). crashkeep, crashsieve,
and devicepull share it. It is a library with no command line.

## A late answer is not a fault

A busy Mac can leave a launchctl call unanswered, which says nothing about the agent. Such a
call comes back as a `late` line, apart from the problems, and a status with only late lines
exits `75` ([cw_status.md](../cw_status/cw_status.md)). A read launchd refused is a problem, which
the commands print under `Could not read:`, since a reader must know the answer is partial. Only the runner's own timeout signal makes a line late, never a message's words.

- `read_switch(ctl, label, name=..., installed=...)` returns a `Switch`: `off`, `problems`,
  and `late`. The switch counts only while the agent's plist is installed, since uninstall
  leaves launchd's switch as it was, so with no plist a late read says nothing.
- `read_state(ctl, label, name=...)` returns launchd's answer, or `None` with its late line.

- `may_be_off(state, switch_late=...)` says whether that leaves it open that the agent is off:
  its switch read was late, and launchd did not say it is loaded. A caller must then not call
  the agent missing, nor hold an old or absent run against it. A late state read alone leaves
  nothing open, since the switch answered on. What being off cannot explain (a failed copy, a
  malformed record, a plist that drifted) is reported all the same.

## The limits

Each call is capped at `CALL_TIMEOUT_S`, 30 seconds. Two hung calls then end at 60 seconds,
inside the 90 an external status monitor gives a status and the 120 the menu-bar app does. The 30 left are for
starting Python and reading files, which for crashkeep means walking its whole archive.

## How the commands reach it

crashkeep's `ck_libs`, crashsieve's `cs_libs`, and devicepull's `dp_libs` each name `cw_agent`
in their library tables, so their bounded searches find this folder next to the commands' own
folders in both layouts.

## Tests

`test_cw_agent.py` hangs and refuses each read on a clock that advances, tries every state
beside a late and an answered switch, and pins the total under its callers' limits. It never reaches the real launchd.

```bash
python cw_agent/test_cw_agent.py
```
