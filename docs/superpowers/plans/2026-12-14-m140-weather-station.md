# Plan: Detect the M140 weather station by product name (#258)

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** A weather station whose LXP device is named `M140 Nr.<n>` gets the same entities as one named "Wetterstation".
**Branch:** `fix/258-m140-weather-station` (from `main`)
**Spec:** issue #258

## Evidence

1. `entity_mapper.py` `_map_sensor` routes a sensor to `_map_wetterstation_sensor` only if `"wetterstation" in device.name.lower()`.
2. Real LXP: the device is named `M140 Nr.36`. `M140` is the product; `Nr.36` is an instance counter and carries no meaning.
3. The skipped path would give: wind in `km/h` (`ROLE_TO_UNIT["Windgeschwindigkeit"]`), rain as `binary_sensor`, correct German roles. The reporter's override file used `WindSpeed` / `OnOff`, which yield `m/s` and a `sensor`.
4. Every sensor channel of the device repeats the same wind/rain/brightness addresses. `_map_wetterstation_sensor` already dedupes by `unique_id = f"{device.id}_{addr}"`.

5. Product catalog (Theben 2026): `LUXORliving M140` (4800490, 110-230 V) and `M140 24V` (4800493) are the weather station: wind, rain, temperature, 3 brightness sensors. `M130` (4800492) is the weather *central*: it evaluates the same values (wind, rain, temperature, brightness in 3 directions) from the separate sensor `M100` (4800491). The M100 itself does not talk KNX, the M130 does. Whether the M130 exports the same LXP roles is unverified.

## Decision

Name check only, no role-based detection: the M140 / M130 products carry these roles, and a role-based check would also catch channels of other devices that happen to share a role name. Smallest change that fixes the report.

No override section. #254 (per-channel platform override) is a separate feature; this bug does not need it. After this fix the reporter can delete the override file.

## Review Focus

- Device name `m140 nr.1` (lowercase) is still detected. Test: `test_m140_name_is_case_insensitive`.
- A device whose name only contains `M140` in the middle (for example `Raum M140X`) is not hijacked. Test: `test_name_containing_m140_elsewhere_is_not_weather_station`.
- Several channels sharing the same addresses create each entity once. Test: `test_m140_shared_addresses_create_one_entity_each`.
- A non-weather sensor channel (`OnOff` only) on the M140 device creates no weather entity. Test: `test_m140_onoff_only_channel_creates_nothing`.

## Task 1: Detect M140 in `_map_sensor`

**Files:**
- Modify: `custom_components/luxor_living/entity_mapper.py` (the `"wetterstation" in device.name.lower()` check, `~line 318`)
- Test: `tests/test_entity_mapper_extended.py` (class `TestWetterstationMapping`)
- Modify: `CHANGELOG.md` (`[Unreleased]`)

**Interfaces:**
- Produces: `EntityMapper._is_weather_station(device: LXPDevice) -> bool`, true if the lowercased name contains `wetterstation` or starts with `m140` (covers `M140 24V`) or `m130` (same measured values, same roles expected; harmless if not, since only roles present in the sensor are mapped).

- [ ] **Step 1: Write the failing tests** in `TestWetterstationMapping`, using the existing `_device`, `_sensor`, `_datapoint`, `_mapper` helpers:
  - `test_m140_device_maps_wind_and_rain`: device `"M140 Nr.36"`, one sensor with `Windgeschwindigkeit` and `Regen`. Assert one `SENSOR` with `attributes["unit_of_measurement"] == "km/h"` and one `BINARY_SENSOR` with `entity_type == "regen"`.
  - The four Review Focus tests above.
- [ ] **Step 2: Run** `python -m pytest tests/test_entity_mapper_extended.py -k "m140" -v`. Expected: the first, second-to-last and third tests fail; the `Raum M140X` and `OnOff` tests already pass.
- [ ] **Step 3: Implement** `_is_weather_station` and call it in `_map_sensor` in place of the inline check.
- [ ] **Step 4: Run** `python -m pytest tests -q -p no:cacheprovider`. Expected: only the known `test_push_client` teardown error remains.
- [ ] **Step 5: Changelog entry** under `[Unreleased]`: weather station `M140` is now imported automatically; users who added it by hand through the overrides file or template sensors can remove those, and have to switch dashboards and automations to the new entities.
- [ ] **Step 6: Commit** `fix: detect M140 weather station by product name (#258)`, then PR to `main`.
