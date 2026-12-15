# Release Operations

This is the one release procedure. `main` is protected, so every change reaches
it through a pull request, and `release.yml` is the only thing that publishes a
GitHub release. Nobody creates a release or a zip by hand.

A release goes through one or more release candidates (`-rc.N`) and then a
stable tag. Testers install release candidates from HACS with "Pre-releases"
enabled.

## What the tag does

Pushing a tag that matches `vX.Y.Z` or `vX.Y.Z-suffix` starts `release.yml`. It:

1. checks that the tag commit is on `main`,
2. checks that `manifest.json` has the base version (`X.Y.Z`, without the
   suffix),
3. takes the release notes from the `## [X.Y.Z]` section of `CHANGELOG.md` (a
   release candidate may have no section yet and gets a placeholder; a stable
   tag without a section fails),
4. runs the smoke and integration tests,
5. builds `luxor_living.zip` with `manifest.json` at the zip root, as HACS
   requires,
6. publishes the release. Tags with a suffix become pre-releases, plain tags
   become the latest release.

A tag cannot be reused. GitHub treats a published release as immutable, so a
broken release candidate is replaced by the next number (`-rc.2`), never by
deleting and re-pushing the tag.

## Release candidate

1. Branch from `main`: `git switch -c release/vX.Y.Z-rc.N origin/main`.
2. Change these files:
   - `custom_components/luxor_living/manifest.json`: `version` is the base
     version `X.Y.Z`.
   - `pyproject.toml`: the same version.
   - `CHANGELOG.md`: turn `## [Unreleased]` into `## [X.Y.Z] - YYYY-MM-DD` and
     add a new empty `## [Unreleased]` above it.
   - `docs/releases/RELEASE_NOTES_vX.Y.Z.md`: the notes for users, one section
     per fix or feature, with the issue number.
   - The block between `<!-- RELEASE_NOTES_START -->` and
     `<!-- RELEASE_NOTES_END -->` in `README.md`: one paragraph with the new
     version and the previous stable one.
3. Commit the changes. The dry-run script refuses a dirty working tree.
4. Run the checks locally:

   ```bash
   pre-commit run --all-files
   python -m pytest tests/ -q -m "not enable_socket"
   ./scripts/validate_readme.sh
   ./scripts/check_version_refs.sh
   ./scripts/release_automation.sh --dry-run
   ```

5. Push the branch and open the pull request yourself
   (`gh pr create --base main`). Open it as a normal user, not through a
   workflow: pull requests created with the workflow token do not start the
   required checks.
6. Wait for the four required checks (Pre-commit checks, Run Tests,
   validate-hacs, validate-hassfest), then squash merge.
7. Tag the exact merge commit of that pull request, not whatever `main` is by
   now, and push the tag:

   ```bash
   SHA=$(gh pr view <PR> --json mergeCommit -q .mergeCommit.oid)
   git fetch origin
   git tag vX.Y.Z-rc.N "$SHA"
   git push origin vX.Y.Z-rc.N
   ```

   If git cannot reach GitHub because of your SSH config, prefix the `git fetch`
   and `git push` with `GIT_SSH_COMMAND='ssh -F /dev/null'`.

8. Watch the run (`gh run list --workflow release.yml --limit 3`) and check the
   result: `gh release view vX.Y.Z-rc.N` shows `luxor_living.zip` and the
   pre-release flag.

If the candidate has a problem, fix it through a normal pull request and repeat
from step 7 with the next number. The version files stay at `X.Y.Z`.

## Test the candidate

Install it through HACS with "Pre-releases" enabled and restart Home Assistant.
Check that the integration loads, the entities appear, and the log has no
errors. If you deploy to a remote Home Assistant by hand instead, check that
`manifest.json` is directly in `custom_components/luxor_living/` and not in a
subfolder; a nested copy makes the integration fail without a clear error.

## Stable release

When a candidate has proven itself, promote it without code changes:

1. Branch `release/vX.Y.Z`. Change only the date in the CHANGELOG heading, the
   header line of `docs/releases/RELEASE_NOTES_vX.Y.Z.md` and the README release
   block. Open the pull request as above.
2. Before the merge, check that nothing else reached the code since the
   candidate. Other pull requests may have merged while you tested:

   ```bash
   git fetch origin
   git diff --stat vX.Y.Z-rc.N origin/main -- custom_components pyproject.toml .github/workflows/release.yml
   ```

   Any output means the stable release would contain code or release tooling
   nobody tested. Cut another candidate instead.

3. Squash merge. Another pull request may have merged since the check above, so
   repeat the diff against the exact merge commit before you tag:

   ```bash
   SHA=$(gh pr view <PR> --json mergeCommit -q .mergeCommit.oid)
   git fetch origin
   git diff --stat vX.Y.Z-rc.N "$SHA" -- custom_components pyproject.toml .github/workflows/release.yml
   ```

   If it prints anything, do not tag. Tag the merge commit `vX.Y.Z` as in step 7
   above and push it only when the diff is empty.

4. Check `gh release view vX.Y.Z`: zip attached, marked as latest. Check that
   the README release block shows the new version.
5. Comment on the issues the release fixes. The reporter or the maintainer
   closes them.

## Hotfix

Treat it like any other release: fix on a branch, pull request, then a patch
version (`X.Y.Z+1`) with a candidate and a stable tag. Do not rewrite or move
existing tags.

## Rules

- Never push to `main` and never force-push a tag.
- Tag only the merge commit of a release pull request. `release.yml` rejects a
  tag that is not on `main`, but a tag on an older commit runs the workflow file
  of that commit and can skip the check. Only care prevents this: a tag ruleset
  would not help, because the maintainer and the agents work with the same admin
  token. A wrong tag is visible (version gate, zip) and is replaced by the next
  candidate number.
- Never run `gh release create` or upload a zip by hand. A release without the
  zip from `release.yml` leaves an immutable tag that HACS cannot install.
- `manifest.json` carries the base version for every candidate of a release.
- `scripts/release_automation.sh` only runs in `--dry-run` mode, as a check.
  `release.yml` does the publishing.
- Keep the README release block between its two markers. CI checks that it
  mentions the manifest version.
