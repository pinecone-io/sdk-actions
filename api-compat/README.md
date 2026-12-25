# API compatibility check

Internal tooling for SDK maintainers. It lists what a change does to an SDK's public API and says which differences break callers.

The driver, `compare.py`, is the same for every SDK. It finds the revisions, runs the repo's own *engine* on them, writes the report and sets the exit code. The engine knows the language.

It needs git and Python 3.11 or later, and no token.

## Compare two revisions

Run it from inside the SDK repo:

```sh
python3 path/to/api-compat/compare.py --from v4.1.0 --to HEAD --baseline v4.1.0 --summary report.md
```

| Option | Meaning |
| --- | --- |
| `--from`, `--to` | The old and new revisions. A tag the clone doesn't have comes from the publishing repository. |
| `--baseline` | A release tag. It decides which differences count, as [below](#how-the-baseline-is-used). |
| `--fail-on-breaking` | Exit 1 when there is a breaking row. |
| `--acknowledged` | A maintainer accepted the breaking rows, so they don't fail the run. |
| `--summary`, `--json` | Files to write the report and the rows to. |
| `--annotations` | Print a GitHub annotation for each breaking and review row. |

| Exit code | When |
| --- | --- |
| 0 | The comparison ran and nothing fails it. |
| 1 | The comparison ran, and a breaking row or a stale accepted entry fails it. |
| 2 | The comparison couldn't run. The summary says why, and no JSON is written. |

## Compare a release line with its last release

A *release line* is a major version series such as `4.x`, listed in the SDK repo's `.github/release-lines.toml`:

```toml
[lines."4.x"]
branch = "main"
```

```sh
python3 path/to/api-compat/compare.py --release --line 4.x --to HEAD \
    --release-version 4.2.0 --accepted api-compat/accepted-4.x.txt --summary report.md
```

The baseline is the line's highest `vX.Y.Z` tag in the publishing repository. Prereleases don't count. A line with no final tag uses the highest one of the major version before it.

| Option | Meaning |
| --- | --- |
| `--release-version` | The version being published. With the baseline's major version, a breaking row fails the run unless it is accepted. With a higher one, breaking rows pass and are listed for the migration guide. Leave it out to report only. |
| `--accepted` | The accepted breaks, one `name - reason` per line. A line that starts with `#` is a comment. An entry that matches no row fails the run, so empty the file after each release. |

Each row names the first commit on the line's first-parent history that introduced it: the row is there at that commit and wasn't at the one before. A row reads `unattributed` when no commit is known to have introduced it. Either it was there before that history starts and never went away, or it first showed up right after a commit that couldn't be compared and never went away and came back.

Finding those commits needs a full clone with its files, so check out with `fetch-depth: 0` and no `filter`. It runs the engine once per commit until every row is explained. A row that was already there before the history starts makes it check every commit.

## Use it in a workflow

The composite action finds a pull request's commits and baseline, runs the comparison, writes the report to the job summary and uploads the rows as `api-compat-<number>`. [`action.yml`](action.yml) describes the inputs.

```yaml
name: api-compat
on:
  pull_request_target:
    types: [opened, edited, reopened, synchronize, ready_for_review, labeled, unlabeled]
permissions: {}
concurrency:
  group: api-compat-${{ github.event.pull_request.number }}
  cancel-in-progress: true
jobs:
  api-compat:
    name: api-compat
    runs-on: ubuntu-latest
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@<full sha>
        with:
          persist-credentials: false
      # Install what the engine needs here, with caching off.
      - uses: pinecone-io/sdk-actions/api-compat@<full sha>
        with:
          fail-on-breaking: true
```

Without `fail-on-breaking`, the action only reports breaking rows.

Under `pull_request_target` the checkout holds the default branch. The config, the engine and its rules therefore come from there, and a pull request can't change the check that judges it. Never check out the pull request in this job. The action fetches its commits as git objects and doesn't check them out.

| Pull request | Old side | New side |
| --- | --- | --- |
| GitHub's test merge joins its latest commit to the current tip of its base branch | The merge's first parent | The test merge |
| It has conflicts, or the test merge is of an older commit, an older base or another base branch | The merge base | The latest commit |

The action annotates each breaking and review row at its line on the new side. A removed declaration points at its old line and names the old commit. A row without a position is annotated without a line. A breaking row that fails the run is an error, and every other annotation is a warning. GitHub shows only the first ten errors and the first ten warnings of a step, so breaking rows come first and the summary has them all.

The baseline comes from the release line whose `branch` is the pull request's base. If no line has that branch, the default branch's line is used. The `breaking-change` label acknowledges the breaking rows.

For a release, check out the default branch with its full history, and name the commit being published:

```yaml
      - uses: actions/checkout@<full sha>
        with:
          ref: ${{ github.event.repository.default_branch }}
          fetch-depth: 0
          persist-credentials: false
      - uses: pinecone-io/sdk-actions/api-compat@<full sha>
        with:
          release-line: 4.x
          release-to: <the commit being published>
          release-version: 4.2.0
          accepted: api-compat/accepted-4.x.txt
```

The engine, the config, the list of release lines and the accepted breaks come from that checkout. An older line's branch may have no copy of them, or an old one, and the action never reads it. Without `release-to`, the action compares `HEAD`.

## Configure a repo

`api-compat/config.toml`, in the SDK repo:

```toml
engine = ["scripts/engine.sh"]
publishing_repository = "acme/widgets"
cannot_see = ["Files a program imports directly, not through the package root."]
```

| Key | Meaning |
| --- | --- |
| `engine` | The engine's command and arguments. A path is relative to the root of the repo. |
| `publishing_repository` | The public repository where releases and tags are made. |
| `error_contracts` | Optional. The error contract file, relative to the root of the repo. |
| `cannot_see` | Optional. Changes this repo's engine misses, added to the list that ends every report. |

The config and the engine come from the files checked out, never from the revisions being compared.

## Record which errors callers can match

A method's signature rarely says which errors callers can match, so an engine can't see that change. An error contract file records it, one probe per line, and the driver compares the old and new versions as text:

```text
Client.get [no arguments] :: ArgumentError > WidgetError > Error
Client.list [no arguments] :: unguarded
http 404 :: NotFoundError > WidgetError > Error
```

Before ` :: ` is the probe's name: a method, then the situation in square brackets. After it are the tokens a caller can match. `unguarded` marks a failure the SDK didn't raise on purpose. A line that starts with `#` is a comment. A test in the SDK repo should keep the file current.

A malformed or duplicate line ends the run with exit 2. So does either of these names:

- One that an engine could print, such as `Client.get` or `Map<K, V>.get`. A name must end in a situation, as `Client.get [no arguments]` does, or be two or more plain words with a number among them, such as `http 404`. A plain word has only letters, digits, hyphens and underscores.
- One that contains ` - `, which ends a name in an accepted-breaks file.

| Old line compared with the new one | Class |
| --- | --- |
| Every old token is still there | compatible |
| An old token is missing | breaking |
| The line is gone, and so is the method | No row. The engine's row for the method covers it. |
| The old line reads `unguarded`, and it changed or is gone | compatible |
| Any other line is gone: its method remains, or it names no method | breaking |
| The line is new | compatible |

These rows sit in the same tables as the engine's. Their rule starts with `error-contract/`, which an engine can't use:

| Rule | When |
| --- | --- |
| `error-contract/lost` | The line changed and an old token is missing. |
| `error-contract/changed` | The line changed in any other way, or its old version reads `unguarded`. |
| `error-contract/removed` | The line is gone. |
| `error-contract/added` | The line is new. |

Write a method exactly as the repo's engine prints it, package included. To tell that a method is gone, the driver looks for a `breaking` or `review` row with an `old` declaration and an empty `new` one, named after the method or what holds it. What holds a method is the part of its name before a `.` or a `#`: `widgets.Store` holds both `widgets.Store.fetch` and `widgets.Store#fetch(List)`. With another spelling, removing the method gives an extra breaking row for each of its deleted lines.

A baseline or an old side from before the file existed gives a note in the report and no error rows.

## Write an engine

The driver runs `<engine> OLD_DIR NEW_DIR` from the root of the repo. Both are absolute paths to exported source trees, each holding the files committed at one revision.

An engine must:

- Print a JSON array of rows to stdout. Print `[]` when nothing differs.
- Exit 0 whenever the comparison ran, whatever it found.
- Exit with any other code when it couldn't run, for example because a tree doesn't compile. Use 2 by convention, and explain on stderr.
- Never execute anything in either tree, and never write to one. A pull request controls what is in them.
- Print the same rows for the same trees. The driver sorts them.

Every row has these keys. Each value is a string, except for the two positions:

| Key | Meaning |
| --- | --- |
| `name` | The public name that changed, such as `Client.get`. The driver matches rows to the baseline and to accepted entries by name, so spell it the same for every pair of trees. |
| `rule` | The kind of change, such as `removed`. `--release` finds a row's commit by `name` and `rule` together. |
| `class` | `breaking`, `review` or `compatible`. |
| `old` | The declaration on the old side, or empty if the name isn't declared there. |
| `new` | The declaration on the new side, or empty if the name isn't declared there. |
| `detail` | One sentence for the reader, or empty. |
| `old_position` | Optional. Where the old side declares the name, or null. |
| `new_position` | Optional. Where the new side declares the name, or null. |

A position is an object with `file`, a path relative to the root of the tree with `/` between its parts, and `line`, counted from 1. It isn't part of what identifies a row, so rows that differ only in position count as one. A declaration that only moved must give no row.

```json
[
  {
    "name": "Client.get",
    "rule": "removed",
    "class": "breaking",
    "old": "def get(self, id: str) -> Item",
    "new": "",
    "detail": "",
    "old_position": {"file": "src/client.py", "line": 42},
    "new_position": null
  }
]
```

| Class | When |
| --- | --- |
| `breaking` | Code written against the old side can stop compiling, linking or matching an error, or the same call can send a different request. |
| `review` | It might, depending on use, or the engine can't tell. |
| `compatible` | Neither. |

A row with a missing or unknown key, an empty `name` or `rule`, a `rule` that starts with `error-contract/`, any other `class` or a position outside the tree ends the run with exit 2. So does output that isn't a JSON array.

The driver may run the engine more than once, on different pairs of trees. It removes variables that start with `ACTIONS_`, `GH_`, `GITHUB_` or `INPUT_` from the engine's environment.

## How the baseline is used

The driver compares `--from` with `--to`, then the baseline with `--to`, and matches the two by `name`:

| Differences between the baseline and `--to`, for that name | A row between `--from` and `--to` |
| --- | --- |
| None | Dropped and counted. |
| All `compatible` | Kept. A `breaking` row becomes a `review` row, because code written against the release still works. |
| Any `breaking` or `review` | Kept as it is. |

The rule isn't matched. It describes an edit, so the same new declaration can have one rule against `--from` and another against the baseline.

## How revisions are read

Each revision is exported with `git archive` into an empty temporary directory:

- The export holds what is committed. A revision's `.gitattributes` can't hide a file, rewrite it or start a filter.
- A path or symlink that leaves the directory ends the run with exit 2.
- No exported file is executable.
- A submodule is an empty directory.

Fetched objects go to a temporary repository, so your clone and its tags don't change.

A shallow or partial clone works when comparing the two sides of a change. `--release` needs a full clone with its files: a shallow clone ends the run with exit 2, and in a partial clone a commit whose files are missing can't be compared. A revision that isn't a published tag is read from the clone alone, so the clone must already have its files.

## Test

```sh
python3 -m unittest discover -s api-compat/tests -t api-compat
```
