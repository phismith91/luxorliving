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

Detect by `LXPDevice.app_id`, not by name, in both the parser (which otherwise drops the M140 channels, all exported as `affected="0"`) and the mapper through one shared check, `LXPParser._is_weather_station_device(name, app_id)`. The LXP carries `appId="18585"` for the M140; the Theben KNX database (ETS5 V2.23) defines application number 18585 as `LUXORliving M140` for both order numbers 4800490 and 4800493 (24 V). The name `M140 Nr.<n>` is user-editable, the app id is not. The existing name check (`wetterstation`) stays as a fallback for projects where the device was renamed and the app id is unknown to us.

This is the first use of the app id from issue #131 ("match `appId` against the catalog instead of heuristics"), kept to one constant: `WEATHER_STATION_APP_IDS = {"18585"}`.

`M130` (application number 1170) is deliberately not in the set: it is the weather central, and whether its LXP exports the same roles is unverified. Add `"1170"` once a real M130 LXP confirms the roles.

No override section. #254 (per-channel platform override) is a separate feature; this bug does not need it. After this fix the reporter can delete the override file.

## Review Focus

- A device renamed by the user (`Dachstation`) with `app_id="18585"` is still detected. Test: `test_weather_station_detected_by_app_id_despite_rename`.
- A device named `M140 Nr.1` with a different app id is not hijacked. Test: `test_m140_name_with_other_app_id_is_not_weather_station`.
- Several channels sharing the same addresses create each entity once. Test: `test_m140_shared_addresses_create_one_entity_each`.
- A non-weather sensor channel (`OnOff` only) on the M140 device creates no weather entity. Test: `test_m140_onoff_only_channel_creates_nothing`.

## Task 1: Detect M140 in `_map_sensor`

**Files:**
- Modify: `custom_components/luxor_living/entity_mapper.py` (the `"wetterstation" in device.name.lower()` check, `~line 318`)
- Test: `tests/test_entity_mapper_extended.py` (class `TestWetterstationMapping`)
- Modify: `CHANGELOG.md` (`[Unreleased]`)

**Interfaces:**
- Produces: `WEATHER_STATION_APP_IDS = frozenset({"18585"})` in `lxp_parser.py`; `LXPParser._is_weather_station_device(name: str, app_id: str = "") -> bool` uses it and is called by parser and mapper.

- [ ] **Step 1: Write the failing tests** in `TestWetterstationMapping`, using the existing `_device`, `_sensor`, `_datapoint`, `_mapper` helpers:
  - `test_m140_device_maps_wind_and_rain`: device `"M140 Nr.36"`, one sensor with `Windgeschwindigkeit` and `Regen`. Assert one `SENSOR` with `attributes["unit_of_measurement"] == "km/h"` and one `BINARY_SENSOR` with `entity_type == "regen"`.
  - The four Review Focus tests above.
- [ ] **Step 2: Run** `python -m pytest tests/test_entity_mapper_extended.py -k "m140" -v`. Expected: the rename and M140 mapping tests fail; the other-app-id and `OnOff` tests already pass.
- [ ] **Step 3: Implement** `_is_weather_station` and call it in `_map_sensor` in place of the inline check.
- [ ] **Step 4: Run** `python -m pytest tests -q -p no:cacheprovider`. Expected: only the known `test_push_client` teardown error remains.
- [ ] **Step 5: Changelog entry** under `[Unreleased]`: weather station `M140` is now imported automatically; users who added it by hand through the overrides file or template sensors can remove those, and have to switch dashboards and automations to the new entities.
- [ ] **Step 6: Commit** `fix: detect M140 weather station by product name (#258)`, then PR to `main`.
