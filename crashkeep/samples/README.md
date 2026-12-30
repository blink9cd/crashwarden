# crashkeep samples

Six invented crash reports, an inbox holding invented sanitizer output and an invented claim
file, never real ones, and a config that points crashkeep at them, so a run can be checked by
hand without touching the system's report folders or launchd.

| File | What it is | Expected |
| --- | --- | --- |
| `reports/samplecrash-2021-03-04-050607.ips` | a crash: `bug_type` `309` | kept |
| `reports/SampleApp_2021-03-04-050607.hang` | a hang report | kept |
| `reports/sample.dmp` | a minidump, checked only for Crashpad's `SimulateCrash` marker (the file is plain text, so it is kept) | kept |
| `reports/JetsamEvent-2021-03-04-050607.ips` | a memory-pressure record: `bug_type` `298` | skipped |
| `reports/ExcUserFault_samplecrash-2021-03-04-050607.ips` | a simulated fault: `isSimulated` | skipped |
| `reports/samplecrash.cpu_resource.diag` | resource telemetry | skipped |
| `inbox/pngfix.4242` | an AddressSanitizer report as `log_path` writes it: start line and `SUMMARY:` | kept as `pngfix.4242.sanitizer` |
| `inbox/example-tree.sanitizer` | a report a producer named deliberately | kept as it is named |
| `inbox/example-tree.sanitizer.json` | that report's sidecar | kept beside it |
| `inbox/example-run.claim.json` | a claim from an invented producer, `example-tool`: archived as it is, never parsed | kept as it is named |
| `inbox/notes.txt` | a program's own output, with no report start line | skipped |

No sample waits for its `SUMMARY:` line: whether an unfinished report waits or is kept
depends on its modification time, so a checked-out copy would give a different result from
one day to the next.

`config.toml` names `reports` as the one source, `inbox` as the inbox, and `out/archive` as
the archive, and turns `discover_crashpad` off so the run looks for no Crashpad folder;
relative paths in a config resolve against the config's own folder, so the run works from any
directory. Every run also reads the folder added devices use, under the home folder, so the
command names an empty home: without it, a Mac with devices added would copy their real
reports into the sample's archive. Run it from the `crashkeep` folder, the one holding
`crashkeep.py`, with Python 3.12 or later:

```bash
HOME="$PWD/samples/out/home" python crashkeep.py --mode run --config samples/config.toml --state samples/out/state
```

Compare what it prints and writes with [expected.md](expected.md), then run the same
command again: the second run finds everything already kept, as expected.md shows. Delete
the `out` folder it made beside this file afterward; a git clone also ignores it.
