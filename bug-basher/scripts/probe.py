"""Run one script in the sandbox: probe <script.py>

BUG_BASHER_TREE     directory that prepare.py wrote (required)
BUG_BASHER_TIMEOUT  time limit in seconds (default 60)

Exits with the script's own code, 124 at the time limit, or 125 if the sandbox
failed. The settings are variables, not options, so an agent that may only run
`probe <script>` can't choose what gets mounted.
"""

import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

import sandbox
from sandbox import SandboxError

TIMED_OUT = 124
SANDBOX_FAILED = 125


def run(script, tree, limit, flags=sandbox.probe_flags, stdout=None):
    """Return the script's exit code, or TIMED_OUT."""
    # A script that isn't Python comes back in the SyntaxError, so running any
    # file would let an agent read files its own rules deny.
    if script.suffix != ".py" or script.is_symlink() or not script.is_file():
        raise SandboxError(f"not a regular .py file: {script}")
    for part in ("src", "deps"):
        if not (tree / part).is_dir():
            raise SandboxError(f"not a tree from prepare.py, no {part}/: {tree}")

    name = sandbox.container_name("probe")
    with tempfile.TemporaryDirectory(prefix="bug-basher-") as tmp:
        # The sandbox user may not be able to read the original.
        copy = Path(tmp) / "probe.py"
        shutil.copyfile(script, copy)
        copy.chmod(0o644)
        try:
            sandbox.docker(
                "create",
                f"--name={name}",
                "--init",
                "--pull=never",
                *flags(copy, tree),
                sandbox.image(),
                # Ends the container if this process is killed and can't.
                "timeout",
                "--signal=KILL",
                str(limit + 30),
                "python3",
                "/probe/probe.py",
            )
            try:
                subprocess.run(
                    ["docker", "start", "--attach", name],
                    env=sandbox.client_env(),
                    stdin=subprocess.DEVNULL,
                    stdout=stdout,
                    timeout=limit,
                )
            except subprocess.TimeoutExpired:
                return TIMED_OUT
            state = sandbox.docker(
                "inspect", "--format={{.State.Status}} {{.State.ExitCode}} {{.State.Error}}", name
            )
            status, code, *error = state.split(maxsplit=2)
            if status != "exited" or error:
                raise SandboxError(f"the script did not run: {state}")
            return int(code)
        finally:
            subprocess.run(
                ["docker", "rm", "--force", name],
                env=sandbox.client_env(),
                capture_output=True,
                timeout=60,
            )


def main(argv):
    if len(argv) != 1:
        raise SandboxError("usage: probe <script.py>")
    tree = os.environ.get("BUG_BASHER_TREE")
    if not tree:
        raise SandboxError("set BUG_BASHER_TREE to a directory that prepare.py wrote")
    try:
        limit = int(os.environ.get("BUG_BASHER_TIMEOUT", "60"))
    except ValueError:
        limit = 0
    if limit < 1:
        raise SandboxError("BUG_BASHER_TIMEOUT must be a whole number of seconds, 1 or more")

    def stop(signum, frame):
        raise SandboxError(f"stopped by signal {signum}")

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    code = run(Path(argv[0]), Path(tree), limit)
    if code == TIMED_OUT:
        print(f"probe: stopped at the {limit} second limit", file=sys.stderr)
    return code


if __name__ == "__main__":
    try:
        status = main(sys.argv[1:])
    # Python exits 1 on an uncaught error, which would read as the script's code.
    except Exception as error:
        print(f"probe: sandbox failed: {error}", file=sys.stderr)
        status = SANDBOX_FAILED
    sys.exit(status)
