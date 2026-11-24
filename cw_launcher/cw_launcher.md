# cw_launcher

The one place crashkeep's, crashsieve's, and devicepull's installs ask whether their
LaunchAgent starts through the stably signed launcher app, and how. It is a library, not a
command: it has no command line, and nothing in it turns an input into an output.

## Why it exists

launchd keys a LaunchAgent's launch constraint on its program. When that program is a
virtual environment's interpreter, which a package manager signs ad hoc, the constraint
keys on the interpreter's code hash, and the next interpreter upgrade stops the agent from
launching. Started through a launcher app with a stable signing identity, the agent is
keyed on that identity instead, which survives upgrades.

The launcher, and the client that asks it whether it is healthy (`launcher_client`), live
in the author's source tree under `utilities/stable_launcher/` and do not ship with
crashwarden. So this module is the only part that ships: a short loader that finds the
client by location, or finds nothing. A published copy finds nothing, and always installs
the direct form.

## Which launcher, in the author's source tree

Crashwarden's own: the `stable_launcher` profile `crashwarden` (`PROFILE`), whose app is
Crashwarden Launcher (bundle id `local.crashwarden.launcher`), drawn with crashsieve's teal
tile (`projects/crashwarden/crashsieve/icon/tile.svg`). Its files are
`utilities/stable_launcher/profiles/crashwarden/layout.json` and `allowlist.json`, and the
allowlist holds crashkeep, crashsieve, and devicepull alone; the tree's general launcher
holds none of them. macOS gives a privacy grant to one app, so this keeps the grants
crashwarden's scripts need (Firefox's and Discord's data) with crashwarden's own commands.
Every `locate` call names the profile, and a refusal's reinstall fix reads
`stable_launcher.py --profile crashwarden install`.

## The three answers

`launcher_program(script, script_args, *, run, executable, prefix, base_prefix)` gives
the agent's ProgramArguments:

| The tree | The answer |
| --- | --- |
| Holds the client, on macOS, and the launcher answers healthy | The launcher form, `[launcher, "--python", python, "--script", script, "--", *script_args]` |
| Holds the client, but the launcher is present and not healthy | Raises `LauncherRefused`, whose text is the client's refusal sentence; install prints `ERROR: <refusal>`, exits `2`, and writes nothing. The sentence ends with one of two fixes: reinstall the launcher, or, when its allowlist did not hold the pair, re-run from the checkout the launcher was installed from |
| No client found, or not macOS | None: the caller renders its direct form, `[python, script, *script_args]`, unchanged |

The re-run ending is also what a script added to the launcher's allowlist after the
launcher was last installed gets, since the allowlist lives in the installed, signed app;
there the fix is to reinstall the launcher first, then the agent.

The interpreter in the launcher form is the client's spelling of `executable`: inside a
virtual environment (`prefix` differs from `base_prefix`) it is `<prefix>/bin/python`,
the spelling the launcher's allowlist holds; outside one it is `executable` unchanged, so
the launcher refuses it loudly. `script` is passed as given, so each caller hands it with
every symlink resolved, the form the allowlist names. The launcher passes every `XDG_`
variable to its child, so an agent started through it reads the same config and state
folders it would read started directly.

The client's one `locate` call runs through `run`, the caller's `launchd_agent`-shaped run
seam (argv and a timeout in, a completed process out), adapted to the client's shape. A
test answers it with a fake, so no suite reaches the launcher's own command or launchd.

## How the client is found

Never by an import statement. `launcher_client()` looks under one root only, with no
search upward: the folder as many levels above this module as its source-tree path
(`_LAYOUT`, `projects/crashwarden/cw_launcher/cw_launcher.py`) has parts, taken only when
this module sits at exactly that path under it and that folder holds `.git` (a folder in a
primary checkout, a file in a linked worktree). The client is then looked up in
`<root>/utilities/stable_launcher/src` alone, so a same-named module elsewhere on
`sys.path` is never taken for it. Off macOS nothing is imported at all.

Finding the client is not enough to load it. The client runs as you, and its answer goes
into the LaunchAgent's plist, so a tree another local account can write must never supply
it: a checkout cloned under a shared or temporary folder could otherwise find a planted
`.git` and client one level above it. So the root, every folder from it down to the
client's (`utilities`, `stable_launcher`, `src`), `launcher_client.py` itself (a regular
file), and the launcher CLI the client runs, `utilities/stable_launcher/stable_launcher.py`,
when it is there, must each be owned by the current user and writable by neither group nor
others, judged with `lstat` so a symlinked component counts as untrusted. Any one failing
gives the direct form, and nothing is loaded. An absent CLI is the client's to answer (the
direct form), so it is not a refusal here.

The client is then loaded without the import system: its source is read, without following
a link, from the file just judged, compiled, and run in a fresh module registered as
`launcher_client`. The opened file is judged again through its descriptor (`fstat`), by
the same test as its path (yours, writable by no one else, a regular file), so the bytes
compiled are provably those of a file that passed: one swapped in after the path was
judged gives the direct form, and nothing runs. An import would prefer a cached `.pyc` in `src/__pycache__` whose
recorded mtime and size match the source, and nothing judges that cache, so a planted one
would run as you; read this way, the cache's contents and mode cannot matter, and no
bytecode is written. `sys.path` is left as it was, and a module of the same name already
loaded from elsewhere is replaced, never returned.

The launcher CLI's bytecode caches are not trusted either. The CLI imports its `src/`
siblings (`launcher_status`, `launcher_install`, and the rest) and other `utilities/`
folders through the import system, which would take a planted `.pyc` in any of their
`__pycache__` folders just as it would the client's. So the run seam starts the CLI with
`-B` and `-X pycache_prefix=<folder>`, the folder a fresh, empty, owner-only temporary one
made for that call and removed after it: Python then neither reads nor writes any
`__pycache__` beside the sources, and compiles each module the CLI imports from source.
The flags go right after the interpreter; the rest of the client's command is passed as
given.

What the check does not cover, by design: the CLI's own imports, its `src/` siblings and
the other `utilities/` folders it reaches, are trusted as the source tree's own source
files. A stranger cannot create any of them under a root and folders that only you can
write, so they matter only where your own files were already left writable to others.
The CLI itself is judged because it is the one file the client runs directly, and judging
it costs one `lstat`. The cache guarantee covers that CLI process only: in the source
tree, crashkeep, crashsieve, and devicepull put `utilities/` folders and this one on their
own import path and read those folders' bytecode caches like any import. A published copy
searches its own clone alone, so there the same caches are the clone's own.

A published copy keeps this module at `<root>/cw_launcher/cw_launcher.py`, which is not
that path, so it gets the direct form. Only a copy placed at `<X>/projects/crashwarden/`
matches the layout; there the form depends on whether `<X>` holds `.git` and
`utilities/stable_launcher/src/launcher_client.py`, as in the source tree.

## How the commands reach it

crashkeep's `ck_libs`, crashsieve's `cs_libs`, and devicepull's `dp_libs` each name
`cw_launcher` in their library tables, so their bounded searches find this folder beside
the commands' own folders in both layouts.

## Tests

`test_cw_launcher.py` builds a throwaway checkout per case, with `.git` and a stub client at
the source tree's layout, and points the module's location into it: the loader's
refusals (a location off the layout, no `.git`, no client file, a same-named module
elsewhere, not macOS, and an untrusted tree: a root or folder writable by others, a client
owned by another account through an injected `lstat` or uid, or a symlinked folder or
file, each proven never loaded because the planted client raises when run) and all three
answers, with the profile the client is asked for. `tests/test_cw_launcher_cache.py`,
folded into its run, reuses its checkout for what the client may run beyond its judged
source: a launcher CLI writable by others or symlinked is refused, and a planted `.pyc`,
first shown to run under an ordinary import, is never run by the loader whatever its cache
folder's mode, and a client swapped in after it was judged, or whose opened file another
account owns, is never run either. Nor is one planted beside a module a stand-in CLI imports from `src/`,
first shown to run when that CLI is started plainly, and then never run when the CLI is
started through the run seam, whose private cache folder is shown owner-only, empty, and
removed after the call, even one that times out. In the first file, one class repeats the answers through a copy of the tree's real client, and another loads the
tree's real `crashwarden` profile through `launcher_layout` (its identity, its tile, and an
allowlist holding its `crashkeep.py` probe); each skips where the tree holds none.

```bash
python cw_launcher/test_cw_launcher.py
```
