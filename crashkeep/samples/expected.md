# Expected result of the sample run

The first run prints, and exits `0`:

```text
crashkeep: 7 new, 0 already kept, 4 skipped, 0 pruned, 0 failed
```

It writes seven copies in `out/archive/YYYY-MM` beside this file, where `YYYY-MM` is
the month of each report's modification time. That is the month the files were checked out
or last touched, so it varies from one checkout to another:

- `samplecrash-2021-03-04-050607.ips`
- `SampleApp_2021-03-04-050607.hang`
- `sample.dmp`
- `pngfix.4242.sanitizer`, the inbox's `pngfix.4242` under the sanitizer suffix
- `example-tree.sanitizer`
- `example-tree.sanitizer.json`, in the same month folder as its report
- `example-run.claim.json`, the inbox's claim, as it is

Each copy is byte-for-byte the same as its source, with mode `0600`. The run also writes
`last.json`, `presence.json`, and `run.lock` in the `out/state` folder.

A second run copies nothing, prints this, and exits `0`:

```text
crashkeep: 0 new, 7 already kept, 4 skipped, 0 pruned, 0 failed
```

The four skipped files are never copied: a memory-pressure record, a simulated fault, and
resource telemetry are not crashes, and the inbox's `notes.txt` holds no sanitizer report.
Nothing is removed from `reports` or `inbox`.
