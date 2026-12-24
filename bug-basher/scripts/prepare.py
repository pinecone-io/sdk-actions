"""Write the tree a probe runs against: prepare.py <repo> <ref> <out>

<out>/src holds the files committed at <ref>. <out>/deps holds the packages
that its pyproject.toml depends on, installed from wheels.

Run it in a job without `id-token: write`. It needs the network, so it runs
outside the sandbox.
"""

import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path

import sandbox
from sandbox import SandboxError

# pip builds a URL, a path or a VCS link from source even with --only-binary,
# so a dependency may only be a name, extras, a version and a marker.
NAMED_REQUIREMENT = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._-]*\s*(\[[A-Za-z0-9,._\s-]*\])?\s*([(<>=!~][^@/\\;]*)?(;.*)?"
)
WHEELS_ONLY = ("--only-binary=:all:",)


def export(repo, ref, target):
    """Extract a commit. Untracked files and .git can hold a job's credentials."""

    def git(*args):
        done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
        if done.returncode != 0:
            raise SandboxError(f"git {args[0]}: {done.stderr.decode(errors='replace').strip()}")
        return done.stdout

    commit = git("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").decode().strip()
    with tarfile.open(fileobj=io.BytesIO(git("archive", "--format=tar", commit))) as archive:
        archive.extractall(target, filter="data")


def dependencies(source):
    try:
        project = tomllib.loads((source / "pyproject.toml").read_text())["project"]
    except (OSError, KeyError, ValueError) as error:
        raise SandboxError(f"can't read [project] from pyproject.toml: {error!r}") from error
    if "dependencies" in project.get("dynamic", []):
        raise SandboxError("dependencies are dynamic, so listing them would run the PR's code")
    found = project.get("dependencies", [])
    for requirement in found:
        if not NAMED_REQUIREMENT.fullmatch(requirement):
            raise SandboxError(f"not a plain name and version: {requirement!r}")
    return found


def install(requirements, target, pip_flags=WHEELS_ONLY, docker_flags=()):
    if not requirements:
        return
    sandbox.docker(
        "run",
        "--rm",
        f"--name={sandbox.container_name('install')}",
        "--pull=never",
        "--read-only",
        "--tmpfs=/tmp",
        # Files stay owned by the caller, who has to delete them later.
        f"--user={os.getuid()}:{os.getgid()}",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        *sandbox.NO_PROXY_FLAGS,
        sandbox.mount(target, "/deps", readonly=False),
        *docker_flags,
        sandbox.image(),
        "python3",
        "-m",
        "pip",
        "install",
        "--quiet",
        "--no-cache-dir",
        "--disable-pip-version-check",
        "--target=/deps",
        *pip_flags,
        "--",
        *requirements,
        timeout=300,
    )


def prepare(repo, ref, out, **install_options):
    out = Path(out)
    source, deps = out / "src", out / "deps"
    try:
        out.mkdir(parents=True)
    except FileExistsError as error:
        raise SandboxError(f"already exists: {out}") from error
    try:
        for directory in (source, deps):
            directory.mkdir()
            directory.chmod(0o755)
        export(repo, ref, source)
        install(dependencies(source), deps, **install_options)
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise


def main(argv):
    if len(argv) != 3:
        raise SandboxError("usage: prepare.py <repo> <ref> <out>")
    if "ACTIONS_ID_TOKEN_REQUEST_TOKEN" in os.environ:
        raise SandboxError("this job can request an identity token; remove `id-token: write`")
    prepare(*argv)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except SandboxError as error:
        sys.exit(f"prepare: {error}")
