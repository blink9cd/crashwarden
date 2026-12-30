# cw_windows

What crashkeep and crashsieve share on Windows, where Task Scheduler runs them. It is a library
with no command line.

## Task Scheduler's handle

`real_scheduler(limit_s)` is this system's `agent_scheduler` backend, opening no console window.
`limit_s` bounds each `schtasks` call below the library's own 30 seconds, for a caller that must
answer sooner, such as a status or a session line. `capped_run` is that bound alone.

- `is_on(scheduler, home, label)` says whether a task is installed and switched on. Task
  Scheduler's answer can be unknown: it took too long, or a Windows in another language words it
  otherwise. The file the install leaves, `task_file(home, label)`, then decides.
- `switch(scheduler, label, enabled)` switches an installed task, and refuses a missing one.
- `start_first_run(scheduler, label, otherwise=...)` starts a task just installed, as a LaunchAgent
  runs when it is loaded, and returns the line to print. A start that cannot be confirmed is no
  error: a short run can end before it is seen running, and waiting to see it can take about 30
  seconds. The line then ends with `otherwise`, which
  says when the task runs by itself.

## crashkeep's archive

`default_archive(local)` is where crashkeep keeps its copies when its config names no `archive`,
`local` being `%LOCALAPPDATA%`. crashkeep applies it as it reads the config, and crashsieve, which
reads that file with its own code, applies the same one.

## The awake clock

crashkeep's run record holds `awake_s`, how many seconds that boot had been awake when the run
finished, so a collector that stopped can be told from a PC that slept.

- `real_awake_s()` reads the clock (`QueryUnbiasedInterruptTime`), and is `None` off Windows.
- `usable_awake_s(value)` is `value`, or `None` when it is no whole number of seconds from 0 to
  ten years, which no uptime passes.
- `awake_since(current, recorded)` is the difference. After a restart the count begins again, and
  a value below the recorded one is taken as it is. A new boot already awake for longer than the
  recorded value therefore undercounts, and on a PC that restarts often the count may never pass
  the limit.
- `aware_time(text)` is the record's finish time, or `None` when the text is no time with a UTC
  offset.
- `stopped_by_clock(finished, now=..., awake_s=...)` covers those restarts: the run finished over
  `STALE_AFTER`, three days, ago, and the count since it is over `DUE_AFTER_S`, one hour, by which
  the hourly task was due. A run that recorded no count is held to this boot's own.

crashkeep's status and crashsieve's session line both say the collector has stopped past
`STOPPED_AFTER_S`, three hours awake, or when `stopped_by_clock` says so. A PC that is never awake
for more than an hour a boot may never be named.

## The log for missing streams

`pythonw.exe`, which the tasks run, has no standard output or error. `with_log` puts `agent.log`,
in the state folder, in place of each missing stream:

- It is opened to append, and emptied through that same handle once it is past 1 MB, so an
  overlapping run's lines are never written over.
- It escapes what UTF-8 cannot hold. `force_utf8_streams` makes a stream strict, so a command calls
  `keep_log_escaping` right after it.
- One that cannot be opened costs the lines, never the run.

## How the commands reach it

crashkeep's `ck_libs` and crashsieve's `cs_libs` each name `cw_windows` in their library tables,
so their bounded searches find this folder next to the commands' own folders in both layouts.

## Tests

`test_cw_windows.py` replaces the process runner, so it never asks the real Task Scheduler.

```bash
python cw_windows/test_cw_windows.py
```
