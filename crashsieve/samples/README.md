# crashsieve samples

Invented inputs for checking crashsieve by hand. Every report here was generated from the
test suite's invented fixtures (`tests/_cs_fixtures.py`); none is a real crash report.

| File | What it is |
| --- | --- |
| `reports/samplecrash-2021-03-04-050607.ips` | `samplecrash`, build A, the default frames |
| `reports/samplecrash-2021-03-04-050700.ips` | The same signature, 53 seconds later |
| `reports/samplecrash-2021-03-04-050800.ips` | Build A again, `SIGTRAP` in `sample_alloc`, with an abort message: a second signature 60 seconds later, so the burst is flagged |
| `reports/othertool-2021-03-04-090000.ips` | `othertool`, build B: a third signature, alone |
| `reports/broken.ips` | The text `not a report`: listed as unreadable |
| `reports/SampleApp_2021-03-04-050607_samplehost.hang` | An invented hang report: its header names the process, path, parent and time, and the host name in its file name appears in no field but `file` |
| `signatures.toml` | A store with one entry, `sample-tool-overflow`, covering the first signature |
| `ledger.md` | A ledger whose generated block has not been written yet |
| `expected.md` | What the commands below print and write |

Run every command from the `crashsieve` folder, the one holding `crashsieve.py`, with Python
3.12 or later. The sweep prints a table:

```bash
python crashsieve.py --mode sweep --path samples/reports --store samples/signatures.toml
```

The same sweep narrowed to one signature shows every field of each of its reports, here the
hang report's:

```bash
python crashsieve.py --mode sweep --path samples/reports --store samples/signatures.toml --signature 95ccb7f782d4
```

The ledger command rewrites a copy of the sample ledger, so the committed one stays as it is
(`out-*` files are ignored):

```bash
cp samples/ledger.md samples/out-ledger.md
python crashsieve.py --mode ledger --store samples/signatures.toml --ledger samples/out-ledger.md
```

The session check names every signature the sample store does not know:

```bash
python crashsieve.py --mode session-check --path samples/reports --store samples/signatures.toml --state samples/out-state
```

The alert run is optional: it posts one real macOS notification, so skip it if you do not
want one. It also prints the notification's text; run it twice, and the second run has
nothing new. Its record goes into `out-state/`, which is ignored:

```bash
python crashsieve.py --mode alert --path samples/reports --store samples/signatures.toml --state samples/out-state
```

Compare the output with `expected.md`, then delete `out-ledger.md` and the `out-state` folder.
