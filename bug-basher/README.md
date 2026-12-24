# Bug Basher

Tries a changed SDK feature the way a customer would, by running small scripts called probes. A probe imports code from a pull request, so it runs in a sandbox.

This folder holds the sandbox. It needs Docker and Python 3.12 or later.

## Run a probe

```sh
make -C bug-basher image

# In a job without `id-token: write`:
python3 bug-basher/scripts/prepare.py path/to/clone <ref> path/to/tree

export BUG_BASHER_TREE=path/to/tree
bug-basher/bin/probe my_probe.py
```

`prepare.py` copies the files committed at `<ref>` and installs the dependencies listed in `pyproject.toml`. It installs wheels only, because building a package from source runs that package's code. It refuses a dependency given as a URL or a path, which pip would build anyway.

The sandbox puts the repo's root on Python's import path. A package kept under `src/` isn't supported yet.

| `probe` exits | When |
| --- | --- |
| the script's own code | The script ran. |
| 124 | The script reached the time limit: 60 seconds, or `BUG_BASHER_TIMEOUT`. |
| 125 | The sandbox failed. The reason is on stderr. |

A script can exit 124 or 125 too, so don't use those codes in a probe.

## What a probe can't do

- **Network:** it has only its own loopback interface.
- **Files:** it can't write any, not even in `/tmp` or `/dev/shm`. `tempfile` and `multiprocessing` locks fail.
- **Host:** it sees none of the caller's variables, and only three things from the host: the source, the dependencies and its own script.
- **Privileges:** it runs as an unprivileged user with no capabilities.

Its output is still untrusted.

## Check the sandbox

`make -C bug-basher check` runs all three cases:

| `CASE=` | What it does |
| --- | --- |
| `containment` | Tries nine escapes and prints `9 of 9 refused`. |
| `controls` | Removes each protection in turn. Exactly the attempts it guards must get through. |
| `commands` | Tests exit codes, the time limit and `prepare.py`. |

To see the check fail, remove one protection. This prints `8 of 9 refused`:

```sh
make -C bug-basher check CASE=containment WITHOUT=wheels-only
```
