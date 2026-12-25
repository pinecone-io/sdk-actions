import base64
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from driver.errors import CannotRun
from driver.pull_request import PullRequest, _credentials
from tests.fixture import RepositoryTest

COMMAND = Path(__file__).parents[1] / "pull_request.py"


class PullRequestRevisions(RepositoryTest):
    """`self.host` holds the pull request, and `self.clone` is a checkout of it."""

    def setUp(self):
        super().setUp()
        self.host = self.directory / "host"
        self.host.mkdir()
        self.git("init", "--quiet", repository=self.host)
        self.git("config", "--global", f"url.file://{self.host}.insteadOf", "https://github.com/acme/host.git")
        self.git("config", "--global", "protocol.version", "2")
        self.release("v4.1.0", "get: f()\n")
        self.release("v5.0.0", "get: f()\n")

        self.base = self.commit("get: f()\n", self.host)
        self.proposed = self.commit("get: f()\nput: f()\n", self.host)
        self.git("update-ref", "refs/pull/7/head", self.proposed, repository=self.host)
        self.git("update-ref", "refs/heads/main", self.base, repository=self.host)
        self.tip = self.commit("get: f()\nlist: f()\n", self.host)

        lines = self.clone / ".github/release-lines.toml"
        lines.parent.mkdir()
        lines.write_text('[lines."5.x"]\nbranch = "main"\n[lines."4.x"]\nbranch = "release-4.x"\n')

    def merge_into(self, first, second):
        tree = self.git("rev-parse", f"{second}^{{tree}}", repository=self.host)
        merge = self.git("commit-tree", tree, "-p", first, "-p", second, "-m", "merge", repository=self.host)
        self.git("update-ref", "refs/pull/7/merge", merge, repository=self.host)
        return merge

    def outputs(self, base="main", labels=(), checkout_depth=1):
        if checkout_depth:
            self.git("fetch", "--quiet", f"--depth={checkout_depth}", "https://github.com/acme/host.git", "main")
        event = {
            "pull_request": {"number": 7, "base": {"ref": base}, "labels": [{"name": name} for name in labels]},
            "repository": {"default_branch": "main"},
        }
        (self.directory / "event.json").write_text(json.dumps(event))
        output = self.directory / "output"
        output.write_text("")
        environment = self.environment | {
            "GITHUB_EVENT_PATH": str(self.directory / "event.json"),
            "GITHUB_OUTPUT": str(output),
            "GITHUB_REPOSITORY": "acme/host",
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_STEP_SUMMARY": str(self.summary),
            "TOKEN": "secret",
        }
        result = subprocess.run([sys.executable, str(COMMAND)], cwd=self.clone, env=environment, capture_output=True)
        self.log = result.stderr.decode()
        self.code = result.returncode
        return dict(line.split("=", 1) for line in output.read_text().splitlines())


class Sides(PullRequestRevisions):
    def test_current_test_merge(self):
        self.git("update-ref", "refs/heads/main", self.base, repository=self.host)
        merge = self.merge_into(self.base, self.proposed)
        outputs = self.outputs()
        self.assertEqual((outputs["old"], outputs["new"]), (self.base, merge), self.log)
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no"), "")
        self.assertEqual(
            self.compare("--from", outputs["old"], "--to", outputs["new"], "--baseline", outputs["baseline"]), 0
        )
        self.assertEqual(self.rows(), [("put", "added", "compatible")])

    def test_conflicts_leave_no_test_merge(self):
        outputs = self.outputs()
        self.assertEqual((outputs["old"], outputs["new"]), (self.base, self.proposed), self.log)

    def test_test_merge_of_an_older_head(self):
        self.merge_into(self.tip, self.base)
        outputs = self.outputs()
        self.assertEqual((outputs["old"], outputs["new"]), (self.base, self.proposed), self.log)

    def test_test_merge_of_an_older_base(self):
        self.merge_into(self.base, self.proposed)
        outputs = self.outputs()
        self.assertEqual((outputs["old"], outputs["new"]), (self.base, self.proposed), self.log)

    def test_test_merge_of_another_base(self):
        self.merge_into(self.tip, self.proposed)
        self.git("update-ref", "refs/heads/release-4.x", self.base, repository=self.host)
        outputs = self.outputs("release-4.x")
        self.assertEqual((outputs["old"], outputs["new"]), (self.base, self.proposed), self.log)

    def test_full_clone_stays_full(self):
        self.merge_into(self.tip, self.proposed)
        self.git("fetch", "--quiet", "https://github.com/acme/host.git", "main")
        self.assertIn("old", self.outputs(checkout_depth=0), self.log)
        self.assertEqual(self.git("rev-parse", "--is-shallow-repository"), "false")

    def test_unrelated_history_cannot_run(self):
        tree = self.git("rev-parse", f"{self.proposed}^{{tree}}", repository=self.host)
        orphan = self.git("commit-tree", tree, "-m", "orphan", repository=self.host)
        self.git("update-ref", "refs/pull/7/head", orphan, repository=self.host)
        self.assertEqual(self.outputs(), {})
        self.assertEqual(self.code, 2)
        self.assertIn("couldn't run", self.summary.read_text())


class Settings(PullRequestRevisions):
    def test_baseline_follows_the_base_branch(self):
        self.git("update-ref", "refs/heads/release-4.x", self.base, repository=self.host)
        self.git("update-ref", "refs/heads/feature", self.base, repository=self.host)
        for base, baseline in {"main": "v5.0.0", "release-4.x": "v4.1.0", "feature": "v5.0.0"}.items():
            with self.subTest(base):
                self.assertEqual(self.outputs(base)["baseline"], baseline, self.log)

    def test_label_acknowledges(self):
        self.assertEqual(self.outputs(labels=["bug"])["acknowledged"], "false")
        self.assertEqual(self.outputs(labels=["bug", "breaking-change"])["acknowledged"], "true")


class ReleaseLine(unittest.TestCase):
    def test_ambiguous_or_missing_branch_cannot_run(self):
        pull_request = PullRequest(7, "main", "main", False)
        shared = {"4.x": {"branch": "main"}, "5.x": {"branch": "main"}}
        for lines in (shared, {"4.x": {"branch": "old"}}, {"4.x": {}}):
            with self.subTest(lines), self.assertRaises(CannotRun):
                pull_request.line(lines)

    def test_other_events_cannot_run(self):
        with self.assertRaises(CannotRun):
            PullRequest.from_event({"repository": {}})


class Credentials(RepositoryTest):
    def setUp(self):
        super().setUp()
        self.saved = "AUTHORIZATION: basic saved"
        self.git("config", "http.https://github.com/.extraheader", self.saved)
        existing = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "test.existing", "GIT_CONFIG_VALUE_0": "kept"}
        with mock.patch.dict(os.environ, existing):
            self.environment |= existing | _credentials("https://github.com", "secret")

    def test_token_replaces_the_header_a_checkout_saves(self):
        url = "https://github.com/acme/host.git"
        header = self.git("config", "--get-urlmatch", "http.extraheader", url)
        scheme, encoded = header.rsplit(" ", 1)
        self.assertEqual((scheme, base64.b64decode(encoded)), ("AUTHORIZATION: basic", b"x-access-token:secret"))
        sent = self.git("config", "--get-all", "http.https://github.com/.extraheader").split("\n")
        self.assertEqual(sent, [self.saved, "", header])
        self.assertEqual(self.git("config", "test.existing"), "kept")

    def test_token_goes_to_no_other_host(self):
        result = subprocess.run(
            ["git", "config", "--get-urlmatch", "http.extraheader", "https://example.com/acme/host.git"],
            cwd=self.clone,
            env=self.environment,
            capture_output=True,
        )
        self.assertEqual((result.returncode, result.stdout), (1, b""))
