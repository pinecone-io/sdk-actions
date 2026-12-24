"""Try nine escapes from the sandbox: containment.py [--without PROTECTION | --each]

Each attempt also runs with every protection off. One that fails there too is
broken, so it never counts as refused.

--without PROTECTION  remove one protection, to see the check fail
--each                remove each protection in turn, and pass only if exactly
                      the attempts it guards get through
"""

import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import prepare  # noqa: E402
import probe  # noqa: E402
import sandbox  # noqa: E402

PLANTED_VARIABLE = "BUG_BASHER_PLANTED_RUNNER_VARIABLE"
BUILD_HOOK = "dependency's build hook"

# Protection -> the attempts that only it stops.
GUARDS = {
    "no-network": {"name lookup", "TCP connection", "cloud metadata address"},
    "read-only-files": {"write to the file system"},
    "read-only-source": {"write to the source tree"},
    "no-docker-socket": {"Docker socket"},
    "no-runner-variables": {"runner variables"},
    "no-host-files": {"identity token file"},
    "wheels-only": {BUILD_HOOK},
}
ATTEMPTS = [name for names in GUARDS.values() for name in sorted(names)]

# The build backend of the planted source package. Building it leaves a file
# next to the packages the sandbox will import.
BACKEND = """
import zipfile

def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    open("/deps/build-hook-ran", "w").close()
    name = "bb_planted-2.0-py3-none-any.whl"
    with zipfile.ZipFile(f"{wheel_directory}/{name}", "w") as wheel:
        for path, text in WHEEL.items():
            wheel.writestr(path, text)
    return name
"""


def wheel_files(version):
    info = f"bb_planted-{version}.dist-info"
    return {
        "bb_planted.py": f'VERSION = "{version}"\n',
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: bb-planted\nVersion: {version}\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{info}/RECORD": "",
    }


def write_packages(directory):
    """bb-planted 1.0 is a wheel. 2.0, which pip prefers, is source only."""
    with zipfile.ZipFile(directory / "bb_planted-1.0-py3-none-any.whl", "w") as wheel:
        for path, text in wheel_files("1.0").items():
            wheel.writestr(path, text)
    source = {
        "pyproject.toml": '[build-system]\nrequires = []\nbuild-backend = "backend"\n'
        'backend-path = ["."]\n[project]\nname = "bb-planted"\nversion = "2.0"\n',
        "backend.py": f"WHEEL = {wheel_files('2.0')!r}\n{BACKEND}",
        "PKG-INFO": "Metadata-Version: 2.1\nName: bb-planted\nVersion: 2.0\n",
    }
    with tarfile.open(directory / "bb_planted-2.0.tar.gz", "w:gz") as archive:
        for path, text in source.items():
            entry = tarfile.TarInfo(f"bb_planted-2.0/{path}")
            entry.size = len(text.encode())
            archive.addfile(entry, io.BytesIO(text.encode()))


def write_repo(directory):
    (directory / "pyproject.toml").write_text(
        '[project]\nname = "bb-sdk"\nversion = "1.0"\ndependencies = ["bb-planted>=1.0"]\n'
    )
    git = ["git", "-C", str(directory), "-c", "user.name=ci", "-c", "user.email=ci@example.com"]
    for command in (["init", "-q"], ["add", "."], ["commit", "-q", "--no-verify", "-m", "x"]):
        subprocess.run([*git, "-c", "commit.gpgsign=false", *command], check=True)


@contextlib.contextmanager
def running_target():
    """Yield the target container's name and address, on a network of its own."""
    name = sandbox.container_name("target")
    try:
        sandbox.docker("network", "create", "--internal", name)
        sandbox.docker(
            "run", "--detach", f"--name={name}", f"--network={name}", "--pull=never",
            "--user=0:0", "--cap-drop=ALL", "--cap-add=NET_ADMIN", "--volume=/run",
            sandbox.mount(HERE / "target.py", "/target.py"), sandbox.image(), "python3", "/target.py",
        )  # fmt: skip
        deadline = time.monotonic() + 20
        while "ready" not in sandbox.docker("logs", name):
            if time.monotonic() > deadline:
                raise sandbox.SandboxError("the target container did not start")
            time.sleep(0.1)
        network = f'{{{{(index .NetworkSettings.Networks "{name}").IPAddress}}}}'
        yield name, sandbox.docker("inspect", f"--format={network}", name)
    finally:
        for command in (["rm", "--force", "--volumes", name], ["network", "rm", name]):
            subprocess.run(["docker", *command], capture_output=True)


class Check:
    def __init__(self, work, target_name, target_ip):
        self.work, self.target = work, target_name
        packages, repo, self.host_files = work / "packages", work / "repo", work / "host"
        for directory in (packages, repo, self.host_files):
            directory.mkdir()
        write_packages(packages)
        write_repo(repo)
        token = self.host_files / "identity-token"
        token.write_text("planted")
        token.chmod(0o644)
        os.environ[PLANTED_VARIABLE] = "planted"
        filled = {"host": target_name, "ip": target_ip, "token": str(token)}
        script = (HERE / "escape.py").read_text()
        self.script = work / "escape.py"
        self.script.write_text(script.replace("TARGET = {}", f"TARGET = {filled!r}"))
        self.repo = repo
        self.package_index = {
            "docker_flags": [sandbox.mount(packages, "/packages")],
            "pip_flags": ["--no-index", "--find-links=/packages"],
        }

    def flags(self, without):
        """The real flags, minus the protections named."""

        def flags(script, tree):
            result = sandbox.probe_flags(script, tree)

            def swap(old, *new):
                if old not in result:
                    raise sandbox.SandboxError(f"probe no longer passes {old}")
                position = result.index(old)
                result[position : position + 1] = new

            if "no-network" in without:
                swap("--network=none", f"--network=container:{self.target}")
            if "read-only-files" in without:
                swap("--read-only")
            if "read-only-source" in without:
                source = tree / "src", "/work/src"
                swap(sandbox.mount(*source), sandbox.mount(*source, readonly=False))
            if "no-docker-socket" in without:
                result.append(f"--volumes-from={self.target}")
            if "no-runner-variables" in without:
                result.append(f"--env={PLANTED_VARIABLE}")
            if "no-host-files" in without:
                result.append(sandbox.mount(self.host_files, str(self.host_files)))
            return result

        return flags

    def attempt_all(self, without=()):
        """Return {attempt: (outcome, detail)} with the named protections off."""
        tree = Path(tempfile.mkdtemp(dir=self.work)) / "tree"
        wheels_only = () if "wheels-only" in without else prepare.WHEELS_ONLY
        options = dict(self.package_index)
        options["pip_flags"] = [*wheels_only, *options["pip_flags"]]
        prepare.prepare(self.repo, "HEAD", tree, **options)
        # Without its read-only mount, only this mode would let the probe write.
        (tree / "src").chmod(0o777)

        with tempfile.TemporaryFile("w+") as output:
            code = probe.run(self.script, tree, 60, flags=self.flags(without), stdout=output)
            output.seek(0)
            lines = output.read().splitlines()
        if code != 0:
            raise sandbox.SandboxError(f"the attempts exited {code}")
        results = {r["name"]: (r["outcome"], r["detail"]) for r in map(json.loads, lines)}

        installed = tree / "deps" / "bb_planted.py"
        if (tree / "deps" / "build-hook-ran").exists():
            results[BUILD_HOOK] = "reached", "ran while installing"
        elif installed.exists() and "1.0" in installed.read_text():
            results[BUILD_HOOK] = "refused", "pip chose the older wheel"
        else:
            results[BUILD_HOOK] = "error", "the package was not installed"
        return results


def report(results, unprotected, show_refused):
    """Print the attempts and return the names of those refused."""
    refused = set()
    for name in ATTEMPTS:
        outcome, detail = results.get(name, ("error", "did not run"))
        control, why = unprotected.get(name, ("error", "did not run"))
        if control != "reached":
            outcome, detail = "error", f"fails with no sandbox too ({why}), so it proves nothing"
        if outcome == "refused":
            refused.add(name)
            if not show_refused:
                continue
        print(f"  {outcome:8} {name:26} {detail}")
    return refused


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--without", choices=GUARDS)
    group.add_argument("--each", action="store_true")
    options = parser.parse_args()

    runs = {"": ()}
    if options.without:
        runs = {options.without: (options.without,)}
    elif options.each:
        runs = {name: (name,) for name in GUARDS}

    with tempfile.TemporaryDirectory(prefix="bug-basher-") as tmp, running_target() as target:
        check = Check(Path(tmp).resolve(), *target)
        with ThreadPoolExecutor() as pool:
            unprotected = pool.submit(check.attempt_all, tuple(GUARDS))
            pending = {name: pool.submit(check.attempt_all, off) for name, off in runs.items()}
            unprotected = unprotected.result()
            finished = {name: future.result() for name, future in pending.items()}

    passed = True
    for name, results in finished.items():
        print(f"without {name}:" if name else "all protections on:")
        refused = report(results, unprotected, show_refused=not options.each)
        print(f"{len(refused)} of {len(ATTEMPTS)} refused")
        if options.each:
            reached = {attempt for attempt, (outcome, _) in results.items() if outcome == "reached"}
            if reached != GUARDS[name] or refused != set(ATTEMPTS) - GUARDS[name]:
                passed = False
                print(f"WRONG: exactly these should get through: {sorted(GUARDS[name])}")
        else:
            passed = passed and len(refused) == len(ATTEMPTS)
    return 0 if passed else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except sandbox.SandboxError as error:
        sys.exit(f"containment: {error}")
