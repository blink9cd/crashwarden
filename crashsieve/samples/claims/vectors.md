# Claim test vectors, format 1

The test vectors for the claim contract, "Claims" in [`../../crashsieve.md`](../../crashsieve.md).
A tool that writes claims can check its output against `good.claim.json`'s shape without
importing crashsieve, and every reader of the contract must give each claim below the
outcome its row states. Every name, pid, and time here is invented.

## The report

Each claim that parses is matched against one crash report holding these three fields,
written as a row holds them (the capture time in the `.ips` capture format):

| Field | Value |
| --- | --- |
| `process` | `lab_sample` |
| `pid` | `4242` |
| `time` | `2021-03-04 05:06:07.0000 +0000` |

## The claims

Each row is a file in this folder; a test fails when a file has no row or a row no file.
The outcome is `matches`, `no match`, or `refused:` and the exact refusal in a code span.

| Claim | Outcome |
| --- | --- |
| `good.claim.json` | matches |
| `pid-reused.claim.json` | no match |
| `bad-offset.claim.json` | refused: `` `started` must be an ISO 8601 time with an offset `` |
| `in-grace.claim.json` | matches |
| `past-grace.claim.json` | no match |
| `at-grace.claim.json` | matches |
| `early.claim.json` | no match |

- `good`: the pid, the process, and the capture time inside `started` to `ended` all match.
- `pid-reused`: the same pid and times for another process, as when the system reuses a
  pid. A claim never matches on its pid alone.
- `bad-offset`: `started` names no UTC offset, so the whole claim is refused.
- `in-grace`: the report was written 37 seconds after `ended`, inside the 60-second grace.
- `past-grace`: the report was written 61 seconds after `ended`, past the grace.
- `at-grace`: the report was written exactly 60 seconds after `ended`; the grace is
  inclusive, so it matches.
- `early`: the report was written one second before `started`. The grace runs only after
  `ended`, so it does not match.
