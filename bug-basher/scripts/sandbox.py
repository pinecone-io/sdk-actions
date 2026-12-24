"""The sandbox image and the Docker flags that isolate a probe.

Run as a script, it builds the image.
"""

import contextlib
import hashlib
import os
import signal
import subprocess
import sys
import uuid
from pathlib import Path

DOCKERFILE = Path(__file__).resolve().parent.parent / "Dockerfile"

# Docker copies proxy settings, which can hold a password, from the user's
# Docker config into every container. Naming a variable that is unset here
# keeps it unset in the container too.
PROXY_VARIABLES = [
    name
    for upper in ("HTTP_PROXY", "HTTPS_PROXY", "FTP_PROXY", "NO_PROXY", "ALL_PROXY")
    for name in (upper, upper.lower())
]
NO_PROXY_FLAGS = [f"--env={name}" for name in PROXY_VARIABLES]


class SandboxError(Exception):
    """The sandbox failed, as opposed to the code running inside it."""


def image():
    """Tag by content, so a changed Dockerfile can't run on an old image."""
    digest = hashlib.sha256(DOCKERFILE.read_bytes()).hexdigest()[:12]
    return f"bug-basher-sandbox:{digest}"


def container_name(kind):
    return f"bug-basher-{kind}-{uuid.uuid4().hex[:12]}"


def client_env():
    return {k: v for k, v in os.environ.items() if k not in PROXY_VARIABLES}


def docker(*args, timeout=60):
    """Run a docker command and return its output, or raise SandboxError."""
    try:
        done = subprocess.run(
            ["docker", *args],
            env=client_env(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SandboxError(f"docker {args[0]}: {error}") from error
    if done.returncode != 0:
        raise SandboxError(f"docker {args[0]}: {(done.stderr or done.stdout).strip()}")
    return done.stdout.strip()


def remove_container(name):
    # A stop signal waits until the container is gone. It then raises here,
    # outside the suppress, so the caller still reports the stop.
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM})
    try:
        with contextlib.suppress(SandboxError):
            docker("rm", "--force", name)
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)


def raise_when_stopped():
    """Turn the first signal into a SandboxError, and let the cleanup finish."""

    def stop(signum, frame):
        for each in (signal.SIGTERM, signal.SIGINT):
            signal.signal(each, signal.SIG_IGN)
        raise SandboxError(f"stopped by signal {signum}")

    for each in (signal.SIGTERM, signal.SIGINT):
        signal.signal(each, stop)


def mount(source, target, readonly=True):
    source = str(Path(source).resolve())
    if "," in source or '"' in source:
        raise SandboxError(f"can't mount a path with a comma or quote: {source}")
    return f"--mount=type=bind,src={source},dst={target}" + (",readonly" if readonly else "")


def probe_flags(script, tree):
    """The flags that contain a probe."""
    return [
        "--network=none",
        "--read-only",
        # --read-only leaves /dev/shm writable. This removes it.
        "--ipc=none",
        "--user=65534:65534",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=256",
        "--memory=2g",
        "--memory-swap=2g",
        # Endless output would otherwise fill the host's disk.
        "--log-driver=none",
        *NO_PROXY_FLAGS,
        mount(tree / "src", "/work/src"),
        mount(tree / "deps", "/work/deps"),
        mount(script, "/probe/probe.py"),
    ]


def build_image():
    docker("build", "--quiet", "--tag", image(), str(DOCKERFILE.parent), timeout=300)


if __name__ == "__main__":
    try:
        build_image()
    except SandboxError as error:
        sys.exit(f"sandbox: {error}")
    print(image())
