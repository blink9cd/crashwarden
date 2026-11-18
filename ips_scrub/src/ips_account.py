"""The names of the account running the tool, which the leftover check searches for.

The environment alone is not enough: ``LOGNAME`` and ``USER`` can be unset, stale or set
by hand, and a full name or a renamed home folder is a name too. So the names are the union
of the account database's login name, the last component of the home folder, every
environment variable ``getpass`` consults, and each word of two or more characters of the
account's full name. :func:`account_names` takes each source as an argument, so tests can
state them; :func:`current_account_names` reads them from this process.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path

#: The variables ``getpass.getuser`` reads, in its order.
ENV_NAMES = ("LOGNAME", "USER", "LNAME", "USERNAME")
#: An initial alone matches ordinary text; a word of two or three characters is kept and
#: matched as a whole word by the check, like a short login name.
MIN_FULL_NAME_WORD = 2
_WORD_BREAK = re.compile(r"\W+")


def account_names(
    entry: tuple[str, str] | None, environ: Mapping[str, str], home: Path
) -> tuple[str, ...]:
    """Every name of the account, once each, in source order.

    *entry* is the account database's ``(login name, full name)``, or None when there is
    none; *environ* the environment; *home* the home folder.
    """
    login, full_name = entry if entry is not None else ("", "")
    names = [login, home.name]
    names += [environ.get(key, "") for key in ENV_NAMES]
    names += [
        word for word in _WORD_BREAK.split(full_name) if len(word) >= MIN_FULL_NAME_WORD
    ]
    return tuple(dict.fromkeys(name for name in names if name))


def passwd_entry() -> tuple[str, str] | None:
    """This process's ``(login name, full name)`` from the account database, if any."""
    if sys.platform == "win32":  # pragma: no cover - no account database module there
        return None
    import pwd  # POSIX only, so imported past the platform check

    try:
        record = pwd.getpwuid(os.getuid())
    except KeyError:
        return None
    return record.pw_name, record.pw_gecos


def current_account_names() -> tuple[str, ...]:
    """The names of the account running this process."""
    return account_names(passwd_entry(), os.environ, Path.home())
