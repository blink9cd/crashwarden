# Expected result of the sample flatten

The first run prints:

```text
FlattenResult(added=5, present=0, skipped=0, failures=())
```

It writes five files, flat, in `out/dest`, each mode `0600` and with its source's
modification time:

- `panic-full-2021-03-02-020304.ips`
- `samplecrash-2021-03-04-050607.ips`, the copy from the top of `copy/`, which the walk
  reaches first
- `samplecrash-2021-03-04-050607.1.ips`, the different report of the same name from
  `copy/Retired/`, kept beside the first under a numeric suffix rather than over it
- `sampleother-2021-03-01-010203.ips`
- `samplesynced-2021-03-05-060708.ips`, from `samplesynced-2021-03-05-060708.ips.synced`,
  its `.synced` suffix stripped so crashkeep sees an `.ips` report

A second run writes nothing and prints:

```text
FlattenResult(added=0, present=5, skipped=0, failures=())
```

Every file is already there with the same bytes, under its own name or its suffixed one.
