# Expected sample output

## The sweep

The command exits 0 and prints the table below.

```text
5 report(s), 4 signature(s): 3 new, 1 known
wild: 3 report(s), 3 signature(s)
NEW    9b2f0baf9931  Large unknown  samplecrash  EXC_BAD_ACCESS/SIGTRAP  1 report(s)  top: libsample.dylib:sample_alloc
    2021-03-04 05:08:00.0000 +0000  samples/reports/samplecrash-2021-03-04-050800.ips
NEW    7dbef4a5a244  Medium write  othertool  EXC_BAD_ACCESS/SIGSEGV  1 report(s)  top: libsample.dylib:sample_free
    2021-03-04 09:00:00.0000 +0000  samples/reports/othertool-2021-03-04-090000.ips
NEW    95ccb7f782d4  Small unknown  SampleApp  hang/  1 report(s)  top: ?
    2021-03-04 05:06:07.123 +0000  samples/reports/SampleApp_2021-03-04-050607_samplehost.hang
KNOWN  6af7910a9b63  sample-tool-overflow (fixed-upstream)  2 report(s)
BURST  3ce0a0ce8732  samplecrash  2021-03-04 05:06:07.0000 +0000 to 2021-03-04 05:08:00.0000 +0000  3 report(s), 2 signature(s)  possible memory corruption
UNREADABLE  samples/reports/broken.ips: not a crash report: a header line and no body
```

What to check in it:

- The hang report, `othertool` and the `SIGTRAP` report are new; the first signature is
  known, so it is one `KNOWN` line naming the store's entry and verdict, without its files.
- The three `samplecrash` reports share build A and fall within the 10-minute window, so they
  are one burst; it spans two signatures, so it is flagged as possible memory corruption.
- `othertool` is alone in its build, and the hang report has no build, so neither is in a
  burst.
- New signatures are listed worst first, by size and then access. The `SIGTRAP` report's
  abort message says the heap is corrupt, so it is `Large`, and it carries no syndrome, so
  its access is `unknown`; it is listed first. `othertool`'s syndrome is a data-abort
  write, so it reads `Medium write` and is listed next; the hang is `Small unknown`.
- `broken.ips` is listed last, as unreadable.
- The hang report's process is `SampleApp` and its time is the `Date/Time` in its header;
  the `samplehost` suffix of its file name is in neither.

## One signature in full

The `--signature 95ccb7f782d4` command exits 0 and prints the hang report's every field. The
signal, frames and build it lacks are left out rather than printed blank, and the parent's
process ID, `[1]`, is dropped. A hang is never classified, so its access is `unknown`.

```text
SIGNATURE  95ccb7f782d4  SampleApp  1 report(s)  NEW

    file         samples/reports/SampleApp_2021-03-04-050607_samplehost.hang
    time         2021-03-04 05:06:07.123 +0000
    process      SampleApp
    path         /Applications/SampleApp.app/Contents/MacOS/SampleApp
    parent       launchd
    exception    hang
    access       unknown
```

## Three minidumps

The minidump sweep exits 0 and prints the table below. The time is the invented dumps'
header time stamp, in UTC.

```text
2 report(s), 2 signature(s): 2 new, 0 known
SIMULATED  Sample  2025-11-23 12:13:20.000000 +0000  samples/out-dumps/simulated.dmp
NEW    f4d42dce336c  Medium read  sample.exe  ACCESS_VIOLATION/  1 report(s)  top: KERNELBASE.dll:+0x1234
    many bugs can share this location; may group more than one bug
    2025-11-23 12:13:20.000000 +0000  samples/out-dumps/windows.dmp
NEW    17d38cee0669  Medium unknown  Sample  EXC_BAD_ACCESS/  1 report(s)  top: Sample:+0x4010
    2025-11-23 12:13:20.000000 +0000  samples/out-dumps/sample.dmp
```

What to check in it:

- The simulated dump is listed apart, after the summary line, and is not counted: two
  reports, two signatures.
- The Windows dump's process is a file name, its access is the exception's, and the line
  under it says its location is only the library that raised the exception.
- The macOS dump's process is `Sample`, the main executable's base name, and its one frame is
  the program counter's offset into `Sample`, `+0x4010`; it has no signal, so nothing
  follows the `/`.

## One sanitizer report in full

The `sidecar-program.sanitizer` command exits 0 and prints the row below. The program,
`tiffread`, and the time come from the sidecar, and the signature is the one
`sanitizer/vectors.md` gives the case.

```text
SIGNATURE  a27fdd1f5f79  tiffread  1 report(s)  NEW

    file         samples/sanitizer/sidecar-program.sanitizer
    time         2021-03-04 05:06:07.000000 +0000
    process      tiffread
    exception    heap-buffer-overflow
    termination  AddressSanitizer
    build        b-0001
    producer     samplefuzz
    target       tiff_directory
    link         ~/records/f-0001
    frame 0      read_strip
    frame 1      read_directory
    frame 2      LLVMFuzzerTestOneInput
```

What to check in it:

- The kind is the `SUMMARY:` line's, and the tool is the termination.
- The fourth frame, libFuzzer's own `fuzzer::Fuzzer::ExecuteCallback`, is cut: the stack
  ends at `LLVMFuzzerTestOneInput`.
- The sidecar's unknown `note` key is ignored.

## The ledger

The command exits 0 and prints `crashsieve: wrote 1 entry into` and the ledger's path. In
`out-ledger.md`, the text between the two marker lines becomes the block below; every other
line is unchanged.

```markdown

### Already fixed upstream

| Signature | First seen | Verdict |
| --- | --- | --- |
| samplecrash overflows a sample buffer | 2021-03-05 | an invented heap overflow, fixed in a later invented release ([reference](https://example.com/samplecrash/issues/1)) |

```

## One signature and a sourcewarden lead

The `--config samples/leads-config.toml --signature 7dbef4a5a244` command exits 0. Its
second line names the believed lead in `sample_unref`, the `othertool` report's frame 1; the
waiting lead in `sample_parse` matches no frame and is not named. The report's block follows
as usual:

```text
SIGNATURE  7dbef4a5a244  othertool  1 report(s)  NEW
MAY MATCH  sourcewarden lead 0123456789abcdef in sample_unref; if it is the same bug, run: sourcewarden.py --mode confirm --lead 0123456789abcdef --crash-id 7dbef4a5a244

    file         samples/reports/othertool-2021-03-04-090000.ips
```

## The session check

The command exits 0 and prints one line:

```text
crashsieve: 3 unrecorded signatures: SampleApp (95ccb7f782d4), othertool (7dbef4a5a244), samplecrash (9b2f0baf9931)
```

The known signature, `6af7910a9b63`, is not named; the burst is not a signature, so it is not
named either. No open lead is named, since the sample store has none.

## The alert run

The first run exits 0, shows one notification titled `crashsieve`, and prints:

```text
crashsieve: announced 4 finding(s): New alert record: everything new is listed once. new: SampleApp hang (95ccb7f782d4); new: othertool EXC_BAD_ACCESS (7dbef4a5a244); new: samplecrash EXC_BAD_ACCESS (9b2f0baf9931); and 1 more. Look: crashsieve.py --mode sweep
```

The fourth finding is the burst `3ce0a0ce8732`. The text names no file and no folder. The
second run exits 0, shows nothing, and prints `crashsieve: nothing new to announce`.
