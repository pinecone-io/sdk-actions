import json

from tests.fixture import RepositoryTest


class ReleaseTest(RepositoryTest):
    def setUp(self):
        super().setUp()
        lines = self.clone / ".github/release-lines.toml"
        lines.parent.mkdir()
        lines.write_text('schema = 1\n[lines."4.x"]\nbranch = "main"\n[lines."5.x"]\nbranch = "next"\n')
        self.release("v4.1.0", "get: f()\nlist: f()\n")

    def start_line(self):
        """Give the clone the baseline's history, without its tag."""
        self.git("fetch", "--quiet", str(self.published), "main")
        self.git("update-ref", "refs/heads/main", "FETCH_HEAD")

    def compare_release(self, *arguments, line="4.x"):
        return self.compare("--release", "--line", line, "--to", "main", *arguments)

    def accept(self, text):
        path = self.directory / "accepted.txt"
        path.write_text(text)
        return "--accepted", str(path)


class ReleaseRule(ReleaseTest):
    def setUp(self):
        super().setUp()
        self.start_line()
        self.commit("list: f()\n")

    def test_same_major_version_needs_an_accepted_entry(self):
        entry = self.accept("# name - reason\n\nget - replaced by list - see the notes\n")
        self.assertEqual(self.compare_release("--release-version", "4.2.0"), 1)
        self.assertEqual(self.compare_release("--release-version", "4.2.0-rc.1"), 1)
        self.assertEqual(self.compare_release("--release-version", "4.2.0", *entry), 0)
        summary = self.summary.read_text()
        self.assertIn("### Breaking (0)", summary)
        self.assertIn("### Accepted (1)", summary)
        self.assertIn("replaced by list - see the notes", summary)

    def test_byte_order_mark_in_the_accepted_file_changes_nothing(self):
        entry = self.accept("\ufeffget - replaced by list\n")
        self.assertEqual(self.compare_release("--release-version", "4.2.0", *entry), 0)

    def test_higher_major_version_passes_and_lists_the_rows(self):
        self.assertEqual(self.compare_release("--release-version", "5.0.0"), 0)
        self.assertIn("### Breaking, needs a migration-guide entry (1)", self.summary.read_text())

    def test_stale_entry_fails_every_version_and_is_named(self):
        entry = self.accept("get - r\ngone - r\n")
        for version in ([], ["--release-version", "4.2.0"], ["--release-version", "5.0.0"]):
            with self.subTest(version):
                self.assertEqual(self.compare_release(*entry, *version), 1)
                self.assertIn("### Stale accepted entries\n\n- <code>gone</code>\n", self.summary.read_text())
                self.assertEqual(json.loads(self.json.read_text())["stale_accepted"], ["gone"])

    def test_without_a_version_breaking_rows_only_report(self):
        self.assertEqual(self.compare_release(), 0)
        self.assertIn("### Breaking (1)", self.summary.read_text())

    def test_unusable_input_cannot_run(self):
        cases = {
            "no reason": self.accept("get\n"),
            "no file": ("--accepted", "missing.txt"),
            "bad version": ("--release-version", "next"),
            "empty version": ("--release-version", ""),
            "option of the other mode": ("--acknowledged",),
            "empty --from": ("--from", ""),
            "empty --baseline": ("--baseline", ""),
        }
        for label, arguments in cases.items():
            with self.subTest(label):
                self.assertEqual(self.compare_release(*arguments), 2)
        self.assertEqual(self.compare_release(line="6.x"), 2)


class FirstErrorContract(ReleaseTest):
    def test_malformed_file_cannot_run(self):
        self.configure(extra='error_contracts = "errors.txt"\n')
        self.start_line()
        api = {"api.txt": "get: f()\nlist: f()\n"}
        self.commit(api | {"errors.txt": "get [x] :: A\n"})
        self.assertEqual(self.compare_release("--release-version", "4.2.0"), 0)
        self.assertEqual(self.rows(), [])
        self.assertIn("v4.1.0 has no errors.txt, so", self.summary.read_text())
        self.commit(api | {"errors.txt": "get :: A\n"})
        self.assertEqual(self.compare_release("--release-version", "4.2.0"), 2)
        self.assertIn("add a situation in square brackets", self.log)


class OlderLine(ReleaseTest):
    """The revision being released brings its own copy of the settings, or none."""

    def test_settings_come_from_the_checkout(self):
        self.start_line()
        stale = {
            ".github/release-lines.toml": '[lines."3.x"]\nbranch = "main"\n',
            "api-compat/config.toml": 'engine = ["false"]\npublishing_repository = "acme/gone"\n',
        }
        for label, settings in {"no settings": {}, "stale settings": stale}.items():
            with self.subTest(label):
                self.commit({"api.txt": "list: f()\n"} | settings)
                self.assertEqual(self.compare_release("--release-version", "4.2.0"), 1, self.log)
                self.assertEqual(self.rows(), [("get", "removed", "breaking")])
                self.assertEqual(self.compare_release(line="3.x"), 2)
                self.assertIn("doesn't list the line 3.x", self.log)


class Attribution(ReleaseTest):
    def commits(self):
        rows = json.loads(self.json.read_text())["rows"]
        return {row["name"]: row["commit"] and row["commit"]["id"] for row in rows}

    def test_each_row_names_its_commit(self):
        self.start_line()
        first = self.commit("get: f()\n", subject="drop | list (#12)")
        self.commit("get: !\n")
        self.commit("get: f()\nput: f()\n")
        last = self.commit("put: f()\n")
        self.assertEqual(self.compare_release(), 0)
        self.assertEqual(self.commits(), {"get": last, "list": first, "put": None})
        summary = self.summary.read_text()
        self.assertIn("1 unattributed. Commits in between that couldn't be compared: 1.", summary)
        self.assertIn(f"<code>{first[:12]} drop &#124; list (&#35;12)</code>", summary)
        self.assertIn("<code>unattributed</code>", summary)

    def test_lost_error_names_the_commit_that_lost_it(self):
        self.configure(extra='error_contracts = "errors.txt"\n')
        files = {"api.txt": "get: f()\n", "errors.txt": "get [x] :: A > B\n"}
        self.release("v4.2.0", files)
        self.start_line()
        self.commit(files | {"errors.txt": "get [x] :: N > A > B\n"})
        last = self.commit(files | {"errors.txt": "get [x] :: N > B\n"})
        self.assertEqual(self.compare_release(), 0)
        self.assertEqual(self.rows(), [("get [x]", "error-contract/lost", "breaking")])
        self.assertEqual(self.commits(), {"get [x]": last})

    def test_carriage_return_in_a_subject_stays_in_the_subject(self):
        self.start_line()
        first = self.commit("get: f()\n", subject="drop\rlist")
        self.commit("get: f()\nput: f()\n")
        self.assertEqual(self.compare_release(), 0)
        rows = json.loads(self.json.read_text())["rows"]
        commits = {row["name"]: row["commit"] for row in rows}
        self.assertEqual(commits["list"], {"id": first, "subject": "drop\rlist"})

    def test_change_walked_back_gives_no_row(self):
        self.start_line()
        self.commit("list: f()\nput: f()\n")
        self.commit("get: f()\nlist: f()\n")
        self.assertEqual(self.compare_release("--release-version", "4.2.0"), 0)
        self.assertEqual(self.rows(), [])

    def test_baseline_commit_that_the_branch_does_not_contain(self):
        self.start_line()
        self.release("v4.2.0", "get: f()\nlist: f()\nput: f()\n")
        self.commit("get: f()\nlist: f()\n", subject="unrelated")
        new = self.commit("get: f()\nput: f()\n")
        self.compare_release()
        self.assertEqual(json.loads(self.json.read_text())["baseline"]["name"], "v4.2.0")
        self.assertEqual(self.commits(), {"list": new})

    def test_unrelated_history_is_unattributed(self):
        self.commit("get: f()\n")
        self.compare_release()
        self.assertEqual(self.commits(), {"list": None})

    def test_merged_work_names_the_merge(self):
        self.start_line()
        base = self.head(self.clone)
        self.commit("get: f()\n", subject="on a side branch")
        tree = self.git("rev-parse", "main^{tree}")
        merge = self.git("commit-tree", tree, "-p", base, "-p", "main", "-m", "merge")
        self.git("update-ref", "refs/heads/main", merge)
        self.compare_release()
        self.assertEqual(self.commits(), {"list": merge})

    def test_shallow_clone_cannot_run(self):
        self.start_line()
        self.commit("get: f()\n")
        self.git("fetch", "--quiet", "--depth=1", str(self.published), "main")
        self.assertEqual(self.compare_release(), 2)
        self.assertIn("shallow", self.log)
