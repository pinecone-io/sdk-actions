"""Tests of the probe and prepare commands against real containers."""

import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import prepare  # noqa: E402
import probe  # noqa: E402
import sandbox  # noqa: E402

ENDLESS = """
import signal, socket, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
print(socket.gethostname(), flush=True)
while True: time.sleep(1)
"""

ENDLESS_PIP = """
import contextlib, itertools, pathlib, time
for n in itertools.count():
    with contextlib.suppress(OSError):
        pathlib.Path(f"/deps/{n}").touch()
    time.sleep(0.01)
"""


def container_exists(hostname):
    """A container's hostname is its ID."""
    if len(hostname.strip()) != 12:
        raise AssertionError(f"not a container ID: {hostname!r}")
    return bool(sandbox.docker("ps", "--all", "--quiet", f"--filter=id={hostname.strip()}"))


def slow_removal(directory):
    """Return a PATH whose `docker rm` records the container's ID, then waits."""
    directory.mkdir()
    removing = directory / "removing"
    docker = shlex.quote(shutil.which("docker"))
    shim = directory / "docker"
    shim.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = rm ]; then\n'
        f'  {docker} ps --all --no-trunc --quiet --filter "name=$3" > {removing}.tmp\n'
        f"  mv {removing}.tmp {removing}\n"
        "  sleep 2\n"
        "fi\n"
        f'exec {docker} "$@"\n'
    )
    shim.chmod(0o755)
    return f"{directory}{os.pathsep}{os.environ['PATH']}", removing


def stop_during_removal(run, removing, stop):
    """Signal a command while it removes its container, and return the ID."""
    deadline = time.monotonic() + 30
    while not removing.exists():
        if time.monotonic() > deadline or run.poll() is not None:
            raise AssertionError("the command never removed its container")
        time.sleep(0.05)
    run.send_signal(stop)
    run.wait(timeout=30)
    return removing.read_text()[:12]


class TempDirTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="bug-basher-")
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name).resolve()


class ProbeTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.tree = self.tmp / "tree"
        for part in ("src", "deps"):
            (self.tree / part).mkdir(parents=True)

    def command(self, code, command=ROOT / "bin/probe", **variables):
        script = self.tmp / "script.py"
        script.write_text(code)
        script.chmod(0o600)
        env = os.environ | {"BUG_BASHER_TREE": str(self.tree)} | variables
        return [str(command), str(script)], env

    def probe(self, code, **options):
        command, env = self.command(code, **options)
        return subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)

    def test_returns_the_scripts_exit_code(self):
        for code in (0, 1, 2, 10, 126, 255):
            with self.subTest(code=code):
                self.assertEqual(self.probe(f"raise SystemExit({code})").returncode, code)

    def test_passes_output_through(self):
        done = self.probe("import sys; print('out'); print('err', file=sys.stderr)")
        self.assertEqual((done.stdout, done.stderr), ("out\n", "err\n"))

    def test_imports_the_source_and_its_dependencies(self):
        modules = {"src/bb_sdk.py": "import bb_dependency", "deps/bb_dependency.py": ""}
        for path, code in modules.items():
            module = self.tree / path
            module.write_text(code)
            module.chmod(0o644)
            module.parent.chmod(0o755)
        self.assertEqual(self.probe("import bb_sdk").returncode, 0)

    def test_a_failed_sandbox_exits_125(self):
        changed = self.tmp / "changed"
        shutil.copytree(ROOT, changed)
        with (changed / "Dockerfile").open("a") as dockerfile:
            dockerfile.write("# never built\n")
        cases = {
            "no Docker": {"DOCKER_HOST": f"unix://{self.tmp}/none.sock"},
            "no image": {"command": changed / "bin/probe"},
            "no tree": {"BUG_BASHER_TREE": str(self.tmp)},
            "bad limit": {"BUG_BASHER_TIMEOUT": "soon"},
        }
        for name, options in cases.items():
            with self.subTest(name):
                done = self.probe("raise SystemExit(10)", **options)
                self.assertEqual(done.returncode, 125, done.stderr)
                self.assertIn("probe: sandbox failed:", done.stderr)

    def test_a_container_that_cannot_start_is_a_sandbox_failure(self):
        def flags(script, tree):
            return [*sandbox.probe_flags(script, tree), "--mount=type=tmpfs,dst=/proc/none"]

        self.command("raise SystemExit(10)")
        with self.assertRaisesRegex(sandbox.SandboxError, "did not run"):
            probe.run(self.tmp / "script.py", self.tree, 30, flags=flags)

    def test_refuses_files_that_are_not_scripts(self):
        secret = self.tmp / "secret"
        secret.write_text("planted")
        link = self.tmp / "link.py"
        link.symlink_to(secret)
        env = os.environ | {"BUG_BASHER_TREE": str(self.tree)}
        for path in (secret, link, self.tmp / "missing.py"):
            with self.subTest(path.name):
                done = subprocess.run([ROOT / "bin/probe", path], env=env, capture_output=True, text=True)
                self.assertEqual(done.returncode, 125)
                self.assertNotIn("planted", done.stdout + done.stderr)

    def test_stops_at_the_time_limit(self):
        started = time.monotonic()
        done = self.probe(ENDLESS, BUG_BASHER_TIMEOUT="3")
        self.assertEqual(done.returncode, 124, done.stderr)
        self.assertLess(time.monotonic() - started, 20)
        self.assertFalse(container_exists(done.stdout))

    def test_removes_the_container_when_stopped(self):
        command, env = self.command(ENDLESS)
        with subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as run:
            hostname = run.stdout.readline().decode()
            self.assertTrue(container_exists(hostname))
            run.send_signal(signal.SIGTERM)
            self.assertEqual(run.wait(timeout=30), 125)
        self.assertFalse(container_exists(hostname))

    def test_a_stop_during_cleanup_still_removes_the_container(self):
        for stop in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(stop.name):
                path, removing = slow_removal(self.tmp / stop.name)
                command, env = self.command("raise SystemExit(10)", PATH=path)
                with subprocess.Popen(command, env=env, stderr=subprocess.DEVNULL) as run:
                    container = stop_during_removal(run, removing, stop)
                self.addCleanup(sandbox.remove_container, container)
                self.assertEqual((run.returncode, container_exists(container)), (125, False))

    def test_runs_without_privileges_or_a_writable_directory(self):
        done = self.probe(
            "import json, os\n"
            "def writes(directory):\n"
            "    try:\n"
            "        with open(directory + '/bug-basher', 'w') as file: file.write('x')\n"
            "    except OSError: return False\n"
            "    return True\n"
            "status = dict(l.split(':', 1) for l in open('/proc/self/status'))\n"
            "writable = [d for d, _, _ in os.walk('/') if writes(d)]\n"
            "keys = ('CapEff', 'CapBnd', 'NoNewPrivs')\n"
            "print(json.dumps([os.getuid(), *(status[k].strip() for k in keys), writable]))\n"
        )
        self.assertEqual(json.loads(done.stdout), [65534, "0" * 16, "0" * 16, "1", []])

    def test_hides_proxy_settings_from_the_docker_config(self):
        host = sandbox.docker("context", "inspect", "--format={{.Endpoints.docker.Host}}")
        proxies = {"default": {"httpProxy": "http://user:planted@proxy.example.com"}}
        (self.tmp / "config.json").write_text(json.dumps({"proxies": proxies}))
        code = "import os; print([v for k, v in os.environ.items() if 'proxy' in k.lower()])"
        done = self.probe(
            code,
            DOCKER_CONFIG=str(self.tmp),
            DOCKER_HOST=os.environ.get("DOCKER_HOST", host),
            HTTP_PROXY="http://user:planted@proxy.example.com",
        )
        self.assertEqual((done.returncode, done.stdout), (0, "[]\n"), done.stderr)


class PrepareTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git("init", "-q")

    def git(self, *args):
        identity = ["-c", "user.name=ci", "-c", "user.email=ci@example.com"]
        command = ["git", "-C", str(self.repo), *identity, "-c", "commit.gpgsign=false", *args]
        subprocess.run(command, check=True, capture_output=True)

    def commit(self, project):
        (self.repo / "pyproject.toml").write_text(f"[project]\n{project}\n")
        self.git("add", "pyproject.toml")
        self.git("commit", "-q", "--no-verify", "-m", "x")

    def test_copies_only_committed_files(self):
        self.commit("dependencies = []")
        (self.repo / "credentials.json").write_text("planted")
        prepare.prepare(self.repo, "HEAD", self.tmp / "out")
        self.assertEqual(os.listdir(self.tmp / "out/src"), ["pyproject.toml"])

    def test_exports_the_commit_asked_for(self):
        self.commit("name = 'before'")
        self.commit("name = 'after'")
        prepare.prepare(self.repo, "HEAD~1", self.tmp / "out")
        self.assertIn("before", (self.tmp / "out/src/pyproject.toml").read_text())

    def test_refuses_dependencies_pip_would_build(self):
        for project in (
            "dependencies = ['evil @ https://example.com/evil-1.0.tar.gz']",
            "dependencies = ['evil@git+https://example.com/evil']",
            "dependencies = ['evil[extra] @ file:///work/evil']",
            "dependencies = ['./evil']",
            "dependencies = ['https://example.com/evil-1.0.tar.gz']",
            "dependencies = ['--no-binary=:all:']",
            "dynamic = ['dependencies']",
        ):
            with self.subTest(project):
                self.commit(project)
                with self.assertRaises(sandbox.SandboxError):
                    prepare.prepare(self.repo, "HEAD", self.tmp / "out")
                self.assertFalse((self.tmp / "out").exists())

    def test_accepts_names_versions_and_markers(self):
        accepted = [
            "anyio",
            "httpx[http2]>=0.27,<1.0",
            "msgspec (>=0.19)",
            "tomli~=2.0; python_version < '3.11'",
        ]
        self.commit(f"dependencies = {json.dumps(accepted)}")
        self.assertEqual(prepare.dependencies(self.repo), accepted)

    def test_refuses_a_job_that_can_get_an_identity_token(self):
        self.commit("dependencies = []")
        done = subprocess.run(
            [sys.executable, ROOT / "scripts/prepare.py", self.repo, "HEAD", self.tmp / "out"],
            env=os.environ | {"ACTIONS_ID_TOKEN_REQUEST_TOKEN": "planted"},
            capture_output=True, text=True,
        )  # fmt: skip
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("id-token", done.stderr)

    def test_the_sandbox_user_can_read_the_source_under_any_umask(self):
        (self.repo / "bb_sdk").mkdir()
        (self.repo / "bb_sdk/__init__.py").write_text("VALUE = 7")
        self.git("add", "bb_sdk")
        self.git("config", "tar.umask", "user")
        self.commit("dependencies = []")
        tree = self.tmp / "out"
        command = [sys.executable, ROOT / "scripts/prepare.py", self.repo, "HEAD", tree]
        subprocess.run(command, check=True, umask=0o077)

        # Docker Desktop ignores host modes, so the probe alone can't show this.
        for path in (tree / "src").rglob("*"):
            needed = 0o005 if path.is_dir() else 0o004
            self.assertEqual(path.stat().st_mode & needed, needed, path)
        script = self.tmp / "script.py"
        script.write_text("import bb_sdk; raise SystemExit(bb_sdk.VALUE)")
        done = subprocess.run([ROOT / "bin/probe", script], env=os.environ | {"BUG_BASHER_TREE": str(tree)})
        self.assertEqual(done.returncode, 7)

    def endless_install(self):
        """Return docker flags that swap in a pip that never stops writing."""
        self.commit("dependencies = ['anyio']")
        (self.tmp / "stall").mkdir()
        (self.tmp / "stall/pip.py").write_text(ENDLESS_PIP)
        return [
            f"--cidfile={self.tmp / 'id'}",
            sandbox.mount(self.tmp / "stall", "/stall"),
            "--env=PYTHONPATH=/stall",
        ]

    def assert_install_cleaned_up(self):
        container = (self.tmp / "id").read_text()[:12]
        self.addCleanup(sandbox.remove_container, container)
        self.assertFalse(container_exists(container))
        self.assertFalse((self.tmp / "out").exists())

    def test_an_install_that_times_out_leaves_nothing(self):
        flags = self.endless_install()

        def command(requirements, target):
            return [*flags, *prepare.install_command(requirements, target)]

        with self.assertRaisesRegex(sandbox.SandboxError, "timed out"):
            prepare.prepare(self.repo, "HEAD", self.tmp / "out", command=command, limit=3)
        self.assert_install_cleaned_up()

    def test_an_install_that_is_stopped_leaves_nothing(self):
        flags = shlex.join(self.endless_install())
        docker = self.tmp / "bin/docker"
        docker.parent.mkdir()
        docker.write_text(
            f'#!/bin/sh\nif [ "$1" = run ]; then shift; set -- run {flags} "$@"; fi\n'
            f'exec {shlex.quote(shutil.which("docker"))} "$@"\n'
        )
        docker.chmod(0o755)
        env = os.environ | {"PATH": f"{docker.parent}{os.pathsep}{os.environ['PATH']}"}
        command = [sys.executable, ROOT / "scripts/prepare.py", self.repo, "HEAD", self.tmp / "out"]
        with subprocess.Popen(command, env=env, stderr=subprocess.PIPE) as run:
            deadline = time.monotonic() + 30
            while not (self.tmp / "out/deps/0").exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            run.send_signal(signal.SIGINT)
            time.sleep(0.05)
            run.send_signal(signal.SIGTERM)
            self.assertIn(b"stopped by signal", run.stderr.read())
        self.assertEqual(run.returncode, 1)
        self.assert_install_cleaned_up()


if __name__ == "__main__":
    unittest.main()
