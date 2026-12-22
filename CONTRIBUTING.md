# Contributing

Thanks for helping with the LUXORliving integration. These rules keep reviews
short and releases predictable. The technical setup (environment, tests,
pre-commit) is in the [Developer Guide](docs/DEVELOPER_GUIDE.md).

## Before you start

- **Bugs:** open an issue with your Home Assistant version, the integration
  version and the `custom_components.luxor_living` log around the problem.
- **Features and larger changes:** open an issue first and describe what you
  want to change. A short agreement on the approach saves a rewrite later.
- **Small fixes** (typos, an obvious one-line bug) can go straight to a pull
  request.

## One topic per pull request

- A pull request does one thing: one fix or one feature. Helper scripts,
  unrelated refactoring or documentation for something else go into their own
  pull request.
- Branch from the current `main` and name the branch `feature/<name>`,
  `fix/<name>` or `docs/<name>`.
- Fill in the pull request template: what changes, why, and how you tested it.
  Link the issue (`Refs #123`).
- If a change gets too big, split it into several pull requests that each work
  on their own, and close the pull request they replace.

## During review

- Keep the scope fixed. A new idea that comes up during review becomes a new
  issue or a follow-up pull request, not another commit in the running one.
- Answer or resolve every review thread. `main` only accepts a merge when all
  threads are resolved and the four required checks are green.
- Rebase on `main` when it has moved on, especially before the final review.
- Push fixes as new commits. The pull request is squash merged, so the history
  of the branch does not matter.

## Releases

- The maintainer merges and tags. Nobody pushes to `main` directly.
- Every release goes through release candidates (`-rc.N`) that testers install
  from HACS with beta versions shown. The stable tag contains exactly the code
  of the last candidate. The steps are in
  [Release operations](docs/RELEASE_OPERATIONS.md).
- Bug fixes go into the next patch release (`1.3.x`). New features go into the
  next minor release (`1.4.0`), after the current release is stable. A feature
  is not added to a release that is already in its candidate phase.

## What never goes into the repository

- Personal data: `.lxp` project files, mails from users, and override or
  template YAML from support cases. In issues and pull requests, describe the
  problem without names or copied mail text.
- Vendor material: the Theben product catalog, the LUXORliving API documentation
  and the ETS product database (`.knxprod`).
- Credentials, tokens and IP addresses of real installations.

## Questions

Ask in the issue or the pull request. A draft pull request is fine when you want
early feedback on an approach.
