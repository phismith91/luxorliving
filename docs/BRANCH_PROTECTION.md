# Branch Protection

`main` is protected by GitHub enforcement, not by convention. Nothing reaches it
except through a pull request with green checks.

## Settings on `main`

- Pull request required before merging. The project has one maintainer, so no
  approving review is required (count 0); the checks and the conversation rule
  do the gatekeeping. GitHub Copilot reviews pull requests, and open review
  threads must be resolved.
- Required status checks: `Pre-commit checks`, `Run Tests`, `validate-hacs`,
  `validate-hassfest`. The branch must be up to date with `main` before merging.
- Conversation resolution required before merge.
- Linear history. Merges are squash or rebase only; merged branches are deleted
  automatically.
- Rules apply to administrators.
- Force pushes and branch deletion are blocked.

Other repository settings: workflows get read-only permissions by default (jobs
that need to write ask for it), Actions may not approve pull requests, and
workflow runs from outside contributors need approval.

## Checking and applying

- Show the current protection: `./scripts/check_branch_protection.sh`.
- Apply the settings above: `./scripts/apply_branch_protection.sh`. It replaces
  the protection of `main`, so run it only to restore these settings. It needs
  repository admin rights.

If you rename a workflow job that is a required check, update the list in the
script and in the repository settings, or merging is blocked on a check that
never reports.

Badge data is not committed to `main`: CI writes `tests.json` to the unprotected
`badges` branch.
