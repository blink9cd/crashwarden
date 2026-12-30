# crashsieve: the sweep page

What crashsieve's sweep page shows and where it is written, and the waiting list beside it.
The modes, options, exit codes, and privacy notes are in [crashsieve.md](crashsieve.md).

## Sweep page

`page` writes one static HTML page for reading the archive in a browser, and every alert
run that sweeps and records rebuilds the same page after its notification step, whether or
not it notified. Beside the page goes a second file, `waiting.json`, the waiting list for a
client such as a menu-bar app to read ([The waiting list](#the-waiting-list)). A run that
cannot record leaves the page as it was: one that stops before its sweep (a held lock, a
store or archive problem), and one whose record would be full, which sweeps but records
only that problem. The alert run writes the default page and its waiting list while it
holds the state folder's `alert.lock`, and `page` on the default target holds the same lock
from its sweep through both writes, so the two never interleave and the waiting list is
never newer than the page beside it. When an alert run holds the lock, `page` waits up to a
minute for it, then exits 2 writing nothing. A `--to` page is one the alert never writes,
so it takes no lock. The page is a local file: nothing serves it, it runs no script, and
its content security policy lets it load nothing but its own style block and its favicon,
an inline `data:` image.

The policy pins the style block by its SHA-256 hash, and there are two style blocks, so
two hashes. A page with no bucket rules ships the first, so its bytes, and its policy's
hash, are exactly what they were before buckets existed. A page holding the two bucket
groups (below) ships the second: the first block followed by those groups' rules, under a
hash of its own. Both are fixed for a release, and the page's opening up to the hash is the
same for both, which is what lets `--to` replace a page written either way.

### What it shows

- **A header** under crashwarden's mark, with the time it was built, prominent, and the
  archive folders it swept. The mark is the warden family's cracked shield with
  crashwarden's burst, an eight-point star, cut between the cracks; it is inline SVG in the
  text color, hidden from screen readers. Its geometry is `mark.json` in crashsieve's
  folder, the one source any other drawing of the mark (the menu-bar app's, say) is held to,
  and `cs_page_mark`'s test fails when the page and that file disagree. The tab's icon is
  Crashwarden.app's small icon (`menubar/icon/app-icon-small.svg`), inline as a `data:` URI;
  when that file is missing or not UTF-8, `page` exits 2 with one line naming it. The page's accent is the teal
  `mark.json` records as `tile_color`, and a test holds the two to one value. The
  header's band spans the window, but its contents sit in the same centered column as the
  sidebar and list below, so the title lines up with them at any width. When crashkeep's
  `presence.json` matches a swept archive and at least one source report (`.ips`, `.hang`,
  `.dmp`, `.panic`) was swept, the header adds a `Saved from Mac pruning:` line beneath `Swept`
  showing how many swept reports are deleted and retired (omitting the deleted count when
  crashkeep's last run was incomplete).
- **Health**: one row each for crashkeep, the alert agent, and devicepull, which has none on Windows
  since it cannot run there, with a verdict word (Healthy, Off, Waiting, Needs a look, or Cannot
  judge) and the first line of that agent's status. Off is an agent switched off on purpose, whose
  status exits 0: its row is a neutral gray, never Healthy's green, and does not open. Waiting, in
  the same gray and also closed, is an agent whose status ran out of time or exited 75: the page
  keeps no earlier answer to show, and a slow Mac is not a fault. A row that needs a look or cannot
  be judged opens to that whole line (up to 2,048 characters) and the command that asks the agent
  again, `python <script> --mode status`, run in the agent's own folder (`crashsieve.py` answers for
  the alert agent). crashkeep and devicepull are asked through their own `--mode status`, with no
  shell, a 10-second timeout, and at most 64 KiB of output; a sibling that is not beside crashsieve
  reads `not installed`. A sibling's status runs only when its script, the folder holding it, and
  that folder's `src` folder when there is one (the sibling imports from it) are owned by you and
  writable by neither group nor others; otherwise its row reads Cannot judge, with a fixed reason
  such as `status script is not owned by you` or `status script's folder is writable by others`. A
  sibling reads Off when its status exits 0 with the line `<name>: off (switched off)`, the off
  summary every crashwarden agent prints. The alert agent's own launchctl calls, or its one schtasks
  call on Windows, are bounded at 10 seconds each here, so a slow machine does not hold up an alert
  run. The alert agent's row is judged in process, gathered exactly as its `--mode status` gathers
  it: launchd's off switch while the plist is installed, the alert record, launchd's loaded answer,
  and the installed daily time against the config's, so the row and `--mode status` always give the
  same verdict and first line.
- **Nine triage groups**, switched without script, or eleven when bucket rules exist and the
  sweep found any signature (below): *Needs triage* (signatures the store does not know,
  open leads grown past their mark, and suspect bursts with any unrecorded signature), then
  one group per verdict (*Investigating*, *Worth reporting*, *Reported*, *Fixed upstream*,
  *Ours*, *Ignored*), then *Unreadable*, then *Simulated*: the dumps an app wrote on purpose
  without crashing (Crashpad's `SimulateCrash`), newest first, each as its process, time,
  and file with `written on purpose, not a crash`. A simulated dump is in no signature and
  no burst, is never on the waiting list, and never alerts. Needs triage's count is its
  signatures and bursts; a verdict group's is its entry rows; Simulated's is its dumps,
  listed or not.
- **With bucket rules** (crashsieve.md, *Buckets*), Needs triage keeps only the unrecorded
  signatures in `headline` buckets, with the grown leads. When the sweep found any
  signature, two groups follow it; a sweep that found none shows neither. *Lab and agent
  runs* lists the unrecorded signatures in `quiet` buckets as Needs triage lists its own,
  each with its bucket's name beside the process and the *Not recorded yet* box, worded for
  this group, as its next step. *Silent buckets* lists nothing: it is one closed line
  counting the unrecorded signatures in `silent` buckets, opening to one line per bucket
  with its signature and report counts. A suspect burst goes to the group of its most
  visible unrecorded signature. Known beats bucket: a recorded signature, a grown lead
  included, stays where its verdict puts it. A signature row whose bucket a claim lent a
  link opens to it as `claim <link>`, shown as text and never made a link, since the claim's
  producer wrote it. A wild signature names no bucket.
- **OS sections.** Every group but Unreadable, Simulated, and Silent buckets lists its rows
  under one heading per OS family, with how many rows it lists: macOS, iOS (an `os_version`
  of `iPhone OS`, `iPadOS` or `iOS`), tvOS (or `Apple TVOS`, as real Apple TV reports spell
  it), watchOS (or `Watch OS`), visionOS (or `xrOS`), then Other for any other or none, in
  that order. A signature's OS is its newest report's. Needs triage's suspect bursts follow
  under their own heading.
- **A signature row** (Needs triage) shows its size, its access when known, a quiet source
  pill, the process, its report count, optional `deleted`/`retired` presence pills across
  all of the signature's reports (`all deleted` / `N deleted`, `all retired` / `N retired`)
  when crashkeep's `presence.json` applies, its entry's label when it has one, and
  `launched by <process>` when the newest report's responsible process is another one.
  Beneath that is the error line, then the executable path and first and last seen
  times, and for a coarse signature (crashsieve.md, *Windows minidumps*) the words
  `many bugs can share this location; may group more than one bug`. It opens to its store
  entry's summary and link, its next step, one sample stack (the newest report's first five
  frames with a known symbol), and every listed report,
  with its time, source, optional `deleted` or `retired` pill, file, termination and
  frames, behind a nested "All N reports" toggle. A sanitizer report's row also shows its
  sidecar's `producer`, `target` and `link`, each labeled and only when present; the link
  is shown as text, never made a link, since the producer wrote it. Its next step is a
  grown lead's growth since its entry last changed, or for an unrecorded signature the
  *Not recorded yet* box: what recording does, the `record` command one option per line
  with the store and the signature filled in and each other value a single-quoted
  placeholder, and what each verdict means. The store is the one the page was built with
  (the alert run's, or `page`'s `--store` or config store, made absolute), single-quoted so
  any path pastes as one argument, a quote inside it included, and the command works with
  no config naming a store. A page built with no store, or a store path over 1,024
  characters or holding a character the page would spell out, shows the `'<store>'`
  placeholder instead.
- **A report's source** names the reader that read it: *Crash report* (`.ips`, or any file
  read as one), *Hang report* (`.hang`), *Minidump* (`.dmp`), *Kernel dump* (`.dmp`),
  *Kernel panic* (`.panic`) or *Sanitizer*, which reads
  *Sanitizer · `<producer>`* when its sidecar names a producer, such as a fuzzer (the producer
  is untrusted, so it is escaped, its control characters spelled out, and capped like any
  report text). The summary's pill lists each distinct source
  among all the signature's reports, newest report's first, joined by commas. Entry rows,
  bursts, unreadable files and simulated dumps show no source.
- **An entry row** (every verdict group) stands for one store entry's signatures on one OS,
  so an entry seen on two OSes is a row in each. It shows its size (the largest of those
  signatures'), its access when known (the strongest), the entry's label, the error line
  of its newest signature, its report and signature counts and when it was last seen. It
  opens to the entry's summary and link, that newest signature's sample stack, and its
  signatures, newest first: each one's size, access when known, process, report count,
  exception and signal, last seen, and the same words when it is coarse. Entry rows sort by
  last seen, newest first.
- **An open lead with no report in the sweep** is a row of *Investigating* after the leads
  that have one, under the *Other* heading, so a lead stays on the page until it is ruled on.
  It shows the entry's label and the day it was first seen, with no size, and says why it has
  no counts: `no crash signature` when the entry holds none (crashsieve.md, *Leads with no
  signature*), or `no kept report` when it holds signatures but the sweep read no report of
  any. It opens to the entry's summary and link. An entry with no report under any other
  verdict is a finding already ruled on, so the page leaves it to the ledger.
- A store link is a link only when it is `http` or `https` and at most 256 characters long
  as shown (with any invisible or blank character spelled out); any other is shown as
  text. Every value wraps, so nothing on the page scrolls sideways.

#### The error line

`<exception> / <signal>`, then the most telling detail the newest report holds, the first
of these that applies:

1. the exception subtype, which on macOS states the fault address
   (`KERN_INVALID_ADDRESS at 0x00006000041a2010`);
2. `<sanitizer> stopped the process`, when a sanitizer runtime (an image named
   `libclang_rt.asan`, `.ubsan`, `.tsan`, `.lsan` or `.msan`) is among the kept frames and
   no abort message names a sanitizer: one built to abort ends through libc's `abort`, so
   its only abort message is the generic `abort() called`;
3. the exception reason, `<name>: <composed message>`, of an uncaught Objective-C or C++
   exception (`exceptionReason`): its own words say more than libc's generic abort message;
4. the first abort message (`asi`), such as a sanitizer's summary or
   `memory corruption of free block`;
5. `sent by itself`, when the crashed thread's top frame is `kill`, `__kill`,
   `pthread_kill` or `__pthread_kill` and none of its kept frames is `abort` (or
   `__abort`, `abort_with_payload`, `abort_with_reason`): a process that aborts also ends
   in `__pthread_kill`, and its abort says more;
6. `killed by the system`, for a SIGKILL.

#### Severity: how much a crash is worth a look

Each signature's severity is the worst among its reports (`cs_size.signature_triage`), by the
first rule that holds, top down, and shows as a word (never a color alone) beside the 1st-party /
3rd-party pill (highest-priority party among its reports) and the error line that explains it. A
*bad access* is a SIGSEGV or SIGBUS; an access exception with SIGKILL is a code-signing kill.

A sanitizer report (`sanitizer-reports.md`) takes only the sanitizer rows, and every
other report skips them: crashsieve tells the two apart by which reader read the file,
since a sanitizer report's every field is the crashed program's own text, which could name
any exception or signal. Its tool is the `SUMMARY:` line's, shown as its termination. A
Windows minidump, which has no signal, likewise takes only the Windows rows, and no other
report takes them.

| Severity | When |
| --- | --- |
| Critical | an Apple kernel panic (`bug_type` 210 / `.panic`), or a Windows kernel dump with a memory-corruption / security bugcheck |
| Critical | Windows: FAIL_FAST with reason 2, an overwritten stack cookie |
| Critical | a bad access (or Windows ACCESS_VIOLATION) at 0x1000 or above with `exec` or `write` access |
| Critical | any High memory or instruction corruption in a 1st-party (Apple or Microsoft) binary |
| High | a sanitizer report whose tool is exactly AddressSanitizer, UndefinedBehaviorSanitizer, ThreadSanitizer, MemorySanitizer or LeakSanitizer (Critical if 1st-party) |
| High | Windows: ILLEGAL_INSTRUCTION, HEAP_CORRUPTION, or ACCESS_VIOLATION at 0x1000 or above (Critical if 1st-party) |
| High | a bad access at an address of 0x1000 or above |
| High | an abort message naming AddressSanitizer, UndefinedBehaviorSanitizer, ThreadSanitizer, MemorySanitizer or LeakSanitizer, or one of their runtimes among the kept frames |
| High | an abort message about a damaged heap (`corrupt`, `free block`, `double free`, `was not allocated`, `checksum for freed object`, any case) |
| High | EXC_BAD_INSTRUCTION, or SIGILL |
| Medium | a bad access below 0x1000 (the null page), or at no stated address |
| Medium | EXC_BREAKPOINT or SIGTRAP (an assertion, a Swift `fatalError`), or EXC_GUARD |
| Medium | SIGABRT with an abort message |
| Medium | any other sanitizer report or Windows dump |
| Low | a sanitizer report whose tool is `libFuzzer` and whose kind is `timeout` or `out-of-memory`: a run stopped, not damage found |
| Low | SIGKILL (jetsam, a watchdog, code signing) |
| Low | a self-signal (as in the error line) |
| Low | a hang |
| Medium | anything else |

#### Access: what the fault did

Beside the size, a signature shows the strongest access among its reports, `exec`,
`write`, or `read`, as a word (never a color alone): the access the crash report's own
syndrome names (`crashsieve.md`, the `access` field). A signature whose reports cannot say
shows no access word. An entry row shows the strongest access among its signatures. The
page's order is unchanged: newest first.

### Where it is written

By default `sweep.html` in the state folder, which is created private (`0700`). A state
folder inside a git work tree is refused before it is made: at exit 2 in `page`, and as the
run's `page not written` problem in `alert`. `--to` names another file, and is refused, at
exit 2, when it is:

- inside a git work tree, so a page cannot be committed by accident;
- in a folder that does not exist (`page` creates no folders);
- an existing path that is not a regular file, or a file that does not begin with the
  page's own opening, so `--to` never replaces anything but an earlier page. The opening
  is read without following a link or waiting on a pipe, so one swapped in after the type
  check is refused at once too.

The target is checked before the sweep and again just before the page replaces it, in one
atomic step, so a target that changed meanwhile is refused too. The page is `0600` wherever
it lands. `page` also refuses, at exit 2, a named store or an archive path that does not
exist.

### The waiting list

`waiting.json` is written beside the page (in the state folder, or beside the `--to` file),
from the same page model and at the same build time, and always after the page, so it is
never newer than the page it summarizes:

```json
{
  "format": 1,
  "built": "2021-03-06T07:08:00+00:00",
  "groups": {"waiting": 7, "investigating": 1, "worth": 1, "reported": 1,
             "fixed": 1, "ours": 1, "ignored": 1, "unreadable": 1},
  "waiting": [
    {"signature": "0123456789ab", "process": "SampleApp", "reports": 4,
     "grew_from": 2, "last": "2021-03-05T04:00:00+00:00",
     "size": "High", "severity": "High", "party": "third-party",
     "party_label": "3rd-party", "error": "EXC_BAD_ACCESS / SIGSEGV"}
  ],
  "signatures": {"0123456789ab": 4},
  "bursts": ["ba9876543210"],
  "newest": {"0123456789ab": "2021-03-05T04:00:00+00:00"}
}
```

- `groups` holds every group's count but Simulated's and the two bucket groups', the
  page's own count, in the page's order; a burst is counted under `waiting` but never
  listed. A quiet or silent bucket holds runs their owners started, so the list counts
  only what needs a look. `investigating` mirrors the page's *Investigating*, so it includes
  the open leads with no report in the sweep.
- `waiting` lists the newest 20 waiting signatures, newest first. `grew_from` is a grown
  lead's report count at its mark, else `null`; `last` is the newest report's capture time
  with its offset, or `null` when none parses.
- `signatures` names every waiting signature with its report count, listed or not, and
  `bursts` every waiting burst by id, so a client can keep each quiet until it changes.
  `newest` gives each named signature's newest report, as `last` does, so a client can tell a new
  crash from a count that dropped and rose; one whose time is not known has only its count. All
  three were added within format 1: an older file has none of them.
- `process` is shown and clipped as the page shows it (256 characters, hidden characters
  spelled out), and the file is ASCII, so it holds nothing the page would have hidden.
- The whole file is at most 64 KiB: past it, rows go from the end until it fits. The names
  take the room the rows leave (about 2,400 fit), bursts dropped first, and the `newest` times
  the room the names leave. A client can tell some
  are missing, since the names then number fewer than `groups.waiting`.
- It is `0600` and replaced atomically, like the page. It is refused (in `page` before the
  sweep, at exit 2; in `alert` before the page is built, as the `page not written` problem)
  when it is a link or not a regular file, or a file that does not begin as an earlier
  `waiting.json` or is over 64 KiB; it is read without blocking, so a pipe put in its place
  is refused rather than waited on; with `--to` it is checked again just before its swap. A
  list that cannot be written leaves the page already written, and is reported the same
  way. `page` prints both paths.

`samples/page/expected/waiting.json` is the list for the sample reports.

### After a verdict is recorded

`record` rebuilds the default page and `waiting.json` once it has written the store, so a
verdict recorded by hand leaves the waiting list (and the menu-bar count read from it) at
once, not at the next alert trigger. The rebuild is `page` on the default target in the
state folder (`--state`, else the default; `--to` is ignored), over crashkeep's archive,
so it waits for and holds `alert.lock` as `page` does. An alert run in progress read the
store before the record wrote it, so waiting for it and then rebuilding is what leaves
the newer page last.

It rebuilds only when the store it wrote is the store the alert agent reads, compared
after resolving links. That is the store the agent's last run recorded in the state
folder (the one it was installed with), or, before its first run, the one the config
names. Recording into any other store (a copy of the store in another checkout, say)
prints `page left as it was: <store> is not the store the alert agent reads` and touches
nothing in the state folder: a page built from that copy would show its verdicts in the
live state folder as if they were the agent's, and the next alert run would quietly put
them back.

The config stands in only when there is no alert record at all. A record that is there
but refused (malformed, too large, or another version) may hide an agent installed with
another store, so `record` touches nothing in the state folder and prints `page left as it
was: the alert record is refused, so the store the alert agent reads is unknown; the next
alert run rebuilds it`.

When neither names a store, `record` likewise touches nothing in the state folder, and
prints `page left as it was: the config names no store; set its store to <store> so record
refreshes the page, or run --mode page`.

The live page sweeps crashkeep's archive, so `record` with `--path` leaves it alone too,
printing `page left as it was: the live page is built from crashkeep's archive, not
--path`: a page built from those reports alone would drop every other report's row and
miscount the waiting list until the next alert run. When crashkeep's config names no
archive, it prints `page left as it was: crashkeep's config names no archive to build it
from`.

The store is written first, so a rebuild that fails (a held lock past the minute's wait, a
missing archive, a refused waiting list, anything else) never fails the record: it prints
one `crashsieve: recorded, but page not written: <reason>; run --mode page` line on stderr
and `record` still exits 0. An error no one expected is named by its type in that line.

### When the alert run cannot write it

The alert run writes the page after its notification step, so a page that cannot be written never stops
an alert. When the run has no other problem, the failure becomes its problem, and `status`
reports it as `page not written: <reason>`, one line of at most 255 characters; a run that
also failed to notify keeps that problem instead. A record that would pass its size bound
with the problem is written without it, so a page problem never costs the record; `alert`
still reports it and exits 1.

### Caps

Every shown value is capped, with a visible truncation mark: 256 characters for a field,
512 for a frame, 255 for a status line, and 2,048 for an opened health row's line. Each
signature lists its newest 20 reports and then `and N earlier`; Unreadable lists at most
200 files, Simulated its newest 200 dumps, Needs triage its newest 200 signatures and
bursts, and every other group its newest 200 entry rows, then `and N more`; an entry row
lists at most 20 of its signatures, and a burst row 20 of its signatures, then `and N
more`. The whole page is capped at 4 MiB, a hard bound: past it, report details (each
signature's reports and sample stack, each entry row's stack and signature list,
Unreadable's files, Simulated's dumps) are dropped group by group, Simulated first and
Ignored next, and each group that lost some says so; a group whose files or dumps went says
`N files not shown`. If that is not enough, rows go too, oldest first in the same order,
each group counting the rows it does not show and the page saying rows were left out; the
rows of Needs triage go only when no other group has one left. The session line and `--mode
sweep` still list every finding.

### It holds unscrubbed report data

The page shows report fields as crashsieve read them, before any scrubbing: process names,
paths, and frames. Keep it local, and do not attach or publish it; it is for reading on this
machine. Every untrusted value is escaped, with control, format, bidirectional, unassigned,
and invisible or blank characters (every space but the ASCII one among them) spelled out as
visible escapes, and so is every combining mark after the third in a row, so a hostile report
name cannot change what the page shows around it. A store entry's label and summary are
Markdown, so their paired `` ` `` spans show as code and their paired `**` spans (outside
code) as bold; each piece is escaped on its own, an unpaired mark stays literal, and no
other Markdown is read. To review the page's look in a browser or a page tester, use the goldens in
`samples/page/expected`, never a real page.
