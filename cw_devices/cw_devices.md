# cw_devices

The one folder added devices' crash logs live in, as devicepull and crashkeep both know it.
It is a library, not a command: it has no command line, and nothing in it turns an input
into an output a human could run by hand.

## The folder

`devices_root(home)` is `Library/Application Support/crashwarden/devices/` under the home
folder it is given. Each added device has one subfolder there, holding its crash logs.

| Who | What it does there |
| --- | --- |
| devicepull | Makes the folder, copies each added device's logs into its subfolder, and replaces the marker |
| crashkeep | Watches the folder, and reads each subfolder as a crash source |

Neither command reads the other's config, so this module is the whole of what they agree on.

`ensure_root(home)` makes the folder with mode `0700`, since crash logs are private, and
returns it. A link or a file in its place raises `OSError`: a link could send a device's
logs somewhere else. A folder that already exists with another mode, such as one made as the
parent of a device's folder, is set to `0700`; one that cannot be raises `OSError` too.

## Why the marker exists

launchd reports a change to a watched folder's own entries, never one inside a subfolder. A
new log in a device's subfolder would therefore not wake crashkeep. After a pull that adds
files, devicepull replaces `.last-pull` (`MARKER_NAME`, at `marker_path(home)`) in the
folder itself, and that change is the one launchd sees. Its name starts with a dot, so it is
never taken for a device. This module only names the marker; devicepull writes it, with
mode `0600`.

## Which folders count

`device_folders(home)` returns a `Found`: the device folders in name order, and `problem`,
one line when some could not be read, else `None`. Only real folders count, never a link, a
file or a name starting with a dot.

| The folder | `folders` | `problem` |
| --- | --- | --- |
| Not there yet | empty | `None`: no device has been added |
| A link | empty | says it is a link |
| Cannot be listed | empty | names the error |
| Holds more than the cap | the first ones, up to the cap | counts the rest |

The cap is `MAX_DEVICE_FOLDERS`, far above any real set of devices, so planted folders cannot
grow a run without end.

## How the commands reach it

crashkeep's `ck_libs` and devicepull's `dp_libs` each name `cw_devices` in their library
tables, after `cw_status`, so their bounded searches find this folder next to the commands'
own folders in both layouts.

## Tests

`test_cw_devices.py` builds the folder under a temporary home, never the real one.

```bash
python cw_devices/test_cw_devices.py
```
