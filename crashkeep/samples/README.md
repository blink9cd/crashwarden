# crashkeep samples

Five invented crash reports, never real ones, and a config that points crashkeep at them, so
a run can be checked by hand without touching the system's report folders or launchd.

| File | What it is | Expected |
| --- | --- | --- |
| `reports/samplecrash-2021-03-04-050607.ips` | a crash: `bug_type` `309` | kept |
| `reports/SampleApp_2021-03-04-050607.hang` | a hang report | kept |
| `reports/JetsamEvent-2021-03-04-050607.ips` | a memory-pressure record: `bug_type` `298` | skipped |
| `reports/ExcUserFault_samplecrash-2021-03-04-050607.ips` | a simulated fault: `isSimulated` | skipped |
| `reports/samplecrash.cpu_resource.diag` | resource telemetry | skipped |

`config.toml` names `reports` as the one source and `out/archive` as the archive; relative
paths in a config resolve against the config's own folder, so the run works from any
directory. Run it from the `crashkeep` folder, the one holding `crashkeep.py`, with Python 3.12
or later:

```bash
python crashkeep.py --mode run --config samples/config.toml --state samples/out/state
```

Compare what it prints and writes with [expected.md](expected.md), then delete the `out`
folder it made beside this file; git ignores it.
