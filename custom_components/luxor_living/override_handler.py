"""OverrideHandler module for managing sensor overrides in LUXORliving.

This module handles user-defined sensor overrides from luxor_living_overrides.yaml.
Extracted from EntityMapper to improve separation of concerns.
"""

import logging
from typing import Any

from homeassistant.const import Platform

from .mapped_entity import MappedEntity
from .platform_detector import PlatformDetector

_LOGGER = logging.getLogger(__name__)


def _label(lxp_channel: int | str | None) -> str | None:
    """Channel number as LUXORplug shows it (the LXP counts from 0)."""
    try:
        return str(int(lxp_channel) + 1)
    except (TypeError, ValueError):
        return None


class OverrideHandler:
    """Handles application of user-defined sensor overrides.

    This class processes override configurations and creates sensor entities
    for user-customized datapoints. Supports:
    - Custom sensor names
    - Custom device names/IDs
    - Custom units of measurement
    - Custom device classes
    - Address normalization (GA string "1/2/3" → integer encoding)

    Example:
        overrides = {
            "sensors": [
                {
                    "role": "Temperature",
                    "address": "1/2/3",
                    "name": "Custom Temp Sensor",
                    "unit": "°F",
                    "device_class": "temperature"
                }
            ]
        }
        handler = OverrideHandler(overrides)
        entities = []
        handler.apply_overrides(entities)
    """

    _detector = PlatformDetector()

    def __init__(self, overrides: dict[str, Any]) -> None:
        """Initialize OverrideHandler with override configuration.

        Args:
            overrides: Dictionary from luxor_living_overrides.yaml
                Expected format: {"sensors": [...]}
        """
        self._overrides = overrides
        self._actuator_entries: list[dict[str, Any]] | None = None
        self._actuators_valid = True
        self._matched_actuator_entries: set[int] = set()

    ACTUATOR_PLATFORMS = ("switch", "light")
    ACTUATOR_DEVICE_CLASSES = ("outlet", "switch")

    def _validated_actuator_entries(self) -> list[dict[str, Any]]:
        """Validate the `actuators:` section once; warn once per bad entry."""
        if self._actuator_entries is not None:
            return self._actuator_entries
        entries: list[dict[str, Any]] = []
        raw = self._overrides.get("actuators")
        if raw is not None and not isinstance(raw, list):
            _LOGGER.warning("Override section 'actuators' must be a list, ignoring it")
            self._actuators_valid = False
            raw = []
        for index, ov in enumerate(raw or []):
            entry = self._validate_actuator_entry(index, ov)
            if entry is not None:
                entries.append(entry)
            else:
                self._actuators_valid = False
        self._actuator_entries = entries
        return entries

    @property
    def trusted(self) -> bool:
        """False when the overrides file or its `actuators:` section was (partly) unusable.

        Then the entity mapping may differ from what the user declared, so nothing that
        deletes user data may rely on it.
        """
        self._validated_actuator_entries()
        return self._actuators_valid and not getattr(self._overrides, "failed", False)

    def _validate_actuator_entry(self, index: int, ov: Any) -> dict[str, Any] | None:
        """Return a normalised actuator entry or None (with a warning) if unusable."""
        if not isinstance(ov, dict):
            _LOGGER.warning("Override 'actuators' entry %d is not a mapping, ignoring it", index)
            return None
        platform = ov.get("platform")
        if platform not in self.ACTUATOR_PLATFORMS:
            _LOGGER.warning(
                "Override 'actuators' entry %d: unsupported platform %r (use %s), ignoring it",
                index,
                platform,
                " or ".join(self.ACTUATOR_PLATFORMS),
            )
            return None
        address = None
        if ov.get("address") is not None:
            address = self._checked_address(ov["address"])
            if address is None:
                _LOGGER.warning(
                    "Override 'actuators' entry %d: invalid address %r "
                    "(use M/L/G with M 0-31, L 0-7, G 0-255, or 0-65535), ignoring it",
                    index,
                    ov["address"],
                )
                return None
        has_device = (ov.get("device_id") or ov.get("device_name")) and ov.get(
            "channel"
        ) is not None
        if has_device and str(ov["channel"]).strip() == "0":
            _LOGGER.warning(
                "Override 'actuators' entry %d: channel counts from 1, as in LUXORplug, "
                "ignoring it",
                index,
            )
            return None
        if address is None and not has_device:
            _LOGGER.warning(
                "Override 'actuators' entry %d needs an address, or device_id/device_name "
                "plus channel, ignoring it",
                index,
            )
            return None
        device_class = ov.get("device_class") if platform == "switch" else None
        if device_class is not None and device_class not in self.ACTUATOR_DEVICE_CLASSES:
            _LOGGER.warning(
                "Override 'actuators' entry %d: unsupported device_class %r, ignoring the class",
                index,
                device_class,
            )
            device_class = None
        for key in ("name", "icon"):
            if ov.get(key) is not None and not isinstance(ov[key], str):
                _LOGGER.warning(
                    "Override 'actuators' entry %d: %s must be text, ignoring it", index, key
                )
                ov = {**ov, key: None}
        return {
            "index": index,
            "address": address,
            "device_id": ov.get("device_id"),
            "device_name": ov.get("device_name"),
            "channel": None if ov.get("channel") is None else str(ov["channel"]),
            "platform": platform,
            "device_class": device_class,
            "name": ov.get("name"),
            "icon": ov.get("icon"),
        }

    @classmethod
    def _checked_address(cls, addr: Any) -> int | None:
        """Like `_normalize_address`, but reject out-of-range parts instead of wrapping."""
        value = cls._normalize_address(addr)
        if value is None or not 0 <= value <= 0xFFFF:
            return None
        if "/" in str(addr):
            main, middle, sub = (int(p) for p in str(addr).split("/"))
            if not (0 <= main <= 31 and 0 <= middle <= 7 and 0 <= sub <= 255):
                return None
        return value

    def get_actuator_override(
        self,
        device_id: str,
        device_name: str,
        channel: int | str | None,
        control_address: int | None,
    ) -> dict[str, Any] | None:
        """Return the first valid `actuators:` entry that matches this channel."""
        for entry in self._validated_actuator_entries():
            if entry["address"] is not None:
                matched = entry["address"] == control_address
            else:
                same_device = entry["device_id"] == device_id or entry["device_name"] == device_name
                # The LXP counts channels from 0, LUXORplug and the device label from 1
                matched = same_device and entry["channel"] == _label(channel)
            if matched:
                self._matched_actuator_entries.add(entry["index"])
                return {k: entry[k] for k in ("platform", "device_class", "name", "icon")}
        return None

    def log_unmatched_actuator_overrides(self) -> None:
        """Warn about valid `actuators:` entries that matched no channel."""
        for entry in self._validated_actuator_entries():
            if entry["index"] not in self._matched_actuator_entries:
                _LOGGER.warning(
                    "Override 'actuators' entry %d matched no actuator channel "
                    "that can be a light or switch "
                    "(address=%s, device_id=%s, device_name=%s, channel=%s)",
                    entry["index"],
                    entry["address"],
                    entry["device_id"],
                    entry["device_name"],
                    entry["channel"],
                )

    def apply_overrides(self, entities: list[MappedEntity]) -> None:
        """Apply sensor overrides from configuration.

        Creates new MappedEntity instances for each valid override and appends
        to the entities list. Invalid overrides are logged and skipped.

        Args:
            entities: List to append override entities to (modified in-place)
        """
        sensors = self._overrides.get("sensors", [])
        if not sensors:
            return

        for ov in sensors:
            try:
                role = ov.get("role")
                address = ov.get("address")
                name = ov.get("name") or role
                device_name = ov.get("device_name") or ov.get("device") or "Overrides"
                device_id = ov.get("device_id") or "overrides"

                if not role or not address:
                    _LOGGER.warning("Override entry missing role/address: %s", ov)
                    continue

                # Normalize address to int
                addr_int = self._normalize_address(address)
                if addr_int is None:
                    _LOGGER.warning("Invalid override address: %s", address)
                    continue

                # Map sensor role
                # Allow override of unit/device_class
                unit = ov.get("unit") or self._detector.get_unit(role)
                device_class = ov.get("device_class") or self._detector.get_device_class(role)

                entity = MappedEntity(
                    platform=Platform.SENSOR,
                    unique_id=f"{device_id}_{addr_int}",
                    name=name,
                    device_name=device_name,
                    device_id=device_id,
                    entity_type=role.lower(),
                    datapoints={role: addr_int},
                    attributes={
                        "device_class": device_class,
                        "unit_of_measurement": unit,
                        "channel": ov.get("channel"),
                        "serial_number": ov.get("serial_number"),
                        "knx_address": ov.get("individual_address"),
                    },
                    parameters={},  # No LXP parameters for overrides
                )

                entities.append(entity)
                _LOGGER.debug("Applied override sensor '%s' (%s) at %s", name, role, address)
            except Exception as err:
                _LOGGER.error("Failed to apply override %s: %s", ov, err)

    @staticmethod
    def _normalize_address(addr: Any) -> int | None:
        """Convert GA string 'M/L/G' or int-like to int encoding used in LXP.

        Supports three formats:
        - Integer: 2563 → 2563
        - Decimal string: "2563" → 2563
        - GA string: "1/2/3" → (1 << 11) | (2 << 8) | 3 = 2563

        Args:
            addr: Address in various formats (int, str)

        Returns:
            Integer-encoded address or None if invalid

        Example:
            >>> OverrideHandler._normalize_address("1/2/3")
            2563
            >>> OverrideHandler._normalize_address(2563)
            2563
        """
        try:
            if isinstance(addr, int):
                return addr
            s = str(addr).strip()
            if "/" in s:
                parts = s.split("/")
                if len(parts) != 3:
                    return None
                m, l, g = (int(p) for p in parts)
                return (m << 11) | (l << 8) | g
            # Decimal string
            return int(s)
        except (ValueError, IndexError, TypeError):
            return None
