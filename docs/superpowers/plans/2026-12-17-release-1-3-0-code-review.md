# Code Review of the 1.3.0 Feature Code Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Review the code that 1.3.0 adds and nobody has read in depth yet, fix what the review finds, and decide whether the stable release can go out.

**Architecture:** Five review passes, each with a different skill and a different way to be wrong. Findings go into one local report. Every finding that is confirmed gets a failing test first, then a fix, on one branch.

**Tech Stack:** Home Assistant custom integration, pytest, hypothesis, mutmut, semgrep, Trail of Bits skills (differential-review, variant-analysis, property-based-testing, insecure-defaults), ponytail-review.

**Spec:** none. The scope is `git diff v1.2.4..main -- custom_components`, 16 files, 533 added lines. Reference points: `docs/RELEASE_OPERATIONS.md` (stable gate) and `docs/superpowers/plans/2026-12-16-bughunt-fixes.md` (the audit of #287 and #288, which is not repeated).

## Global Constraints

- Never push to `main`. Pull request only, Release Manager merges.
- Commit with `SKIP=prettier`. Commit messages end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- Never `git add docs/` or `git add -A`. The report stays in `docs/local/` (not tracked).
- No names, mail text or LXP content from support cases in the report, tests or issues. Invented data only.
- Run tests with `~/.cache/luxor-venv/bin/python -m pytest tests/ -q -m "not enable_socket" -p no:cacheprovider`. Baseline before the first task: 1304 passed.
- Do not post to GitHub, merge, close or tag. Those are the user's.

## Scope and focus

**In scope (new since v1.2.4, not yet reviewed in depth):**

| Feature | Files |
|---|---|
| #254 channel as `switch` | `switch.py` (143), `override_handler.py` (137), `entity_mapper.py` (41), `__init__.py` (stale registry cleanup, 64) |
| #282 set-point range from the LXP | `climate.py` (47: `setpoint_limits`), `lxp_parser.py` |
| #291, #292 follow-ups | channel numbering, push auth default |

**Out of scope:** the files the source audit covered line by line (health view, push client, push view auth, upload, config flow errors), `knx_gateway.py` (its reconnect logic has the chaos harness from #249), docs.

**Why this focus:** a stable release is a promise to people who did not test the candidate. The riskiest new code is the one that deletes user data without asking (the registry cleanup removes entities with their history, name and area) and the one that decides which of two entities a channel becomes. Both ship in 1.3.0 and neither has run on real hardware.

## Review Focus

Failure modes the feature tests do not exercise, most likely first:

1. A user with an existing `light` entity, history and automations adds an `actuators:` entry. The entity is deleted. Expectation: documented, once, and only the entity of this config entry.
2. Two channels share one group address, one becomes a `switch`. Expectation: the unique IDs stay distinct and no live entity is removed at the next start.
3. An override matches more than one channel (same `device_name` on two devices, or a name shared by two LXP devices). Expectation: a warning, the first match wins, no crash.
4. An LXP with a missing, zero or unknown `minSollwert` or `maxSollwert`, or min above max. Expectation: the old 5 to 35 °C range.
5. The YAML overrides file has the wrong types (`channel: "two"`, `actuators: {}`, a list of strings). Expectation: a warning per entry, the integration still loads.

## File map

- Create: `docs/local/REVIEW_1_3_0.md` (report, untracked)
- Create: `tests/test_review_1_3_0.py` (regression tests for confirmed findings, plus property tests from Task 3)
- Modify: only the files a confirmed finding points at

---

### Task 1: Differential review of the feature diff

**Files:**
- Read: `git diff v1.2.4..main -- custom_components/luxor_living/{switch,override_handler,entity_mapper,climate,lxp_parser,__init__}.py`
- Create: `docs/local/REVIEW_1_3_0.md`

**Interfaces:**
- Produces: report sections `## Differential review` with one row per finding: id `D1…`, file:line, severity, evidence.

- [ ] **Step 1: Run `differential-review:differential-review` on the scope above.** Phases 0 to 4, plus Phase 5 (adversarial) for the registry cleanup only, because it removes user data. Use `v1.2.4` as the baseline.
- [ ] **Step 2: Calculate the blast radius** of `OverrideHandler.get_actuator_override`, `_async_remove_stale_light_switch_entries` and `setpoint_limits` (callers, tests). Write the counts into the report.
- [ ] **Step 3: Check the test coverage of every changed line.** Run `pytest --cov=custom_components/luxor_living --cov-report=term-missing` on `switch.py`, `override_handler.py`, `climate.py` and list uncovered lines.
- [ ] **Step 4: Save the report section.** Expected: every finding has a file, a line and a concrete input that triggers it. No finding without one.

### Task 2: Variant analysis of the two real bugs already found

**Files:**
- Read: `custom_components/luxor_living/*.py`
- Modify: `docs/local/REVIEW_1_3_0.md`

**Interfaces:**
- Consumes: the two root causes below.
- Produces: report section `## Variants` with candidates `V1…` marked real or false positive.

- [ ] **Step 1: Root cause A: a number from the LXP is compared with a number the user sees.** Found in #254 (channel 0-based against 1-based). Run `variant-analysis:variant-analysis` for other places where `channel`, `Ch{n}`, `index` or `address` from the LXP is shown to users, matched against user input, or used as an ID. Include `services.yaml`, the entity names and the diagnostics output.
- [ ] **Step 2: Root cause B: a default that differs between two places.** Found in #279 (form default `token`, view default `none`). Search for every `.get("…", default)` on option and data keys and compare the defaults between `config_flow.py`, `__init__.py`, `push_view.py` and the platforms.
- [ ] **Step 3: Write each candidate with the exact input that shows it, or mark it false positive with the reason.**

### Task 3: Property tests for the pure logic

**Files:**
- Create: `tests/test_review_1_3_0.py`
- Read: `climate.py:53` (`setpoint_limits(parameters) -> tuple[float, float]`), `override_handler.py` (`OverrideHandler.get_actuator_override(device_id, device_name, channel, control_address)`)

**Interfaces:**
- Consumes: the two functions above, `hypothesis` (already in the dev dependencies).

- [ ] **Step 1: Write the failing properties** using `property-based-testing:property-based-testing`:
  - `test_setpoint_limits_always_a_valid_range`: for any `parameters` (dicts with arbitrary strings, ints, floats, `None`, missing keys), the result satisfies `5.0 <= low < high <= 35.0` and never raises. This is the strongest property the code supports (an invariant).
  - `test_setpoint_limits_default_when_min_above_max`: min code 15 with max code of a low table entry gives `(5.0, 35.0)`.
  - `test_override_lookup_never_raises`: for any YAML-like value as `actuators` (lists of dicts, strings, ints, `None`, nested), building the handler and calling `get_actuator_override` with any channel does not raise (Review Focus 5).
  - `test_override_matches_at_most_one_entry_per_channel`: with entries built from the same `device_id` and different channels, each LXP channel `n` matches exactly the entry with `channel == n + 1`.
- [ ] **Step 2: Run** `pytest tests/test_review_1_3_0.py -v`. Expected: a failure means a real finding, shrink it and record it as `P1…`. All pass means the code holds for these properties.
- [ ] **Step 3: Check the tests are not vacuous.** Run each with `--hypothesis-show-statistics` and confirm the generator produces valid-shaped and invalid-shaped inputs. No `assume()` that filters most cases.

### Task 4: Registry cleanup and unique IDs (Review Focus 1 and 2)

**Files:**
- Read: `custom_components/luxor_living/__init__.py:80-100`, `entity_mapper.py` (unique ID building), `tests/test_registry_cleanup.py`
- Modify: `tests/test_review_1_3_0.py`, `docs/local/REVIEW_1_3_0.md`

**Interfaces:**
- Consumes: `_async_remove_stale_light_switch_entries(hass, entry, mapper) -> int`.

- [ ] **Step 1: Write the failing tests** with the real entity registry (`mock_registry` from the HA test helpers, not a `MagicMock`; a `MagicMock` hid the health bug in #287):
  - `test_cleanup_only_touches_this_config_entry`: two entries, same `unique_id`, only the own record goes.
  - `test_cleanup_keeps_disabled_and_user_renamed_target`: the new `switch` record keeps its name.
  - `test_cleanup_is_idempotent`: the second run removes 0.
  - `test_two_channels_one_address_keep_two_entities`: Review Focus 2 across two restarts.
- [ ] **Step 2: Run them.** Expected: pass, or a finding `R1…`. Also ask the question "should this ask first?" and record the answer as a recommendation, not a change.
- [ ] **Step 3: Write the real-hardware checklist** into the report (what only a running HA can show): update an install with existing `light` entities and an `actuators:` entry, restart twice, check history and automations.

### Task 5: Static scan, mutation check and a second pair of eyes

**Files:**
- Read: the six files from the scope table
- Modify: `docs/local/REVIEW_1_3_0.md`

- [ ] **Step 1: Semgrep** with `p/python`, `p/security-audit` and `p/github-actions` on `custom_components` and `.github/workflows`. Expected: only the known two false positives (credential log lines) and the mutable action tags. Anything else is a finding `S1…`.
- [ ] **Step 2: `insecure-defaults:audit`** on `override_handler.py`, `switch.py` and `__init__.py`. Check specifically what a malicious or broken overrides file can do (path, template, YAML tags).
- [ ] **Step 3: Mutation check** with the `mutation-testing:mutation-testing` skill on `override_handler.py` and `climate.py:53-110` only (the mutmut gate in `tests/test_mutation_gate.py` shows how the project runs it). Surviving mutants are missing assertions: list them as `M1…`.
- [ ] **Step 4: `ponytail:ponytail-review`** on the diff for what can be deleted or merged (code that nothing calls, a second path for the same thing). Findings `Q1…`, severity nit unless it hides a bug.
- [ ] **Step 5: Independent review.** Run `feature-dev:code-reviewer` on the scope with the report so far, so it can look for what the passes above did not. Do not give it the conclusions, only the file list.

### Task 6: Triage, fix, decide

**Files:**
- Modify: `docs/local/REVIEW_1_3_0.md`; per finding the file it points at and `tests/test_review_1_3_0.py`

**Interfaces:**
- Consumes: all findings `D*`, `V*`, `P*`, `R*`, `S*`, `M*`, `Q*`.

- [ ] **Step 1: Triage with `trailmark:trailmark-finding-triage` or by hand:** confirmed, false positive, accepted. Every confirmed finding names the input that triggers it. Drop what you cannot reproduce.
- [ ] **Step 2: Fix on `fix/review-1-3-0`**, one commit per finding, test first (`superpowers:test-driven-development`). Expected after each commit: the suite passes, baseline plus the new tests.
- [ ] **Step 3: Handle review comments** with `superpowers:receiving-code-review` when the pull request gets them.
- [ ] **Step 4: Write the decision** at the top of the report: stable as is, one more candidate (`rc.4`), or hold. Findings that need real hardware are listed as release notes under "Please test", not as blockers.
- [ ] **Step 5: Open the pull request** (`gh pr create --base main`), PR text without names or mail content, ending with the Claude Code line. Do not merge or tag.

## Self-review

- **Coverage of the focus:** Review Focus 1 and 2 are Task 4, 3 and 4 are Task 3, 5 is Task 3 and Task 5 step 2.
- **Left out on purpose:** `knx_gateway.py` (chaos harness exists, needs hardware to say more), the source-audit files (just done), docs.
- **Honest limit:** nothing here runs against a real IP1 or a live Home Assistant. Task 4 step 3 lists what to test there.
