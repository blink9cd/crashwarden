# crashwarden Windows tray

The Windows taskbar tray for crashwarden: shows crashwarden's agent health, waiting crash
signatures, unreadable report counts, and the static sweep page (`sweep.html`) from the
`tray.json` written by `crashsieve`, plus a Start at login toggle. This folder holds the
tray's CLI (`tray.py`) and its layout (`layout.json`), delegating publishing, Task
Scheduler registration, Start-menu AUMID shortcut registration, status reporting, and
login-task switching to [tray_kit](../tray_kit/tray_kit.md). crashsieve is
documented in [crashsieve.md](../crashsieve/crashsieve.md).

## Usage

Run with the project Python interpreter from any directory:

```bash
python projects/crashwarden/tray/tray.py --mode install
python projects/crashwarden/tray/tray.py --mode status
python projects/crashwarden/tray/tray.py --mode status --json
python projects/crashwarden/tray/tray.py --mode disable
python projects/crashwarden/tray/tray.py --mode enable
python projects/crashwarden/tray/tray.py --mode check-now
python projects/crashwarden/tray/tray.py --mode triage-action --request req.json
python projects/crashwarden/tray/tray.py --mode uninstall
```

| Option | Meaning |
| --- | --- |
| `--mode` | Required: `install`, `uninstall`, `status`, `enable`, `disable`, `check-now`, or `triage-action`. |
| `--state` | For `--mode install`, `--mode check-now`, or `--mode triage-action`: crashwarden state directory containing `tray.json` and `sweep.html` (absolute or starting with `$HOME`). When omitted, defaults to `$XDG_STATE_HOME/crashwarden` (when `XDG_STATE_HOME` is set and absolute) or `$HOME/.local/state/crashwarden`. |
| `--request` | For `--mode triage-action`: required path to the JSON bridge request file. |
| `--json` | For `--mode status`: emit one-line ASCII `status_report` JSON. |

Passing `--state` with a mode other than `install`, `check-now`, or `triage-action`,
`--request` with a mode other than `triage-action`, `--mode triage-action` without
`--request`, or `--json` with a mode other than `status`, prints one `ERROR:` line to
stderr and exits `2`.

| Mode | Behavior | Exit codes |
| --- | --- | --- |
| `install` | Validates settings and preflight checks, atomically writes `page-app.json` under the tray data directory, publishes `Crashwarden.exe` via `dotnet publish`, stops any running copy, swaps the install directory, writes `settings.json` atomically, registers the Start-menu `.lnk` AUMID shortcut, registers and starts the `local.crashwarden.tray` login task, and polls until confirmed running. | `0` running, `1` installed but not confirmed running, `2` refusal or failure |
| `uninstall` | Stops a running copy if needed and removes the Task Scheduler task and Start-menu shortcut while keeping the data folder. | `0` done, `2` failure |
| `status` | Runs `tray_kit.check_tray` and prints a `status_report` table or `--json` object. | `0` healthy or off, `1` needs attention, `2` cannot judge (including absent) |
| `enable` | Enables the login task and starts it if not already running. | `0` switched, `2` could not switch |
| `disable` | Disables the login task without stopping a running tray process. | `0` switched, `2` could not switch |
| `check-now` | Runs `crashkeep --mode run` then `crashsieve --mode page --state <state>` (running `crashsieve` even when `crashkeep` exits non-zero so `sweep.html` and `tray.json` refresh). Invoked by the tray's "Check for new crashes now" action. | `0` both succeeded, `2` either step failed or timed out |
| `triage-action` | Reads the JSON bridge request at `--request` and delegates to `cw_triage_win.run_triage_request`, printing one compact schema-1 JSON reply to stdout. Invoked by the interactive "Open triage…" PageApp window. | `0` JSON reply emitted, `2` missing request file or invalid options |

## Layout (`layout.json`)

| Key | Value |
| --- | --- |
| `version` | `0.5.1` |
| `display_name` | `Crashwarden` |
| `job_name` | `local.crashwarden.tray` |
| `exe_name` | `Crashwarden.exe` |
| `data_dir` | `crashwarden/tray` (under `%LOCALAPPDATA%`) |
| `install_dir` | `crashwarden/tray-app` (under `%LOCALAPPDATA%`) |

## Generated `settings.json`

`--mode install` writes format-1 `settings.json` to `%LOCALAPPDATA%\crashwarden\tray\settings.json`
matching [tray_contract.md](../tray_kit/tray_contract.md):

| Key | Value |
| --- | --- |
| `format` | `1` |
| `display_name` | `Crashwarden` |
| `version` | `0.5.1` |
| `python` | the Python interpreter that ran `--mode install` |
| `command` | resolved path to `tray.py` |
| `tray_file` | `<state>/tray.json` |
| `attention_key` | `attention` |
| `stale_after_minutes` | `1500` |
| `pages` | `Open status page` (`<state>/sweep.html`) |
| `actions` | `Open triage…` (`page_app` pointing at `%LOCALAPPDATA%\crashwarden\tray\page-app.json` and `menubar/web`), followed by `Check for new crashes now` (`command` invoking `tray.py --mode check-now --state <state>`, timeout `300`, busy label `Checking…`) |
| `login_job` | `local.crashwarden.tray` |
| `icon_small` | resolved path to `menubar/icon/app-icon-small.svg` |
| `icon_large` | resolved path to `menubar/icon/app-icon.svg` |

## Generated `page-app.json`

`--mode install` also atomically writes `%LOCALAPPDATA%\crashwarden\tray\page-app.json`
for `TrayKit.Core.PageAppSettingsReader` with slug `crashwarden`, display name
`Crashwarden Triage`, `open_file_extensions: [".html"]`, and one entry per allowlisted
triage action invoking `tray.py --mode triage-action --state <state> --request {request}`
with `cancelable: false` and a per-action timeout of `budget + 10` seconds.

## Prerequisites and run order

- Windows 10 or 11, Python 3.12 or later, `.NET 10 SDK` (`dotnet`) for `--mode install`,
  and `LOCALAPPDATA` and `APPDATA` set in the environment.
- Install crashsieve's alert agent first so it writes `tray.json` and `sweep.html` into
  the state folder (for example `C:\Example\crashwarden-state`), then run
  `tray.py --mode install` with the interpreter the tray should invoke for `--mode enable`
  and `--mode disable`.
