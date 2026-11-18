# Expected result of the sample run

The first run prints, and exits `0`:

```text
crashkeep: 2 new, 0 already kept, 3 skipped, 0 failed
```

It writes two copies in out/archive/YYYY-MM beside this file, where YYYY-MM is
the month of each report's modification time. That is the month the files were checked out
or last touched, so it varies from one checkout to another:

- `samplecrash-2021-03-04-050607.ips`
- `SampleApp_2021-03-04-050607.hang`

Each copy is byte-for-byte the same as its report, with mode `0600`. The run also writes
`last.json` and `run.lock` in the out/state folder.

A second run copies nothing, prints this, and exits `0`:

```text
crashkeep: 0 new, 2 already kept, 3 skipped, 0 failed
```

The three skipped reports are never copied: a memory-pressure record, a simulated fault and
resource telemetry are not crashes.
