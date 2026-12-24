# sdk-actions

Shared GitHub Actions and reusable workflows for Pinecone SDK repos. Each action ships on its own release schedule, and every action follows the rules below.

## Actions

| Action | Status | Purpose |
| --- | --- | --- |
| [`bug-basher`](bug-basher/README.md) | In development | Runs small scripts against a changed SDK feature, the way a customer would, and reports what breaks. |
| `postmortem` | In development | After a merged bug fix, proposes a check that would catch its whole class of bug. |

## Layout

GitHub runs reusable workflows only from `.github/workflows/`. Action `<name>` keeps its reusable workflow there and everything else under `<name>/`.

```text
.github/workflows/postmortem.yml
postmortem/
```

## Internal references

Inside a reusable workflow, `uses: ./path` resolves against the caller's checkout, not this repo. Reference this repo's own pieces by full path instead, never `./`.

The ref is `main` on `main`, and a full commit SHA in a release.

```yaml
uses: pinecone-io/sdk-actions/postmortem/collect@main
```

## Pinning

Pin the reusable workflow to a full commit SHA, with the release tag in a trailing comment. Dependabot's `github-actions` ecosystem reads that comment and proposes bumps.

```yaml
uses: pinecone-io/sdk-actions/.github/workflows/postmortem.yml@0123456789abcdef0123456789abcdef01234567 # postmortem/v1.2.0
```

## Versioning

Each action has its own tags, `<name>/vX.Y.Z`, so a release of one action never moves another action's pins. Versions follow semantic versioning:

- **Major:** a config schema change or any new kind of write.
- **Minor:** new optional behavior or a prompt change.
- **Patch:** a bug fix.

```text
postmortem/v1.2.0
```

## Public content

This repo is public. Every file must pass the public-content scan that the `Check` workflow runs on each PR and each push to `main`.

An action that needs private content belongs in a private repo.

```yaml
- uses: pinecone-io/sdk-styleguide/actions/public-scan@<full sha>
```

## License

[Apache License 2.0](LICENSE)
