# Contributing

Thanks for helping with the LUXORliving integration. These rules keep reviews
short and releases predictable. The technical setup (environment, tests,
pre-commit) is in the [Developer Guide](docs/DEVELOPER_GUIDE.md).

The project is maintained by one person in their spare time. A review can take a
few days.

## Before you start

- **Bugs:** use the
  [bug report form](https://github.com/phismith91/luxorliving/issues/new?template=bug_report.yml).
  It asks for the versions and the log the maintainer needs.
- **Features and larger changes:** use the
  [feature request form](https://github.com/phismith91/luxorliving/issues/new?template=feature_request.yml)
  first and describe what you want to change. A short agreement on the approach
  saves a rewrite later.
- **Small fixes** (typos, an obvious one-line bug) can go straight to a pull
  request.

## One topic per pull request

- A pull request does one thing: one fix or one feature. Helper scripts,
  unrelated refactoring or documentation for something else go into their own
  pull request.
- Branch from the current `main` and name the branch `feature/<name>`,
  `fix/<name>` or `docs/<name>`.
- Write the title as `feat: …`, `fix: …` or `docs: …`. The pull request is
  squash merged, so the title becomes the commit message on `main`.
- Fill in the pull request template: what changes, why, and how you tested it.
  Link the issue (`Refs #123`).
- If a change gets too big, split it into several pull requests that each work
  on their own, and close the pull request they replace.

## Code

- Keep each module to its job. REST calls to the IP1 live in `rest_client.py`,
  the KNX connection in `knx_gateway.py`, LXP parsing in `lxp_parser.py`, the
  setup dialog in `config_flow.py`, and entity behavior in the platform files.
  The [architecture overview](docs/ARCHITECTURE_OVERVIEW.md) shows how they fit
  together.
- Async code only (no `asyncio.run()` and no blocking I/O in the event loop),
  type hints on public functions, Home Assistant entity attributes as `_attr_*`.
- New behavior comes with a test. A bug fix comes with a test that fails without
  the fix. See [Tests](docs/TESTS.md).
- Prefer the smallest change that solves the problem. Ask before you add a new
  dependency.
- Say how you tested: on a real IP1 gateway, or only in simulation mode and with
  the test suite. Changes to the REST client or the KNX connection should be
  tried on real hardware.

## During review

- Keep the scope fixed. A new idea that comes up during review becomes a new
  issue or a follow-up pull request, not another commit in the running one.
- Answer or resolve every review thread. `main` only accepts a merge when all
  threads are resolved and the four required checks are green.
- Rebase on `main` when it has moved on, especially before the final review.
- Push fixes as new commits. The history of the branch does not matter, because
  the pull request is squash merged.

## Using AI tools

AI tools are welcome, and the maintainer uses them too. You are responsible for
what you submit:

- Review and understand every change before you open the pull request. You
  should be able to explain any line of it.
- Check the pull request description for accuracy. It has to describe what the
  code does, not what was planned.
- Answer review questions with your own understanding. Using AI for grammar or
  translation is fine.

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

## License

By contributing, you agree that your contribution is published under the
project's [MIT License](LICENSE).

## Questions

Ask in the issue or the pull request. A draft pull request is fine when you want
early feedback on an approach.
