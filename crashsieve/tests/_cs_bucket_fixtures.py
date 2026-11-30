"""An invented archive for the bucket suites: reports of three kinds, a claim, a bad claim.

Every process, tool, and bucket name is made up. The archive holds a wild pair (one burst),
one `lab_` report, one report a claim covers, one build-probe report, a broken report, a
simulated dump, a good claim, and a claim that refuses to parse.
"""

from __future__ import annotations

import json
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_buckets  # noqa: E402 - needs the library path installed above
from _cs_dump_fixtures import dump_bytes  # noqa: E402 - as above
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above
from cs_minidump import SIMULATED_CODE  # noqa: E402 - as above

T0 = "2021-03-04 05:06:07.0000 +0000"
T1 = "2021-03-04 05:07:00.0000 +0000"
T2 = "2021-03-04 06:00:00.0000 +0000"
T3 = "2021-03-04 07:00:00.0000 +0000"
LAB_FRAMES = (("libsample.dylib", "sample_alloc"),)
CLAIMED_FRAMES = (("libsample.dylib", "sample_copy"),)
PROBE_FRAMES = (("libsample.dylib", "sample_probe"),)
#: The link the good claim lends its report.
CLAIM_LINK = "bug_reports/example-package/"

RULES_TEXT = """
[[rule]]
bucket = "lab"
display = "quiet"
process = "lab_*"

[[rule]]
bucket = "build"
display = "silent"
process = "probe_*"

[[rule]]
bucket = "agent"
display = "quiet"
responsible = ["ExampleAgent"]

[[rule]]
bucket = "fuzz"
display = "headline"
claimed = true
"""

RULES = cs_buckets.parse_buckets(RULES_TEXT)


def _claim(**over: object) -> bytes:
    """A claim covering the claimed report, with `over` laid over it."""
    claim: dict[str, object] = {
        "format": 1,
        "producer": "example-tool",
        "process": "claimedproc",
        "pid": 303,
        "started": "2021-03-04T06:30:00+00:00",
        "ended": "2021-03-04T06:59:30+00:00",
        "bucket": "fuzz",
        "link": CLAIM_LINK,
    }
    claim.update(over)
    return json.dumps(claim).encode()


def write_archive(root: Path) -> None:
    """Write the invented archive into `root`, in one month folder."""
    month = root / "2021-03"
    write_report(month, "a.ips", report_bytes(time=T0, pid=101))
    write_report(month, "b.ips", report_bytes(time=T1, pid=102))
    write_report(
        month,
        "c.ips",
        report_bytes("lab_reader", time=T2, frames=LAB_FRAMES, pid=202),
    )
    write_report(
        month,
        "d.ips",
        report_bytes("claimedproc", time=T3, frames=CLAIMED_FRAMES, pid=303),
    )
    write_report(
        month,
        "e.ips",
        report_bytes("probe_one", time=T3, frames=PROBE_FRAMES, pid=404),
    )
    write_report(month, "broken.ips", b"not a report\n")
    write_report(month, "sim.dmp", dump_bytes(code=SIMULATED_CODE))
    write_report(month, "d.claim.json", _claim())
    write_report(month, "bad.claim.json", _claim(pid="303"))
