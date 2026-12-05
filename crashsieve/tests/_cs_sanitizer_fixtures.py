"""The sanitizer contract's test vectors, and invented sanitizer reports and sidecars.

The vectors are read from `samples/sanitizer/vectors.md`. The vectors table is the
contract's own: each row names a case file in that folder and its expected program, kind
and frames (JSON strings in code spans) and signature, or the exact refusal reason. Every report and sidecar built here is invented, and every source path in
one is under `/<build>/`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

#: The contract's sample folder: the case files and `vectors.md`.
SAMPLES = Path(__file__).resolve().parents[1] / "samples" / "sanitizer"
#: The heading the vectors table sits under, and the next section's.
_CASES_HEADING = "## The cases"
_NEXT_HEADING = "## "
#: A table cell separator; no cell in the table holds a pipe.
_CELL = re.compile(r"\s*\|\s*")
_SPAN = re.compile(r"`(.*)`", re.DOTALL)
_REFUSED = "refused:"
#: The case count the vectors table states; a test asserts every row is read.
CASE_COUNT = 50


@dataclass(frozen=True)
class Vector:
    """One row of the vectors table: a case and what every implementation must give it."""

    case: str
    sidecar: bool
    #: The expected program, kind, frames and signature; None for a refused case.
    program: str | None
    kind: str | None
    frames: tuple[str, ...] | None
    signature: str | None
    #: The exact refusal reason; None for an accepted case.
    refused: str | None

    @property
    def report(self) -> Path:
        """The case's report file."""
        return SAMPLES / f"{self.case}.sanitizer"


def _span(cell: str) -> str:
    """The text inside a cell's code span."""
    match = _SPAN.search(cell)
    assert match is not None, cell
    return match.group(1)


def _string(cell: str) -> str | None:
    """A cell's code span decoded as a JSON string, or None for `-`."""
    if cell == "-":
        return None
    value = json.loads(_span(cell))
    assert isinstance(value, str), cell
    return value


def _strings(cell: str) -> tuple[str, ...] | None:
    """A cell's code span decoded as a JSON array of strings, or None for `-`."""
    if cell == "-":
        return None
    value = json.loads(_span(cell))
    assert isinstance(value, list) and all(isinstance(v, str) for v in value), cell
    return tuple(value)


def _vector(cells: list[str]) -> Vector:
    """One table row's cells as a Vector."""
    case, sidecar, program, kind, frames, signature = cells[:6]
    refused = _span(signature) if signature.startswith(_REFUSED) else None
    return Vector(
        case=_span(case),
        sidecar=sidecar == "yes",
        program=_string(program),
        kind=_string(kind),
        frames=_strings(frames),
        signature=None if refused is not None else _span(signature),
        refused=refused,
    )


def load_vectors() -> list[Vector]:
    """Every case row of the table under "The cases", in order."""
    text = (SAMPLES / "vectors.md").read_text(encoding="utf-8")
    section = text.split(_CASES_HEADING, 1)[1].split("\n" + _NEXT_HEADING, 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("| `")]
    return [_vector(_CELL.split(row.strip().strip("|").strip())) for row in rows]


#: An invented AddressSanitizer report: two frames, a source location each.
REPORT = (
    "==1==ERROR: AddressSanitizer: heap-buffer-overflow on address 0x1\n"
    "    #0 0x100003f2c in read_cell /<build>/src/cell.c:4:2\n"
    "    #1 0x100003e10 in main /<build>/src/main.c:9:5\n"
    "SUMMARY: AddressSanitizer: heap-buffer-overflow /<build>/src/cell.c:4:2\n"
)
#: REPORT's signed frames and kind.
REPORT_FRAMES = ("read_cell", "main")
REPORT_KIND = "heap-buffer-overflow"


def report_with_frames(*frames: str, number_from: int = 0) -> str:
    """An invented report whose frame lines hold `frames` as their text, numbered on."""
    lines = [
        f"    #{number_from + i} 0x{0x1000 + i:x} in {frame}\n"
        for i, frame in enumerate(frames)
    ]
    return (
        "==1==ERROR: AddressSanitizer: stack-overflow on address 0x1\n"
        + "".join(lines)
        + "SUMMARY: AddressSanitizer: stack-overflow\n"
    )


def write_pair(
    folder: Path, name: str, report: bytes, sidecar: bytes | None = None
) -> Path:
    """Write `name` holding `report` into `folder`, and `<name>.json` when given."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(report)
    if sidecar is not None:
        (folder / f"{name}.json").write_bytes(sidecar)
    return path


def sidecar_json(**fields: object) -> bytes:
    """A sidecar holding `schema` 1 and `fields`, as compact JSON."""
    return json.dumps({"schema": 1, **fields}).encode("utf-8")
