# ips_scrub samples

An invented crash report, built by hand to the `.ips` shape, and the two files the tool makes
from it. Nothing here came from a real machine: the UUIDs are zero-padded, the home folder is
`/Users/<sample-user>`, and the names are made up.

| File | What it is |
| --- | --- |
| `demo.ips` | The input: identifiers in place, a home path in two fields, a per-user temp path in the region text, one top-level key no keep-list knows (`newFieldFromALaterMacOS`), and one unknown key inside the kept `osVersion` (`newNestedField`). |
| `demo-scrubbed.ips` | What `--mode scrub` writes from it. |
| `demo-excerpt.txt` | What `--mode excerpt` writes from the scrubbed file. |

Run from the `ips_scrub` folder, the one holding `ips_scrub.py`, with Python 3.12 or later,
writing into a scratch folder:

```bash
out=$(mktemp -d "${TMPDIR:-/tmp}/ips_scrub.XXXXXX")
python ips_scrub.py --mode scrub \
    --ips samples/demo.ips --out "$out/demo-scrubbed.ips"
python ips_scrub.py --mode excerpt \
    --ips "$out/demo-scrubbed.ips" --out "$out/demo-excerpt.txt"
diff "$out/demo-scrubbed.ips" samples/demo-scrubbed.ips
diff "$out/demo-excerpt.txt" samples/demo-excerpt.txt
python ips_scrub.py --mode check --ips samples/demo.ips
```

Expected:

- the scrub exits 0 and prints two lines, naming
  `unknown key body.osVersion.newNestedField redacted` and
  `unknown key body.newFieldFromALaterMacOS redacted`;
- the excerpt exits 0;
- both `diff` commands print nothing;
- the last command, the check on the unscrubbed input, exits 1 and prints one
  `<file>: <location>: <reason>` line per finding, the file named as the command gave it,
  among them
  `body.userID: outside the keep-list and not redacted` and
  `body.procPath: home path survives`.

In `demo-scrubbed.ips`, every identifier reads `"<redacted>"`, `roots_installed` keeps its
value, `procPath` and the first image's path read `<home>/*/demo_tool`, and the region text
names `<temp-dir>/demo_volume/libdemo.dylib`.
