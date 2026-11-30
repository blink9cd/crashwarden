# Samples

Hand checks of `menubar.py --mode status` that change nothing real and read only
launchd's switch for the app, the shape of the settings `--mode install` writes, and one
waiting list per bar state. `install` and `build` are not sampled: one loads a login
agent and the other needs a signing identity, and both are covered by the suites' fakes
instead. Every path is an invented `/opt/sample` one.

| File | What it is |
| --- | --- |
| `settings.json` | The settings `install` writes; `devicepull` is left out when it is not set up, and `menubar` names this tool's own script, which the app runs to switch itself on and off, and `requirement` is the signed app's designated requirement, an invented ad-hoc one here. See *The settings* in `menubar.md`. |
| `waiting-none.json` | None waiting: the bar shows the mark alone and the menu says None. |
| `waiting-some.json` | Two signatures waiting: the bar shows `2` and the menu lists both. |
| `waiting-overflow.json` | 120 waiting, one listed: the bar shows `99+`. |
| `waiting-unjudged.json` | A format the app does not read: no count, and the gray dot. |
| `expected/status-not-installed.txt` | What `status` prints on a home with no app installed. |
| `expected/status-not-installed.json` | What `status --format json` prints for the same home. |

The app judges a waiting list built more than 26 hours ago stale (the gray dot), so to see
the first three states by eye, copy one to the `waiting_file` the settings name and set its
`built` to the current time first.

Run each status form from the `menubar` folder, the one holding `menubar.py`, with the
virtual environment that the project's `README.md` sets up (its *Install* section)
active, so `python` is its interpreter, as a user who has never installed the app. With
no agent plist, `status` asks launchd only whether the agent is switched off (a read),
writes nothing, and exits 2, "not installed":

```bash
python menubar.py --mode status | diff - samples/expected/status-not-installed.txt && echo same
python menubar.py --mode status --format json | diff - samples/expected/status-not-installed.json && echo same
```

Each `diff` prints nothing and each command prints `same`. The Python suite holds both
files to what `status` prints on a fake home with nothing installed, and `settings.json`
to what `install` writes. The app's own suite (`SamplesTests`) reads `settings.json` and
each waiting list with the app's parsers: each of the first three shows its count within
a day of its `built` time and is stale past it, and `waiting-unjudged.json` is unjudged.
