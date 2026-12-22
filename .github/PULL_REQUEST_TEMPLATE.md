<!-- One topic per pull request. Rules: CONTRIBUTING.md -->

## What and why

<!-- What changes, and why? Link the issue: Refs #123 -->

## How it was tested

<!-- Real IP1 gateway, or simulation mode only? Which tests did you add? -->

## Checklist

- [ ] `pre-commit run --all-files` passes
- [ ] `python -m pytest tests/ -v -m "not enable_socket"` passes
- [ ] New behavior or the fixed bug is covered by a test
- [ ] `CHANGELOG.md` updated (user-facing changes only)
