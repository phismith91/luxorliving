# Plan: Stabilise the test suite before more features

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** Know how good the tests really are, close the gaps that let #258 slip through, and only then merge new feature work (#260, #254).
**Branch:** `test/stabilize-mutation-baseline` (from `main`)

## Evidence

1. The weekly workflow `.github/workflows/mutation.yml` has failed every Sunday since at least 2026-11-08 and never runs a single mutant. mutmut 3 copies the repo into `mutants/`; `tests/test_check_ha_release_notes.py:8` loads `.github/scripts/check_ha_release_notes.py` by relative path, which is not copied. Collection fails with `FileNotFoundError`.
2. Last known mutation score: 44 % (PR #150, June 2026), measured on the `smoke` subset only (21 test files).
3. The M140 bug (#258) passed 1060 tests: the mapper tests build `MagicMock(spec=LXPDevice)` and skip the parser, and the tests with real project files skip in CI (`Hauptwohnung.lxp not found`, `*.lxp` is gitignored).
4. The workflow fails on any surviving mutant, which at 44 % can never pass. It cannot guide work as it is.
5. No property-based tests exist (`hypothesis` is not installed).

## Global Constraints

- No real user data in fixtures: invented names, serials and addresses; only structure, `appId`, `affected` flags and role names come from real exports.
- Vendor PDFs and KNX DB files stay local (see CLAUDE.md, "Local-only Files").
- New dev dependency only `hypothesis` (Task 3); mutmut is already in the `mutation` extra.

## Review Focus

- A device whose channels are all `affected="0"` (M140) must survive the default import. Pinned in Task 2.
- Two channels sharing one datapoint address must not create two entities with the same `unique_id`. Pinned in Task 3.
- An unknown `appId` or unknown role must be logged and skipped, never raise. Pinned in Task 3.
- A mutant surviving in `_is_weather_station_device` (for example `or` changed to `and`) must be caught. Pinned in Task 4.

## Task 1: Make the mutation run work and measure a baseline

**Files:** `pyproject.toml` (`[tool.mutmut]`), `.github/workflows/mutation.yml`, `docs/TESTS.md`

- [ ] **Step 1:** In `[tool.mutmut]` add `also_copy = [".github/scripts"]` so the copied tree has the script. Verify: `mutmut run --max-children 2` starts mutating instead of failing in collection.
- [ ] **Step 2:** Run locally on the two modules that decide what users see, one after the other: `custom_components/luxor_living/lxp_parser.py`, then `entity_mapper.py` (set `paths_to_mutate` temporarily via a local copy of the config, do not commit it). Record killed, survived, timeout and score per module in `docs/TESTS.md` under a new "Mutation baseline" heading with the date.
- [ ] **Step 3:** Change the workflow gate from "any survivor fails" to a ratchet: compare the score with `docs/mutation-baseline.json` and fail only if it dropped. Updating the file is a deliberate commit.
- [ ] **Step 4:** Commit `test: repair mutation run and record baseline`.

## Task 2: End-to-end tests from a small LXP to entities

**Files:** `tests/e2e/` (new), `tests/e2e/lxp_builder.py`, `tests/e2e/test_device_matrix.py`

**Interfaces:**
- Produces: `build_lxp(devices: list[DeviceSpec]) -> str` returning LXP XML, where `DeviceSpec` has `name`, `app_id`, `channels` (list of role lists), `affected: bool`.

- [ ] **Step 1:** Write `build_lxp` and one test that parses its output with `LXPParser` and maps it with `EntityMapper`.
- [ ] **Step 2:** One parametrised test row per device type that the mapper handles today: M140 (`appId` 18585, all channels `affected=0`), R718, H6, S4/S8/S16, D-series dimmers, J-series blinds, T-series buttons, iON. Each row asserts platform and count of resulting entities. The appId and role names come from the local KNX DB; the rows contain only those facts.
- [ ] **Step 3:** Run the suite. Any row that fails is a real bug: open an issue, mark the row `xfail(strict=True, reason="#nnn")`.
- [ ] **Step 4:** Commit `test: end-to-end device matrix from LXP to entities`.

## Task 3: Fuzz test for the import

**Files:** `pyproject.toml` (dev extra: `hypothesis`), `tests/e2e/test_import_fuzz.py`

- [ ] **Step 1:** Using `hypothesis` strategies over `DeviceSpec` (random names with umlauts and empty strings, random `affected`, duplicate addresses, unknown roles, unknown appIds, empty channels), assert for every generated project: parsing and mapping do not raise; all `unique_id`s are unique; every entity has a platform; every datapoint address is an int.
- [ ] **Step 2:** Run with `--hypothesis-seed=0` first, then random seeds; shrink and fix every counter-example, one test per fix.
- [ ] **Step 3:** Commit `test: property-based fuzz of LXP import`.

## Task 4: Raise the score where it matters

- [ ] **Step 1:** Re-run mutmut on `lxp_parser.py` and `entity_mapper.py`. For each surviving mutant in functions that decide device type, platform or availability, write the smallest test that kills it (name the mutant in the test docstring).
- [ ] **Step 2:** Re-run; update `docs/mutation-baseline.json` and the "Mutation baseline" table. Target: parser and mapper at least 70 %; no target for the rest, the ratchet protects them.
- [ ] **Step 3:** Commit `test: kill surviving mutants in parser and mapper`.

## Order against open work

1. This plan (Tasks 1 to 4).
2. Re-run the new tests against PR #260 (M140 fix). Merge when green.
3. #254 (per-channel platform override) starts on top of the stable suite; the override feature gets its rows in the Task 2 matrix first.
