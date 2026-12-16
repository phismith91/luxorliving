# Actuator platform override Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use
> checkbox (`- [ ]`) syntax for tracking.

**Goal:** A switching-actuator channel can be declared a `switch` (outlet or
switch) in `luxor_living_overrides.yaml` instead of the default `light` (#254).

**Architecture:** `OverrideHandler` validates and matches a new `actuators:`
section. `EntityMapper._map_actuator` asks it for each non-dimmable light
channel and emits `Platform.SWITCH` on a match. A new `switch.py` mirrors the
on/off part of `light.py`. Setup removes the stale registry entry of the other
domain.

**Tech Stack:** Python 3.13, Home Assistant 2026.4.x, xknx, pytest.

**Spec:**
`docs/superpowers/specs/2026-12-15-actuator-platform-override-design.md`

## Global Constraints

- `light.py` is not modified. Dimmer channels
  (`entity_type == "dimmable_light"`), covers and climate are never overridden.
- Without an `actuators:` section nothing changes. Old versions ignore the key.
- `unique_id` stays `f"{device.id}_{control_address}"`.
- `platform` is `switch` or `light`; `device_class` is `outlet` or `switch`,
  only for `switch`; other keys: `name`, `icon`.
- Invalid or unmatched entries are logged as warnings and ignored, never raised.
- Test data uses invented names only (`Test Device`, `Utility Socket`).
- Commits end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
  Run tests with `python -m pytest tests -q -m "not enable_socket"`.

## Review Focus

- `actuators:` is not a list (a dict or a string): warn, ignore, no crash.
  (Task 1)
- `platform: fan` or another unknown value: warn, channel stays a `light`.
  (Task 1)
- The override names a dimmer channel: warn, it stays a dimmable light. (Task 2)
- YAML gives `channel: 1` as int in one file and `"1"` in another, and `address`
  as `"1/2/3"` or as an int: both match. (Task 1)
- The user removes the override later: the orphaned `switch` registry entry is
  removed and the light returns without a duplicate. This goes beyond the spec
  and is my addition. (Task 4)

---

### Task 1: Actuator override lookup in OverrideHandler

**Files:**

- Modify: `custom_components/luxor_living/override_handler.py`
- Test: `tests/test_override_handler.py`

**Interfaces:**

- Produces:
  - `OverrideHandler.get_actuator_override(self, device_id: str, device_name: str, channel: int | str | None, control_address: int | None) -> dict[str, Any] | None`.
    Returns
    `{"platform": str, "device_class": str | None, "name": str | None, "icon": str | None}`
    for the first valid matching entry, else `None`.
  - `OverrideHandler.log_unmatched_actuator_overrides(self) -> None`. Warns once
    per valid entry that never matched.

- [ ] **Step 1: Write the failing tests** in a new class
      `TestActuatorOverrides`:
  - `test_matches_by_device_id_and_channel`:
    `{"actuators": [{"device_id": "dev_0", "channel": 1, "platform": "switch", "device_class": "outlet"}]}`;
    `get_actuator_override("dev_0", "Test Device", 1, 4096)` returns
    `platform == "switch"` and `device_class == "outlet"`.
  - `test_matches_by_device_name_and_channel`.
  - `test_matches_by_address_string_and_int`: `address: "1/2/3"` matches
    `control_address=2563`; `address: 2563` matches too (`_normalize_address`
    gives the int).
  - `test_channel_string_matches_int`: `channel: "1"` matches channel `1`.
  - `test_first_matching_entry_wins`.
  - `test_unknown_platform_is_ignored_with_warning`: `platform: fan` returns
    `None`, `caplog` has a warning mentioning `fan`.
  - `test_entry_without_address_or_device_channel_is_ignored`.
  - `test_device_class_ignored_for_light_platform`: result has
    `device_class is None`.
  - `test_invalid_device_class_falls_back_to_none_with_warning`.
  - `test_actuators_not_a_list_is_ignored`: `{"actuators": {"a": 1}}` and
    `{"actuators": "x"}` return `None`, warn, no exception.
  - `test_unmatched_entry_is_logged`: after a lookup that matches nothing,
    `log_unmatched_actuator_overrides()` warns; after a matching lookup it does
    not.

- [ ] **Step 2: Run**
      `python -m pytest tests/test_override_handler.py -k Actuator -v`.
      Expected: FAIL, `get_actuator_override` missing.

- [ ] **Step 3: Implement both methods** in `override_handler.py`. Validate each
      entry once per handler and warn once per bad entry (cache the validated
      list; reset it where the handler replaces `self._overrides`). Address
      matching goes through the existing `_normalize_address`. Track matched
      entry indexes in a set for the unmatched warning. Warnings must not
      contain whole entries beyond the `address`, `device_id`, `device_name` and
      `channel` keys.

- [ ] **Step 4: Run** the same command. Expected: PASS.

- [ ] **Step 5: Commit**
      `feat: actuator override lookup in OverrideHandler (#254)`.

### Task 2: Mapper applies the override (e2e rows first)

**Files:**

- Create: `tests/e2e/test_actuator_override.py`
- Modify: `custom_components/luxor_living/entity_mapper.py` (`_map_actuator`,
  `map_all`)

**Interfaces:**

- Consumes: `OverrideHandler.get_actuator_override`,
  `log_unmatched_actuator_overrides` (Task 1).
- Produces: a mapped entity with `platform == Platform.SWITCH`,
  `entity_type == "switch"`, `attributes["device_class"]` and
  `attributes["icon"]` set, `name` replaced when the entry has `name`.

- [ ] **Step 1: Write the failing e2e tests.** Use
      `build_lxp(name="Test Device", app_id="18468", kind="actuator", affected="1", roles=["OnOff", "StatusOnOff"])`
      (device id `dev_0`, channel 1, `OnOff` at 4096) and a
      `_mapper(tmp_path, overrides)` helper like `_entities` in
      `tests/e2e/test_device_matrix.py`. Rows:
  - `test_no_override_stays_light`: one `Platform.LIGHT` entity, no switch.
  - `test_switch_override_by_channel`:
    `{"actuators": [{"device_id": "dev_0", "channel": 1, "platform": "switch", "device_class": "outlet", "name": "Utility Socket"}]}`
    gives one `Platform.SWITCH`, no light, `name == "Utility Socket"`,
    `attributes["device_class"] == "outlet"`, `unique_id == "dev_0_4096"`,
    datapoints unchanged.
  - `test_switch_override_by_address`:
    `{"address": 4096, "platform": "switch"}`.
  - `test_light_override_keeps_light`.
  - `test_unmatched_entry_changes_nothing`.
  - `test_invalid_platform_changes_nothing`.
  - `test_dimmer_channel_is_not_overridden`: roles
    `["Dimmen%", "OnOff", "Status%"]` with a matching switch entry stays
    `dimmable_light` and logs a warning.

- [ ] **Step 2: Run** `python -m pytest tests/e2e/test_actuator_override.py -v`.
      Expected: switch rows FAIL.

- [ ] **Step 3: Implement.** In `_map_actuator`, after `unique_id` and `name`
      are computed and only when `platform == Platform.LIGHT`: call
      `self.override_handler.get_actuator_override(device.id, device.name, actuator.channel, control_address)`.
      If `entity_type == "dimmable_light"` and an entry matched, log a warning
      and keep the light. If the result's `platform == "switch"`: set
      `platform = Platform.SWITCH`, `entity_type = "switch"`, apply `name` when
      given, and add `device_class` and `icon` to `attributes`. At the end of
      `map_all`, call
      `self.override_handler.log_unmatched_actuator_overrides()`.

- [ ] **Step 4: Run** the e2e file and
      `python -m pytest tests/test_entity_mapper*.py tests/e2e -q`. Expected:
      PASS, golden master unchanged.

- [ ] **Step 5: Commit**
      `feat: map overridden actuator channels to switch (#254)`.

### Task 3: switch platform

**Files:**

- Create: `custom_components/luxor_living/switch.py`, `tests/test_switch.py`
- Modify: `custom_components/luxor_living/__init__.py` (`PLATFORMS`),
  `tests/test_init_smoke.py:18`, `tests/test_coverage.py:62`

**Interfaces:**

- Consumes: mapped entities with `Platform.SWITCH` (Task 2).
- Produces:
  - `async_setup_entry(hass, entry, async_add_entities) -> None` for the switch
    domain.
  - `class LuxorLivingSwitch(LuxorLivingEntity, SwitchEntity)` with the
    constructor arguments of `LuxorLivingLight`:
    `(coordinator, entry, mapped_entity, knx_gateway)`.

- [ ] **Step 1: Write the failing tests** in `tests/test_switch.py`, with the
      fixtures of `tests/test_light.py` (copy them, they are small). Tests:
      `test_control_and_status_addresses` (`OnOff` and `StatusOnOff`; also
      `SchaltenOnOff` and `status@OnOff`),
      `test_turn_on_sends_true_and_sets_state`, `test_turn_off_sends_false`,
      `test_telegram_on_status_address_updates_state`,
      `test_initial_read_uses_status_address`,
      `test_rate_limit_blocks_sixth_command_in_one_second`,
      `test_unavailable_raises` (gateway disconnected, `HomeAssistantError`),
      `test_device_class_from_attributes` (`outlet` gives
      `SwitchDeviceClass.OUTLET`), `test_listeners_removed_on_remove`. Replace
      the two absence assertions: smoke test asserts
      `Platform.SWITCH in PLATFORMS`; `test_coverage` asserts the `switch`
      module can be found and rename it `test_switch_platform_present`.

- [ ] **Step 2: Run** `python -m pytest tests/test_switch.py -v`. Expected:
      FAIL, module missing.

- [ ] **Step 3: Implement `switch.py`** by following `light.py`:
      `async_setup_entry` uses
      `mapper.get_entities_by_platform(Platform.SWITCH)`; the entity registers
      listeners and reads the status address once in `async_added_to_hass`;
      control telegrams go out as
      `async_send_telegram(address, bool, "binary")`. Copy `_is_rate_limited` (5
      commands per second), with a code comment
      `shortcut: copy of the light's limiter, merge into LuxorLivingEntity when a third platform needs it`.
      Set `_attr_device_class` and `_attr_icon` from `mapped_entity.attributes`
      when present, and ignore an unknown device class. Add `Platform.SWITCH` to
      `PLATFORMS`.

- [ ] **Step 4: Run** `python -m pytest tests -q -m "not enable_socket"`.
      Expected: PASS.

- [ ] **Step 5: Commit**
      `feat: switch platform for overridden actuator channels (#254)`.

### Task 4: Remove the stale registry entry of the other domain

**Files:**

- Modify: `custom_components/luxor_living/__init__.py`
- Test: `tests/test_registry_cleanup.py`

**Interfaces:**

- Produces:
  `async def _async_remove_stale_light_switch_entries(hass: HomeAssistant, entry: ConfigEntry, mapper: EntityMapper) -> int`.
  Returns how many registry entries it removed. Called in `async_setup_entry`
  right before `async_forward_entry_setups`.

- [ ] **Step 1: Write the failing tests** with a mocked entity registry (patch
      `er.async_get`): `test_switch_entity_removes_old_light_entry` (mapped
      `SWITCH` with `unique_id` `u1`, registry has `("light", DOMAIN, "u1")`
      owned by this entry: removed, returns 1),
      `test_light_entity_removes_old_switch_entry`,
      `test_entry_of_other_config_entry_is_kept`,
      `test_no_overlap_removes_nothing`,
      `test_only_light_and_switch_domains_are_touched` (a sensor with the same
      `unique_id` stays).

- [ ] **Step 2: Run** `python -m pytest tests/test_registry_cleanup.py -v`.
      Expected: FAIL.

- [ ] **Step 3: Implement.** For each mapped `LIGHT` entity look up
      `registry.async_get_entity_id("switch", DOMAIN, unique_id)`, for each
      mapped `SWITCH` entity look up `"light"`. Remove the entry only when its
      `config_entry_id == entry.entry_id`. Log the removed entity IDs at info
      level.

- [ ] **Step 4: Run** `python -m pytest tests -q -m "not enable_socket"`.
      Expected: PASS.

- [ ] **Step 5: Commit**
      `feat: clean stale light/switch registry entries (#254)`.

### Task 5: Diagnostics, docs, changelog

**Files:**

- Modify: `custom_components/luxor_living/diagnostics.py`, `docs/REFERENCE.md`,
  `docs/ADVANCED_GUIDE.md`, `CHANGELOG.md`, `README.md` (supported platforms
  line, if it lists them)
- Test: `tests/test_diagnostics.py`

- [ ] **Step 1: Write the failing test**
      `test_overrides_summary_counts_actuators`: overrides with two `actuators`
      entries give `diag["overrides"]["actuators"] == 2`; without the key the
      value is `0`; a non-list value counts as `0`.

- [ ] **Step 2: Run**
      `python -m pytest tests/test_diagnostics.py -k actuators -v`. Expected:
      FAIL.

- [ ] **Step 3: Implement** the count in the `overrides` block of
      `diagnostics.py` (guard with `isinstance(..., list)`).

- [ ] **Step 4: Docs.** In `docs/REFERENCE.md` and `docs/ADVANCED_GUIDE.md` add
      an `actuators:` section: keys, the two ways to match, one example
      (`device_name: Test Device`, `channel: 1`, `platform: switch`,
      `device_class: outlet`, `name: Utility Socket`), dimmers are not affected,
      invalid entries are logged. Add a warning: after switching a channel the
      entity ID changes, so dashboards and automations must point to the new
      entity, and `light.turn_off` no longer reaches it. Update the "no `switch`
      platform" sentences in the same docs. Add a `CHANGELOG.md` entry under
      `## [Unreleased]` / `### Added`. Run prettier as in
      `docs/RELEASE_OPERATIONS.md` practice:
      `npx -y prettier@4.0.0-alpha.8 --prose-wrap=always --ignore-path /dev/null --write <files>`.

- [ ] **Step 5: Verify**
      `grep -rn "no .switch. platform\|exposed as .light" docs README.md` shows
      no stale statement, then `pre-commit run --all-files` (commit with
      `SKIP=prettier` if the hook cannot install locally) and the full test
      suite. Expected: PASS.

- [ ] **Step 6: Commit**
      `docs: actuators override section and diagnostics count (#254)`.

---

After Task 5: push the branch, open the PR (`gh pr create --base main`), wait
for the four required checks. The release `v1.3.0-rc.1` follows
`docs/RELEASE_OPERATIONS.md`.
