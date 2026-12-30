# devicepull samples

`copy/` is a nested crash-log copy as devicectl leaves it, with subfolders, made of five
invented reports, never real ones. Flattening it by hand checks the part of a run that
touches this Mac's files, without a device, devicectl, idevicecrashreport, or launchd.

| File | What it is |
| --- | --- |
| `copy/samplecrash-2021-03-04-050607.ips` | a report at the top of the copy |
| `copy/Retired/samplecrash-2021-03-04-050607.ips` | a different report with the same name, in a subfolder |
| `copy/Retired/sampleother-2021-03-01-010203.ips` | a report in a subfolder |
| `copy/Retired/samplesynced-2021-03-05-060708.ips.synced` | a report named as iOS names one a computer has synced |
| `copy/Panics/panic-full-2021-03-02-020304.ips` | a panic report two levels down |

Run it from the `devicepull` folder, the one holding `devicepull.py`, with Python 3.12 or
later. It calls the same flatten a run uses, into a fresh `out/dest` folder beside this file:

```bash
mkdir -p samples/out/dest
python -c 'import sys; from pathlib import Path; sys.path.insert(0, "src"); import dp_flatten; print(dp_flatten.flatten_tree(Path("samples/copy"), Path("samples/out/dest")))'
```

Compare what it prints and writes with [expected.md](expected.md), run the same command again
to see that a second flatten adds nothing, then delete the `out` folder; a git clone also
ignores it.

## Switching a device in place: `set-device/`

`set-device/before.toml` is an invented config with two placeholder devices, a comment on
one `id` line and an `enabled = true` line on the other. `set-device/after.toml` is the same
file after switching both off: the first gains `enabled = false` right after its `id` line,
the second's existing line is rewritten, and every comment and blank line stays. From the
`devicepull` folder, on a copy, so the sample itself is never edited:

```bash
mkdir -p samples/out
cp samples/set-device/before.toml samples/out/devicepull.toml
python devicepull.py --mode set-device --config samples/out/devicepull.toml --state samples/out/state --id sample-tv --enabled false
python devicepull.py --mode set-device --config samples/out/devicepull.toml --state samples/out/state --id sample-phone --enabled false
diff samples/set-device/after.toml samples/out/devicepull.toml
```

The two switches print `sample-tv: off` and `sample-phone: off`, `diff` prints nothing, and
the copy is mode `0600`. An id the config does not hold, `--id sample-watch`, prints
`set-device: no device has id sample-watch` on standard output and
`devicepull: no device has id sample-watch` on standard error, exits `2`, and leaves the
file as it was. Delete the `out` folder afterward; a git clone also ignores it.
