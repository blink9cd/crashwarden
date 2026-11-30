"""Tag each signature with its bucket, from the rules file and the archived claims.

A report's bucket comes from `cs_buckets.assign`, with the bucket a matching claim asked
for (`cs_claims.claim_for`); a matched claim also lends its link. A signature takes the
most visible bucket among its reports, by `cs_buckets.DISPLAYS` order, so one wild report
keeps a signature it shares with lab runs on the headline. Among equally visible buckets
the first report's that carries a claim link wins, so a tie never loses the link; with no
link among them, the first report's. Known beats bucket: the store's verdicts are applied
by the renderers, never here.

cs_row imports the shared `ips_parse` library, so the caller installs it through
`cs_libs.install` before importing this module.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import cs_buckets
import cs_claims
from cs_buckets import Bucket, Rules
from cs_config import SieveConfig
from cs_row import Row

#: Each display's place, most visible first.
_RANK = {name: rank for rank, name in enumerate(cs_buckets.DISPLAYS)}


def display_rank(display: str) -> int:
    """`display`'s place in `cs_buckets.DISPLAYS`: 0 is the most visible."""
    return _RANK[display]


def row_bucket(row: Row, rules: Rules, claims: Sequence[cs_claims.Claim]) -> Bucket:
    """One report's bucket; a matched claim lends its link."""
    claim = cs_claims.claim_for(row, claims)
    bucket = cs_buckets.assign(
        row, rules, claim_bucket=None if claim is None else claim.bucket
    )
    if claim is not None and claim.link:
        return Bucket(bucket.name, bucket.display, claim.link)
    return bucket


def signature_buckets(
    groups: Mapping[str, Sequence[Row]],
    rules: Rules,
    claims: Sequence[cs_claims.Claim],
) -> dict[str, Bucket]:
    """Each signature's most visible report bucket, so a shared crash never hides.

    `groups` maps each signature ID to its reports, at least one each.
    """
    tagged: dict[str, Bucket] = {}
    for signature, rows in groups.items():
        buckets = [row_bucket(row, rules, claims) for row in rows]
        # A linked bucket sorts before an unlinked one of the same rank, and min keeps
        # the first of equal keys, which is the tie rule.
        tagged[signature] = min(
            buckets, key=lambda b: (display_rank(b.display), not b.link)
        )
    return tagged


def rules_for(config: SieveConfig) -> Rules:
    """The rules file the config names, or no rules.

    :raises cs_buckets.BucketsError: the file cannot be read, or is refused.
    """
    return cs_buckets.load_buckets(config.buckets)
