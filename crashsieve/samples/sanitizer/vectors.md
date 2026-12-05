# Sanitizer report test vectors, rule version 3

The test vectors for [`../../sanitizer-reports.md`](../../sanitizer-reports.md). Every
implementation of that rule must give each case below the result its row states. Every
report and sidecar here is invented: the programs, functions, addresses and builds are made
up, and every source path is under `/<build>/`.

## The cases

Each case is the report `<case>.sanitizer` in this folder and, where the Sidecar column says
`yes`, its sidecar `<case>.sanitizer.json`. The files are byte-exact: this folder's
`.gitattributes` keeps git from converting their line endings or bytes, which the `crlf`,
`double-cr`, `not-utf8` and `sidecar-bom` cases depend on.

The columns of the table in this section, for a reader that parses it (the table under
[The generated cases](#the-generated-cases) has other columns and is not a list of cases):

- **Case**: the case name, in a code span.
- **Sidecar**: `yes` or `no`.
- **Program**, **Kind**: the expected program and kind, each a JSON string in a code span;
  `-` for a refused case.
- **Frames**: the signed frames as a JSON array of strings in a code span, from none (`[]`)
  to three; `-` for a refused case.
- **Signature**: the 12-character signature ID in a code span, or `refused:` and the exact
  refusal reason in a code span.

The JSON in the Program, Kind and Frames columns is written as the hashed text writes it
(the contract's section "The signature"): every character outside
U+0020 to U+007E as an escape, so a tab, U+00A0 or U+2028 is visible and the table is pure
ASCII. Decode it as JSON to get the strings.

| Case | Sidecar | Program | Kind | Frames | Signature | What it shows |
| --- | --- | --- | --- | --- | --- | --- |
| `heap-overflow` | no | `"heap-overflow"` | `"heap-buffer-overflow"` | `["read_chunk_length", "parse_chunks", "decode_image"]` | `160879657c9a` | An AddressSanitizer report whose allocation stack, starting again at `#0`, ends the first stack |
| `runtime-frames` | no | `"runtime-frames"` | `"stack-buffer-overflow"` | `["copy_name", "wrap_record", "load_names"]` | `e17f4a92f54e` | Runtime frames on top dropped; `wrap_record`, lower down, kept |
| `fuzz-harness` | no | `"fuzz-harness"` | `"heap-buffer-overflow"` | `["decode_header", "LLVMFuzzerTestOneInput"]` | `5dee53757ebc` | A fuzzer harness: the stack ends at `LLVMFuzzerTestOneInput`, which is kept |
| `short-stack` | no | `"short-stack"` | `"undefined-behavior"` | `["shift_bits", "main"]` | `f4e6774063b8` | Fewer than three frames |
| `no-frames` | no | `"no-frames"` | `"undefined-behavior"` | `[]` | `0c67f0566d0c` | No frames (UndefinedBehaviorSanitizer without a stack trace) |
| `unsymbolized` | no | `"unsymbolized"` | `"SEGV"` | `["imgtool", "libsampleimg.1.dylib", "read_rows"]` | `99b7410076b2` | Unsymbolized frames: the module's base name, cut at `:arm64` |
| `cpp-frames` | no | `"cpp-frames"` | `"heap-use-after-free"` | `["sample::Reader::next_token(char const*, unsigned long)", "operator\"\" _kb(unsigned long long)", "void sample::visit<sample::Node>(sample::Node&, std::__1::function<void (sample::Node&)> const&)"]` | `634f45de2d32` | C++ frames keep their argument lists; a `"` in a frame is escaped in the hashed text |
| `non-ascii` | no | `"non-ascii"` | `"global-buffer-overflow"` | `["calc_\u0394", "glyph_\ud835\udd38", "main"]` | `0794527d1bcc` | Non-ASCII frames: U+0394, and U+1D538 as a surrogate pair, in the hashed text |
| `sidecar-program` | yes | `"tiffread"` | `"heap-buffer-overflow"` | `["read_strip", "read_directory", "LLVMFuzzerTestOneInput"]` | `a27fdd1f5f79` | The program from a sidecar, which also holds an unknown key |
| `pngfix.4242` | no | `"pngfix"` | `"heap-buffer-overflow"` | `["check_crc", "fix_chunk", "main"]` | `4ee3efbc9a68` | The program from a `log_path` name: the file name up to its first `.` |
| `crlf` | no | `"crlf"` | `"stack-use-after-return"` | `["read_cell", "sum_row", "main"]` | `4c7bc20d4eda` | `\r\n` line endings |
| `double-cr` | no | `"double-cr"` | `"heap-use-after-free"` | `["pop_item", "drain", "main"]` | `2a6b5840f842` | `\r\r\n` line endings: one `\r` dropped, the other trimmed from each frame's text |
| `before-start` | no | `"before-start"` | `"dynamic-stack-buffer-overflow"` | `["fill_line", "render", "main"]` | `ce1cc6761193` | Program output before the start line, holding a frame-like line and a `SUMMARY:` line, ignored |
| `libfuzzer-timeout` | no | `"libfuzzer-timeout"` | `"timeout"` | `["inflate_window", "inflate_block", "LLVMFuzzerTestOneInput"]` | `c2fd1b3ea7b4` | A libFuzzer timeout: its runtime frames and `_sigtramp` dropped |
| `libfuzzer-deadly-signal` | no | `"libfuzzer-deadly-signal"` | `"deadly"` | `["scan_token", "LLVMFuzzerTestOneInput"]` | `559190a4e3a8` | A libFuzzer deadly signal: the kind ends at the first space |
| `libfuzzer-oom` | no | `"libfuzzer-oom"` | `"out-of-memory"` | `["grow_buffer", "append_bytes", "LLVMFuzzerTestOneInput"]` | `f5061201c51a` | A libFuzzer out-of-memory |
| `summary-tab` | no | `"summary-tab"` | `"heap-buffer-overflow\t/<build>/src/tab.c:9:5"` | `["read_tab", "main"]` | `e415378ad074` | A tab after the kind in `SUMMARY:`: only a space ends the kind, so the tab and what follows it are part of it |
| `frame-00` | no | `"frame-00"` | `"stack-buffer-overflow"` | `["scan_word", "split_words"]` | `83698c0b1b3b` | A frame numbered `#00` is zero, so it ends the stack |
| `trailing-space` | no | `"trailing-space"` | `"heap-buffer-overflow"` | `["read_cell", "libtrail.1.dylib", "main"]` | `df81a02f6113` | Spaces and tabs at the end of frame lines, trimmed before the source location and module are removed |
| `unicode-space` | no | `"unicode-space"` | `"global-buffer-overflow"` | `["scan_nbsp\u00a0", "next\u0085line", "sep\u2028para"]` | `672b1d4aa583` | U+00A0, U+0085 and U+2028 in frame lines: none is whitespace, none ends a line, and none is trimmed |
| `empty-module` | no | `"empty-module"` | `"heap-buffer-overflow"` | `["poke_byte", "(+0x3e20)", "main"]` | `0776fb177271` | An empty module `(+0x3e20)` is not a module, so it stays as the frame |
| `assert-macos` | no | `"assert-macos"` | `"deadly"` | `["vorb_seek", "vorb_seek_to_pcm", "decode_seek"]` | `598ec3e84437` | A macOS `assert()` abort under libFuzzer: the runtime frames, `_sigtramp`, `pthread_kill`, and two unsymbolized `libsystem_c.dylib` frames (abort and `__assert_rtn`) dropped, so the asserting function is signed first |
| `assert-glibc` | no | `"assert-glibc"` | `"deadly"` | `["next_token", "parse_expr", "LLVMFuzzerTestOneInput"]` | `fe5449a0a82b` | A glibc `assert()` abort: an unsymbolized `libc.so.6` frame, `__GI_raise`, `__GI_abort`, `__assert_fail_base`, and `__assert_fail` dropped after the runtime frames |
| `assert-glibc-234` | no | `"assert-glibc-234"` | `"deadly"` | `["read_field", "parse_record", "LLVMFuzzerTestOneInput"]` | `bd46fc3b487a` | A glibc 2.34 or later `assert()` abort: `__pthread_kill_implementation`, `__pthread_kill_internal`, and `__GI___pthread_kill` above `__GI_raise`, all dropped |
| `abort-below` | no | `"abort-below"` | `"heap-buffer-overflow"` | `["copy_tail", "abort", "libsystem_c.dylib"]` | `6249f7c5f0e4` | Abort frames below the first kept frame are kept, as runtime frames are |
| `abort-near-miss` | no | `"abort-near-miss"` | `"heap-use-after-free"` | `["abortTransaction", "commit_log", "main"]` | `b764b7721efb` | `abortTransaction` on top is not an abort frame: the names match exactly, never as a prefix |
| `line-at-cap` | no | `"line-at-cap"` | `"heap-buffer-overflow"` | `["read_chunk_length", "parse_chunks"]` | `a220bf7e9fcb` | A line of 4,096 bytes (2,048 two-byte characters) before the start: accepted |
| `line-count-at-cap` | no | `"line-count-at-cap"` | `"heap-buffer-overflow"` | `["read_chunk_length", "parse_chunks", "decode_image"]` | `341149dc9b93` | A report of 65,536 lines, empty program-output lines before the start: accepted |
| `frames-at-cap` | no | `"frames-at-cap"` | `"stack-overflow"` | `["walk_leaf", "walk_node", "walk_node"]` | `0d8b900c8333` | A stack of 256 frame lines: accepted |
| `sidecar-at-cap` | yes | `"tiffread"` | `"heap-buffer-overflow"` | `["read_strip", "read_directory", "LLVMFuzzerTestOneInput"]` | `a27fdd1f5f79` | A sidecar `producer` of 1,024 U+1D538 characters (2,048 UTF-16 code units, 4,096 bytes) and a leap-day `time` with a fraction and a `+05:30` zone: accepted, signed as `sidecar-program` |
| `sidecar-depth-64` | yes | `"tiffread"` | `"heap-buffer-overflow"` | `["read_strip", "read_directory", "LLVMFuzzerTestOneInput"]` | `a27fdd1f5f79` | A sidecar nested 64 levels deep (the top object and 63 arrays under an unknown key): accepted, signed as `sidecar-program` |
| `no-start` | no | - | - | - | refused: `no report start line` | No start line |
| `no-summary` | no | - | - | - | refused: `no SUMMARY line` | A `SUMMARY:` line with no kind, and no other |
| `not-utf8` | no | - | - | - | refused: `not UTF-8` | One byte `0xFF` in a frame line |
| `line-over-cap` | no | - | - | - | refused: `a line over 4096 bytes` | A line of 4,097 bytes but only 2,049 characters |
| `line-count-over-cap` | no | - | - | - | refused: `more than 65536 lines` | A report of 65,537 lines |
| `frames-over-cap` | no | - | - | - | refused: `more than 256 frame lines` | A stack of 257 frame lines |
| `sidecar-wrong-type` | yes | - | - | - | refused: `sidecar: program is not a string` | A sidecar whose `program` is a number |
| `sidecar-schema-2` | yes | - | - | - | refused: `sidecar: unsupported schema` | A sidecar with `schema` 2 |
| `sidecar-schema-1e0` | yes | - | - | - | refused: `sidecar: unsupported schema` | A sidecar with `schema` written `1e0`: the same number, but not the token `1` |
| `sidecar-bad-json` | yes | - | - | - | refused: `sidecar: bad JSON` | A sidecar with a trailing comma |
| `sidecar-depth-65` | yes | - | - | - | refused: `sidecar: bad JSON` | A sidecar nested 65 levels deep (the top object and 64 arrays under an unknown key) |
| `sidecar-bom` | yes | - | - | - | refused: `sidecar: bad JSON` | A sidecar starting with a UTF-8 byte order mark |
| `sidecar-nan` | yes | - | - | - | refused: `sidecar: bad JSON` | A sidecar holding `NaN` under an unknown key |
| `sidecar-lone-high` | yes | - | - | - | refused: `sidecar: bad JSON` | A sidecar string holding `\ud800` with no low half after it |
| `sidecar-lone-low` | yes | - | - | - | refused: `sidecar: bad JSON` | A sidecar string holding `\udc00` with no high half before it |
| `sidecar-duplicate-key` | yes | - | - | - | refused: `sidecar: duplicate key` | A sidecar naming `program` twice, the second time as `pro\u0067ram` |
| `sidecar-over-cap` | yes | - | - | - | refused: `sidecar: producer over 1024 characters` | A sidecar `producer` of 1,025 U+00E9 characters (2,050 bytes) |
| `sidecar-feb-30` | yes | - | - | - | refused: `sidecar: time is not ISO 8601 with a zone` | A sidecar `time` of February 30 |
| `sidecar-second-60` | yes | - | - | - | refused: `sidecar: time is not ISO 8601 with a zone` | A sidecar `time` with the leap second `60` |

The `sidecar-` cases share one report, so they differ from `sidecar-program` only in their
sidecars, and `sidecar-at-cap` and `sidecar-depth-64`, accepted, have its signature.

## The hashed text

For checking an implementation step by step: the exact ASCII text each accepted case hashes,
after its case name and one space. Its SHA-256, cut to 12 lowercase hex characters, is the
case's signature above.

```text
heap-overflow ["heap-overflow", "heap-buffer-overflow", "", "read_chunk_length", "parse_chunks", "decode_image"]
runtime-frames ["runtime-frames", "stack-buffer-overflow", "", "copy_name", "wrap_record", "load_names"]
fuzz-harness ["fuzz-harness", "heap-buffer-overflow", "", "decode_header", "LLVMFuzzerTestOneInput"]
short-stack ["short-stack", "undefined-behavior", "", "shift_bits", "main"]
no-frames ["no-frames", "undefined-behavior", ""]
unsymbolized ["unsymbolized", "SEGV", "", "imgtool", "libsampleimg.1.dylib", "read_rows"]
cpp-frames ["cpp-frames", "heap-use-after-free", "", "sample::Reader::next_token(char const*, unsigned long)", "operator\"\" _kb(unsigned long long)", "void sample::visit<sample::Node>(sample::Node&, std::__1::function<void (sample::Node&)> const&)"]
non-ascii ["non-ascii", "global-buffer-overflow", "", "calc_\u0394", "glyph_\ud835\udd38", "main"]
sidecar-program ["tiffread", "heap-buffer-overflow", "", "read_strip", "read_directory", "LLVMFuzzerTestOneInput"]
pngfix.4242 ["pngfix", "heap-buffer-overflow", "", "check_crc", "fix_chunk", "main"]
crlf ["crlf", "stack-use-after-return", "", "read_cell", "sum_row", "main"]
double-cr ["double-cr", "heap-use-after-free", "", "pop_item", "drain", "main"]
before-start ["before-start", "dynamic-stack-buffer-overflow", "", "fill_line", "render", "main"]
libfuzzer-timeout ["libfuzzer-timeout", "timeout", "", "inflate_window", "inflate_block", "LLVMFuzzerTestOneInput"]
libfuzzer-deadly-signal ["libfuzzer-deadly-signal", "deadly", "", "scan_token", "LLVMFuzzerTestOneInput"]
libfuzzer-oom ["libfuzzer-oom", "out-of-memory", "", "grow_buffer", "append_bytes", "LLVMFuzzerTestOneInput"]
summary-tab ["summary-tab", "heap-buffer-overflow\t/<build>/src/tab.c:9:5", "", "read_tab", "main"]
frame-00 ["frame-00", "stack-buffer-overflow", "", "scan_word", "split_words"]
trailing-space ["trailing-space", "heap-buffer-overflow", "", "read_cell", "libtrail.1.dylib", "main"]
unicode-space ["unicode-space", "global-buffer-overflow", "", "scan_nbsp\u00a0", "next\u0085line", "sep\u2028para"]
empty-module ["empty-module", "heap-buffer-overflow", "", "poke_byte", "(+0x3e20)", "main"]
assert-macos ["assert-macos", "deadly", "", "vorb_seek", "vorb_seek_to_pcm", "decode_seek"]
assert-glibc ["assert-glibc", "deadly", "", "next_token", "parse_expr", "LLVMFuzzerTestOneInput"]
assert-glibc-234 ["assert-glibc-234", "deadly", "", "read_field", "parse_record", "LLVMFuzzerTestOneInput"]
abort-below ["abort-below", "heap-buffer-overflow", "", "copy_tail", "abort", "libsystem_c.dylib"]
abort-near-miss ["abort-near-miss", "heap-use-after-free", "", "abortTransaction", "commit_log", "main"]
line-at-cap ["line-at-cap", "heap-buffer-overflow", "", "read_chunk_length", "parse_chunks"]
line-count-at-cap ["line-count-at-cap", "heap-buffer-overflow", "", "read_chunk_length", "parse_chunks", "decode_image"]
frames-at-cap ["frames-at-cap", "stack-overflow", "", "walk_leaf", "walk_node", "walk_node"]
sidecar-at-cap ["tiffread", "heap-buffer-overflow", "", "read_strip", "read_directory", "LLVMFuzzerTestOneInput"]
sidecar-depth-64 ["tiffread", "heap-buffer-overflow", "", "read_strip", "read_directory", "LLVMFuzzerTestOneInput"]
```

## The generated cases

Some cases are mechanical, so they are described here as well as committed, for a reader
who wants to rebuild them:

| Generated case | How it is built |
| --- | --- |
| `line-at-cap` | One line of 2,048 copies of U+00E9 (`é`, two bytes each in UTF-8, so 4,096 bytes), then a short AddressSanitizer report with two frames |
| `line-over-cap` | The same, with one `x` added to the long line: 4,097 bytes |
| `line-count-at-cap` | 65,516 empty lines, then `heap-overflow.sanitizer` (19 lines, each ending `\n`): 65,535 `\n` bytes, so 65,536 lines, the last one empty |
| `line-count-over-cap` | The same with one more empty line: 65,537 lines |
| `frames-at-cap` | A stack-overflow report: frame `#0` is `walk_leaf`, frames `#1` to `#255` are `walk_node`, then its `SUMMARY:` line |
| `frames-over-cap` | The same with frames `#1` to `#256`: 257 frame lines |
| `sidecar-at-cap` | A sidecar whose `producer` is 1,024 copies of U+1D538, written as raw UTF-8 |
| `sidecar-depth-64` | A sidecar of `schema` 1, `program` `tiffread`, and an unknown key `deep` holding 63 nested empty arrays: `[` 63 times, then `]` 63 times |
| `sidecar-depth-65` | The same with 64 nested arrays |
| `sidecar-over-cap` | A sidecar whose `producer` is 1,025 copies of U+00E9, written as raw UTF-8 |

A report over the 4 MiB file cap is not committed; a test builds one, for instance
`heap-overflow.sanitizer` followed by enough program-output lines to pass 4,194,304 bytes.
