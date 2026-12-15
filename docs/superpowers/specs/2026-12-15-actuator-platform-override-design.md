# Actuator platform override (#254)

Status: proposed, 2026-12-15. Target release: v1.3.0-rc.1.

## Why

Every switching-actuator channel becomes a `light` entity, because the LXP file
only says "on/off". The channel can just as well drive a socket, a pump or a
fan. Today the user can only live with the light entity. Home Assistant then
shows a bulb, voice assistants offer "turn on the light", and light groups pick
the entity up. Mathias (@mathias-goebel) offered to build the fix in #254.

## Goals

- A user can declare, per channel, that it is a `switch` (device class `outlet`
  or `switch`) instead of a `light`.
- The setting lives in `luxor_living_overrides.yaml`, next to the existing
  `sensors:` section.
- Nothing changes for anyone who does not add the new section.

## Non-goals

- No automatic guess from `onIcon` or `useCase`. Real LXP files use the default
  icon almost everywhere and the `useCase` values have no documented meaning, so
  a guess would silently move entities.
- No `fan` platform in this release. It can follow with the same mechanism.
- No UI for the setting. The overrides file is the interface.
- Dimmer channels, covers and climate are not affected.

## Anti-goals

A channel must never change platform without the user's opt-in. An upgrade that
turns lights into switches breaks dashboards and automations.

## Approaches

1. **Override in the mapper, new `switch.py` (chosen).** The mapper reads the
   new section and emits `Platform.SWITCH` instead of `Platform.LIGHT` for the
   matching channel. `switch.py` is a small entity modelled on the light's
   on/off handling. `light.py` stays untouched. Trade-off: some duplicated
   listener code, but no risk for the existing light path.
2. **Subclass or flag inside `LuxorLivingLight`.** Fewer lines, but the light
   class would carry switch logic, rate limiting and brightness code that do not
   apply. Rejected.
3. **Template switches in YAML by the user.** Works today, creates a second
   entity and leaves the light in place. This is the workaround #254 wants to
   remove.

## Design

**Config.** A new top-level section `actuators:` in the overrides file, a list
of entries. An entry matches a channel by `device_id` or `device_name` plus
`channel`, or by the control `address`. Keys: `platform` (`switch` or `light`),
`device_class` (`outlet` or `switch`, only for `switch`), `name`, `icon`.
Unknown platforms and entries that match nothing are logged as warnings and
ignored.

**Mapping.** `EntityMapper` asks the injected `OverrideHandler` for an entry
when it maps an actuator channel. A match replaces the `light` entity, so there
is no duplicate. `unique_id` stays `f"{device.id}_{control_address}"`.

**Entity.** `switch.py` handles `OnOff` and `SchaltenOnOff` as control and the
status address as state, reads the status once on add, listens for telegrams and
applies the same rate limit as the light.

**Registry.** An overridden channel already has a `light` entry with the same
`unique_id`. At startup the integration removes that orphan from the entity
registry so it does not stay as "unavailable". The new switch gets a new entity
ID, so dashboards and automations must be pointed at it.

**Platforms.** `Platform.SWITCH` returns to `PLATFORMS`. The two tests that
assert it is absent change: `tests/test_init_smoke.py` and
`tests/test_entity_mapper_extended.py`.

**Diagnostics.** The overrides summary also counts `actuators`.

**Old versions.** Older versions ignore the unknown `actuators:` key silently,
so a shared file does not break them. Users who upgrade without editing the file
see no change.

## Tests

- E2E matrix rows (LXP channel to entity) for: no override, switch override by
  channel, by address, `light` override, unmatched entry, invalid platform.
  Written before the code.
- Unit tests for the switch entity: on, off, state from telegram, rate limit,
  unavailable.
- Registry test: the orphan light entry is removed, other lights stay.

## Docs

`REFERENCE.md` and `ADVANCED_GUIDE.md` get the `actuators:` section with an
example that uses placeholder names. The release notes carry a warning: when you
switch a channel, point dashboards and automations at the new entity, because
`light.turn_off` no longer reaches it.

## Left to the builder

Exact entry validation messages, the log wording, and whether the registry
cleanup runs once per start or only when an override exists.
