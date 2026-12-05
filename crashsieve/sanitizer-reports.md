# Sanitizer reports: the format crashsieve reads and the rule it signs by

**Rule version: 3.**

crashsieve keeps and signs the text reports that AddressSanitizer, UndefinedBehaviorSanitizer,
LeakSanitizer and libFuzzer print, from any program and any producer. This document is the
whole contract between such a producer and crashsieve: the report format, the optional
sidecar, the signing rule, and every refusal. It is written to be implemented in any
language, so a producer can compute the signature its report will get without running
crashsieve. The test vectors are in [`samples/sanitizer/vectors.md`](samples/sanitizer/vectors.md):
every implementation must agree with every row there.

Any change to anything below that moves a signature, or turns an accepted report into a
refused one, is a new rule version, listed under [Versions](#versions).

## Files

| File | What it is |
| --- | --- |
| `<name>.sanitizer` | One report, as the sanitizer or fuzzer printed it |
| `<name>.sanitizer.json` | Its optional sidecar: the report's file name with `.json` added |

`<name>` is free; it supplies the program when no sidecar names one (see
[The program](#the-program)). A sidecar is always read through its report and is never a
report itself.

**Never end a report's name in `.claim`.** Its sidecar would then end in `.claim.json`,
which is a claim file's name (crashsieve.md, *Claims*): crashkeep would take the sidecar
for a claim and never keep it with its report, and a sweep with bucket rules would read it
as a claim and list it as refused. A report named `<name>.sanitizer`, whose sidecar ends in
`.sanitizer.json`, can never collide.

## Text

1. A report file over 4 MiB (4,194,304 bytes) is refused.
2. A report of more than 65,536 lines is refused. The lines are those step 4 makes, so the
   text after the last `\n` is a line even when it is empty: 65,535 `\n` bytes make 65,536
   lines, and one more refuses the report. The count is of `\n` bytes, taken before the
   UTF-8 check, so an implementation can refuse such a report without splitting it.
3. The file must be strict UTF-8 (RFC 3629): an invalid byte sequence, an overlong form or an
   encoded surrogate refuses the report.
4. The text is split into lines on `\n` (U+000A). One trailing `\r` (U+000D), when present,
   is dropped from each line; a second one stays.
5. A line longer than 4,096 bytes, measured in UTF-8 bytes after its `\r` is dropped, refuses
   the report. Every line counts, including those before the report's start.

Every pattern in this document is matched with ASCII classes: `\s` is one of space, tab,
`\n`, `\r`, vertical tab and form feed; `\d` is an ASCII digit `0` to `9`; `\w` is an ASCII
letter, an ASCII digit, or `_`. No other character is whitespace: U+00A0, U+0085, U+2028 and
the rest are ordinary characters. `.` matches any one character, `\r`, U+0085 and U+2028
included (a line holds no `\n`), so a JavaScript implementation needs the `s` flag; `^` is
the start of the line and `$` its end only, never a position before a final `\r` or a line
terminator inside it. A pattern not anchored with `^` may match anywhere in a line.
"Trimmed" means leading and trailing `\s` characters removed, and no others.

## Where the report starts

The start line is the first line containing a match of either

```text
ERROR: (\w+Sanitizer|libFuzzer):
runtime error:
```

Everything before the start line is ignored: it is the program's own output, and a line in
it that looks like a frame or a `SUMMARY:` line counts for nothing. libFuzzer's own reports (a
timeout, an out-of-memory, a deadly signal) start this way too, and are reports like a
sanitizer's. No start line refuses the report.

## The kind

The kind comes from the first line after the start line that matches

```text
^SUMMARY: ([^ ]+): ([^ ]+)
```

The first group is the tool (`AddressSanitizer`, `UndefinedBehaviorSanitizer`,
`LeakSanitizer`, `libFuzzer`, or any other name), which is shown and never signed. The second
group is the kind: the run of characters after the colon and space that follow the tool, up
to the next space (U+0020) or the line's end. So `SUMMARY: libFuzzer: deadly signal` has the
kind `deadly`, a tab after the kind is part of it (only a space ends the kind), and
`SUMMARY: AddressSanitizer:` with nothing after it is not a match. No matching line refuses
the report.

## The frames

A frame line is a line matching

```text
^\s*#(\d+)\s+0x[0-9a-fA-F]+\s+(in\s+)?(.*)$
```

The stack is read from the lines after the start line, in order. Lines that are not frame
lines are skipped. The first frame line opens the stack; each later frame line is added to
it, until a frame line whose number (the first group, read as a decimal integer, so `#00`
is zero too) is zero: that line and everything after it are not part of the stack. So a
second stack, such as AddressSanitizer's allocation stack, which starts again at `#0`, ends
the first. A stack of
more than 256 frame lines refuses the report; frame lines after the stack ends do not count.
A report with no frame line has an empty stack, which is valid.

### Normalizing a frame

Each frame's text is the third group of its frame line, trimmed: trailing whitespace on a
frame line, or a second `\r` left at its end, is removed before anything else. That trimmed
text is normalized in this order:

1. **The module.** When the text ends with a match of `\s*\(([^()]+)\+0x[0-9a-fA-F]+\)$`,
   that match is removed and its first group remembered as the module. For
   `read_rows+0x40 (/<build>/lib/libsample.1.dylib:arm64+0x8b00)`, the module is
   `/<build>/lib/libsample.1.dylib:arm64` and `read_rows+0x40` is left.
2. **The source location.** When what is left ends with a match of `\s+\S+:\d+(:\d+)?$`
   (whitespace, then `<file>:<line>` or `<file>:<line>:<column>`), that match is removed.
3. **The offset.** When what is left ends with a match of `\+0x[0-9a-fA-F]+$`, that match is
   removed.
4. **The frame.** What is left, trimmed, is the frame, unless it is empty (an unsymbolized
   frame). Then the frame is the remembered module's base name, cut at its first `:`; with no
   module, it is the trimmed text step 1 started from, its base name cut the same way. A base
   name is everything after the last `/`, or the whole text when it holds no `/`.

Each step is applied at most once. A module needs at least one character, so `(+0x10)` is
not one: it stays in the frame. Argument lists stay part of the frame: a C++ frame
`sample::Reader::parse(char const*, unsigned long) /<build>/src/reader.cc:12:3` normalizes to
`sample::Reader::parse(char const*, unsigned long)`, and the unsymbolized
`(/<build>/bin/sampletool:arm64+0x100003f2c)` to `sampletool`.

### Cutting the stack down

The normalized frames are then cut, in this order:

1. **Runtime and abort frames.** Frames at the top of the stack that are runtime frames or
   abort frames are dropped, up to the first frame that is neither; a matching frame below
   that one is kept. The two kinds are dropped in one pass, not one after the other: the
   abort machinery sits below the runtime frames, and `_sigtramp` may sit among the abort
   frames, so `pthread_kill`, `_sigtramp`, `abort`, `__asan_report`, `f` keeps only `f`.

   A **runtime frame** starts with one of these prefixes (case-sensitive):

   | Prefix |
   | --- |
   | `__sanitizer` |
   | `__asan` |
   | `__ubsan` |
   | `__lsan` |
   | `__interceptor` |
   | `___interceptor_` |
   | `wrap_` |
   | `fuzzer::` |
   | `_sigtramp` |

   An **abort frame** is exactly one of these names (case-sensitive, the whole frame, never
   a prefix, so `abortTransaction` and `Abort` are kept). They are the path an `assert()`
   or `abort()` takes to the signal the sanitizer catches: without them, every assert abort
   in every program would sign the same C library frames. The last four are what an
   unsymbolized frame in the system C library normalizes to.

   | Name | What it is |
   | --- | --- |
   | `abort` | the C library's abort |
   | `__assert_rtn` | macOS's assert failure handler |
   | `pthread_kill` | the signal sent to the thread (macOS) |
   | `__pthread_kill` | the same, one call down (macOS) |
   | `__pthread_kill_implementation` | glibc 2.34 and later's signal to the thread |
   | `__pthread_kill_internal` | the same, one call up (glibc 2.34 and later) |
   | `__GI___pthread_kill` | glibc 2.34 and later's internal `pthread_kill` |
   | `raise` | the signal raised |
   | `__GI_raise` | glibc's internal `raise` |
   | `__GI_abort` | glibc's internal `abort` |
   | `__assert_fail` | glibc's assert failure handler |
   | `__assert_fail_base` | the same, one call down (glibc) |
   | `libsystem_c.dylib` | an unsymbolized frame in macOS's C library |
   | `libsystem_kernel.dylib` | an unsymbolized frame in macOS's kernel interface library |
   | `libsystem_pthread.dylib` | an unsymbolized frame in macOS's threads library |
   | `libc.so.6` | an unsymbolized frame in glibc |

2. **The harness.** The stack ends at the first frame that is exactly
   `LLVMFuzzerTestOneInput`; that frame is kept, and every frame below it dropped.
3. **The signed frames.** The first three frames left are signed. When fewer are left, fewer
   are signed, none included.

## The program

When the report has a sidecar with a `program` key, the program is that key's value.
Otherwise it is the report's file name up to its first `.`: the name a sanitizer writes with
`log_path=<folder>/sampletool` is `sampletool.<pid>`, so `sampletool.4242.sanitizer` has the
program `sampletool`. A file name that starts with `.` has the empty program. The name is the
report's file name as archived, which is the name crashsieve reads; a copier that archives
`sampletool.4242` as `sampletool.4242.sanitizer` adds only text after the first `.`, so the
program is the same.

## The signature

The signature hashes this JSON array of strings:

```text
[program, kind, "", frame 1, frame 2, frame 3]
```

with as many frames as were signed, from none to three, so the array has three to six
elements. The empty third element is the signal slot every crashsieve signature has; a
sanitizer report has no signal. The array is written as follows (this is exactly what
Python's `json.dumps(array, ensure_ascii=True)` writes):

- `[`, then the elements separated by a comma and one space (no space before the comma),
  then `]`, with no other whitespace;
- each element as `"`, its characters, `"`, where a character is written as:
  - `"` as `\"`, and `\` as `\\`;
  - U+0008, U+0009, U+000A, U+000C and U+000D as `\b`, `\t`, `\n`, `\f` and `\r`;
  - any other character below U+0020 as `\u` and four lowercase hex digits;
  - any other character from U+0020 to U+007E as itself (`/` included, unescaped);
  - any character from U+007F to U+FFFF as `\u` and four lowercase hex digits (U+007F, the
    one ASCII character escaped, is `\u007f`);
  - any character above U+FFFF as its UTF-16 surrogate pair, each half as `\u` and four
    lowercase hex digits.

That text is pure ASCII. The signature ID is the first 12 characters of the lowercase hex
SHA-256 of its ASCII bytes. This is the same hash crashsieve gives every other report kind,
so a sanitizer report's ID joins the same signature store.

An example, for an invented program `sampletool` with kind `heap-buffer-overflow` and the
frames `read_row` and `main`, the hashed text is:

```text
["sampletool", "heap-buffer-overflow", "", "read_row", "main"]
```

## The sidecar

A sidecar is one JSON object (RFC 8259), in strict UTF-8 with no byte order mark, at most
64 KiB (65,536 bytes), schema version `1`:

| Key | Type | Meaning |
| --- | --- | --- |
| `schema` | number, required | `1`, written exactly so |
| `producer` | string | who wrote the report; shown |
| `program` | string | the program; signed ([The program](#the-program)) |
| `target` | string | what the producer was testing; shown |
| `build` | string | the build the report came from; shown |
| `time` | string | when the report was written, ISO 8601 with a zone; the row's time |
| `link` | string | where the producer keeps its own record; shown, with the home folder written as `~` |

Every key but `schema` is optional. Every string is at most 1,024 characters, counted as
Unicode code points after JSON decoding (not bytes, and not UTF-16 code units: a character
above U+FFFF counts once). An unknown key is ignored, whatever its value, so a later producer
can add one.

`time` must match
`^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(\.\d+)?(Z|[+-](\d{2}):(\d{2}))$` and its
fields must name a real moment: the month `01` to `12`; the day a real day of that month in
the proleptic Gregorian calendar, so February 29 only in a leap year (divisible by 4, and not
by 100 unless by 400); the hour `00` to `23`; the minute `00` to `59`; the second `00` to
`59`, so a leap second `60` is refused; and in a `+HH:MM` or `-HH:MM` zone, `HH` from `00` to
`23` and `MM` from `00` to `59`. The fraction may have any number of digits. `T` and `Z` are
upper case only.

A sidecar that breaks any of this refuses its report, loudly, rather than letting the report
be signed as if it had none: a producer's bug would otherwise move its signatures silently.
The JSON is strict:

- **A byte order mark** (U+FEFF as the first character) is not JSON.
- **`NaN`, `Infinity` and `-Infinity`** are not JSON.
- **A lone surrogate escape** is not JSON: a `\uD800` to `\uDBFF` escape not followed at once
  by a `\uDC00` to `\uDFFF` escape, or a `\uDC00` to `\uDFFF` escape not preceded by one, in
  a key or a value. A valid pair is the one character it encodes.
- **Nesting deeper than 64 levels** is not JSON here, since JSON readers stop at different
  depths. The top-level value, when an array or object, is level 1, and an array or object
  directly inside one at level *n* is at level *n* + 1; any array or object at level 65 or
  deeper refuses the sidecar. So `{"schema": 1, "x": [[]]}` reaches level 3. A `[`, `{`,
  `]` or `}` inside a string is a character, not a level: a string runs from its `"` to the
  next `"` not escaped by a backslash.
- **A key repeated** in any object of the document refuses it, since JSON readers disagree
  about which copy wins. Keys are compared after their escapes are decoded, so `"program"`
  and `"pro\u0067ram"` are the same key.
- **`schema`** is valid only when its value is the JSON number token `1`, exactly those
  characters in the sidecar: `1.0`, `1e0`, `1E0`, `"1"`, `true` and `2` are all unsupported.
  Most JSON readers decode `1.0` and `1e0` to the same number as `1`, so an implementation
  must check the raw token, not the decoded value.

An invented example:

```json
{
  "schema": 1,
  "producer": "samplefuzz",
  "program": "sampletool",
  "target": "sample_decode",
  "build": "b-0001",
  "time": "2021-03-04T05:06:07Z",
  "link": "~/records/f-0001"
}
```

## Refusals

A refused report is listed as unreadable with exactly one of the reasons below, never
signed. The checks run in this order, and the first that fails gives the reason: the report
file's size, its line count, its UTF-8, its lines' length, the start line, the `SUMMARY:` line, the frame
count, then the sidecar's checks in their own order.

| Check | Reason |
| --- | --- |
| The report file is over 4,194,304 bytes | `report over 4194304 bytes` |
| The report holds more than 65,536 lines | `more than 65536 lines` |
| The report is not strict UTF-8 | `not UTF-8` |
| A line is over 4,096 bytes | `a line over 4096 bytes` |
| No start line | `no report start line` |
| No `SUMMARY:` line after the start | `no SUMMARY line` |
| The stack has more than 256 frame lines | `more than 256 frame lines` |
| The sidecar exists but cannot be read as a file | `sidecar: unreadable` |
| The sidecar is over 65,536 bytes | `sidecar: over 65536 bytes` |
| The sidecar is not strict UTF-8 | `sidecar: not UTF-8` |
| The sidecar is not valid JSON, starts with a byte order mark, nests deeper than 64 levels, holds `NaN`, `Infinity` or `-Infinity`, or holds a lone surrogate escape | `sidecar: bad JSON` |
| A key is repeated in one of its objects, compared after unescaping | `sidecar: duplicate key` |
| The document is not an object | `sidecar: not an object` |
| `schema` is missing | `sidecar: no schema` |
| `schema` is not the number token `1` | `sidecar: unsupported schema` |
| A known string key holds a non-string | `sidecar: <key> is not a string` |
| A known string key is over 1,024 code points | `sidecar: <key> over 1024 characters` |
| `time` does not match its pattern, or names a date or time that does not exist | `sidecar: time is not ISO 8601 with a zone` |

`<key>` is the key's name. The string keys are checked in the table order of
[The sidecar](#the-sidecar) (`producer`, `program`, `target`, `build`, `time`, `link`), each
for its type and then its length, and `time` for its form after every key's type and length.

## Versions

| Version | What it is |
| --- | --- |
| `1` | The first rule: everything above but the line-count cap |
| `2` | Version 1 with the line-count cap: a report of more than 65,536 lines is refused. No signature moves; only reports past the cap, which version 1 signed, are now refused. The cap bounds the work and memory one report can cost, since a 4 MiB report of very short lines is over a million lines |
| `3` | Version 2 with the abort frames: the C library's abort and assert machinery is dropped from the top of the stack together with the runtime frames. Only signatures whose stack, after its runtime frames, starts with an abort frame move; every other signature, and every refusal, is unchanged. Before it, every `assert()` abort signed the same C library frames (`pthread_kill` and two unsymbolized `libsystem_c.dylib` frames on macOS), whichever assert fired in whichever program, so unrelated bugs shared one signature; now the asserting function is signed first |
