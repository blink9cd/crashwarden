# crashsieve samples

Invented inputs for checking crashsieve by hand. Every report in `reports/` was generated
from the test suite's invented fixtures (`tests/_cs_fixtures.py`), and the sanitizer reports
were written by hand (below); none is a real crash report.

| File | What it is |
| --- | --- |
| `reports/samplecrash-2021-03-04-050607.ips` | `samplecrash`, build A, the default frames |
| `reports/samplecrash-2021-03-04-050700.ips` | The same signature, 53 seconds later |
| `reports/samplecrash-2021-03-04-050800.ips` | Build A again, `SIGTRAP` in `sample_alloc`, with an abort message: a second signature 60 seconds later, so the burst is flagged |
| `reports/othertool-2021-03-04-090000.ips` | `othertool`, build B: a third signature, alone; its triggered thread's syndrome is an invented data-abort write, so its access is `write` |
| `reports/broken.ips` | The text `not a report`: listed as unreadable |
| `reports/SampleApp_2021-03-04-050607_samplehost.hang` | An invented hang report: its header names the process, path, parent and time, and the host name in its file name appears in no field but `file` |
| `signatures.toml` | A store with one entry, `sample-tool-overflow`, covering the first signature |
| `ledger.md` | A ledger whose generated block has not been written yet |
| `expected.md` | What the commands below print and write |
| `buckets.toml` | An example bucket-rules file ("Buckets" in `../crashsieve.md`); every name in it is made up |
| `sourcewarden-leads.json` | An invented sourcewarden leads file: one believed lead in `sample_unref`, which the `othertool` report's frames hold, and one waiting lead no report matches ("Sourcewarden leads" in `../crashsieve.md`) |
| `leads-config.toml` | A config naming only `sourcewarden-leads.json` |
| `claims/` | The claim contract's vectors: claim files, and `vectors.md` stating what each must give ("Claims" in `../crashsieve.md`) |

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

With a config naming a sourcewarden leads file, the same view of the `othertool` signature
names the lead it may match and the command that would confirm it, which crashsieve never runs:

```bash
python crashsieve.py --mode sweep --path samples/reports --store samples/signatures.toml --config samples/leads-config.toml --signature 7dbef4a5a244
```

The ledger command rewrites a copy of the sample ledger, so the shipped one stays as it is
(delete the `out-*` copies afterward, as below; a git clone also ignores them):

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
nothing new. Its record goes into `out-state/`, deleted with the rest below:

```bash
python crashsieve.py --mode alert --path samples/reports --store samples/signatures.toml --state samples/out-state
```

The one committed minidump is the sweep page's simulated sample (below). To check a sweep of
dumps, write three from the test suite's invented layout (`tests/_cs_dump_fixtures.py`) into
an `out-dumps` folder, one a real crash, one simulated, and one a Windows crash raised through a
system library, and sweep them:

```bash
mkdir -p samples/out-dumps
python -c "import sys; sys.path[:0]=['src','tests']; from _cs_dump_fixtures import RAISED_PC, dump_bytes, windows_dump; from cs_minidump import SIMULATED_CODE; open(sys.argv[1],'wb').write(dump_bytes()); open(sys.argv[2],'wb').write(dump_bytes(code=SIMULATED_CODE)); open(sys.argv[3],'wb').write(windows_dump(pc=RAISED_PC))" samples/out-dumps/sample.dmp samples/out-dumps/simulated.dmp samples/out-dumps/windows.dmp
python crashsieve.py --mode sweep --path samples/out-dumps
```

Compare the output with `expected.md`, then delete `out-ledger.md`, the `out-state` folder,
and the `out-dumps` folder; a git clone also ignores them.

## Sanitizer reports

`sanitizer/` holds the test vectors for the sanitizer report contract,
[`../sanitizer-reports.md`](../sanitizer-reports.md): invented AddressSanitizer,
UndefinedBehaviorSanitizer and libFuzzer reports, a few with sidecars, and `vectors.md`, which
states each one's expected program, kind, frames and signature, or the reason it is refused.
Any implementation of the rule must agree with every row there.

crashsieve reads one of them, with its sidecar, as a row; the detail view shows every field
the row holds, the sidecar's `producer`, `target`, and `link` among them:

```bash
python crashsieve.py --mode sweep --path samples/sanitizer/sidecar-program.sanitizer --signature a27fdd1f5f79
```

## The sweep page

`page/` holds the sweep page's invented inputs and the golden pages rendered from them.
Every name, path and build in it is made up, under `/opt/sample`.

| File | What it is |
| --- | --- |
| `page/reports/` | Reports covering every group: two `samplecrash` signatures from one build two minutes apart (a suspect burst, launched by `sampleterm`, one with a fault address and one with an abort message), four `samplelead` reports (an open lead grown past its mark), one report for each other verdict and three each for `sampleours` and `sampleignored`, two more `sampleours` signatures (a SIGKILL on iOS and a self-signal), a hang report, `broken.ips` (unreadable), a process name past the 256-character cap, one holding `<`, `"` and U+202E, the last written as a JSON escape so the file stays ASCII, and `Sample-2021-03-04-130000.dmp`, a simulated minidump of the invented `/Applications/Sample.app`, written by `tests/_cs_dump_fixtures.py`'s `dump_bytes` with `cs_minidump.SIMULATED_CODE` (the Simulated group). Most are on macOS, the `sampleignored` reports and one `sampleours` on iOS, and the hostile one states no OS; between them they cover every size, a sanitizer and a heap-corruption message |
| `page/signatures.toml` | One entry per verdict, the `ours` one covering three signatures on two OSes; the `filed` and `fixed-upstream` entries link over https, the `candidate` one through a `file:` link, which the page shows as text |
| `page/alerts.json` | An alert record holding only the `samplelead` lead's mark, at 2 reports |
| `page/expected/all-groups.html` | The page for those inputs, with a health row of each verdict |
| `page/expected/empty.html` | The page for no reports, with devicepull `not installed` |
| `page/expected/capped.html` | The same inputs with two reports per signature, and a byte cap that drops Simulated's dumps and Ignored's and Ours' report details (their stacks and signature lists) |
| `page/expected/waiting.json` | The waiting list for the all-groups inputs, built from the same model and build time as `all-groups.html` |

`tests/test_cs_page_golden.py` renders each case with a fixed build time
(`2021-03-06 07:08 +0000`), the relative archive `samples/page/reports`, and fixed health
rows, and compares it with its golden byte for byte. After a deliberate change to the page,
regenerate the goldens by hand with `CRASHSIEVE_REGOLD=1` set, then read each one before
committing it:

```bash
CRASHSIEVE_REGOLD=1 python -m unittest test_crashsieve
```

To see the page for the sample inputs, write it to a file outside any git work tree (`page`
refuses a target inside one) and open it in a browser. Its file paths are absolute, and its
build time is now, so it differs from the golden there. So do its health rows: crashkeep's
and devicepull's ask this machine's agents, while the "crashsieve alerts" row reads the
sample's own `--state samples/page`, an invented `alerts.json` whose `finished` is empty, so
it reads "Needs a look" whatever this machine has installed. `page`
also writes `waiting.json` beside the page file, so the chosen folder must not hold an
unrelated `waiting.json` (one is refused, at exit 2):

```bash
python crashsieve.py --mode page --path samples/page/reports --store samples/page/signatures.toml --state samples/page --to "<page-file>"
```

The goldens are the only pages a browser test or Lighthouse is ever pointed at: a real
sweep page holds unscrubbed report data.
