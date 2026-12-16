#!/usr/bin/env python3
"""Test script for LXP parser."""

import asyncio
import sys
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

# Add custom_components to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from custom_components.luxor_living.lxp_parser import LXPCache, LXPParser


@pytest.mark.parametrize("content", ["not xml", ""])
async def test_non_xml_file_raises_value_error(tmp_path, content):
    """The config flow only maps ValueError to invalid_lxp."""
    path = tmp_path / "broken.lxp"
    path.write_text(content)
    with pytest.raises(ValueError):
        await LXPParser(path).parse()


@settings(deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(data=st.binary(max_size=80))
@example(data=b'<?xml version="1.0" encoding="nope"?><a/>')
def test_any_file_parses_or_raises_value_error(tmp_path, data):
    """Whatever gets uploaded, the config flow only handles ValueError."""
    path = tmp_path / "any.lxp"
    path.write_bytes(data)
    try:
        asyncio.run(LXPParser(path).parse())
    except ValueError:
        pass


async def main():
    """Test the LXP parser."""
    # Check if file provided as argument
    if len(sys.argv) > 1:
        lxp_file = Path(sys.argv[1])
    else:
        lxp_file = Path(__file__).parent.parent / "data" / "test_project.lxp"

        if not lxp_file.exists():
            lxp_file = Path("/home/user/projects/large_family_project.lxp")

        if not lxp_file.exists():
            lxp_file = Path("/home/user/projects/large_family_project_old.lxp")

    if not lxp_file.exists():
        print(f"❌ LXP file not found: {lxp_file}")
        return

    print(f"📄 Parsing: {lxp_file.name}")
    print("=" * 60)

    cache = LXPCache()
    project = await cache.get_or_parse(lxp_file, include_unaffected=True)

    print(f"\n🏠 Project: {project.name}")
    print(f"🌐 Gateway: {project.gateway_address}:{project.gateway_port}")
    print(f"📦 Devices: {len(project.devices)}")
    print("\n" + "=" * 60)

    for device in project.devices:
        print(f"\n📟 Device: {device.name} ({device.serial_number})")
        print(f"   Address: {device.address}")

        if device.actuators:
            print(f"   🔌 Actuators: {len(device.actuators)}")
            for act in device.actuators:
                print(f"      • {act.name} (Ch {act.channel})")
                for dp in act.datapoints:
                    print(f"         - {dp.role}: {dp.address}")

        if device.sensors:
            print(f"   📡 Sensors: {len(device.sensors)}")
            for sens in device.sensors:
                print(f"      • {sens.name} (Ch {sens.channel})")
                for dp in sens.datapoints:
                    print(f"         - {dp.role}: {dp.address}")

    print("\n" + "=" * 60)
    print(f"✅ Successfully parsed {len(project.devices)} devices!")

    # Statistics
    total_actuators = sum(len(d.actuators) for d in project.devices)
    total_sensors = sum(len(d.sensors) for d in project.devices)
    total_datapoints = sum(len(a.datapoints) for d in project.devices for a in d.actuators) + sum(
        len(s.datapoints) for d in project.devices for s in d.sensors
    )

    print("\n📊 Statistics:")
    print(f"   Actuators: {total_actuators}")
    print(f"   Sensors: {total_sensors}")
    print(f"   Datapoints: {total_datapoints}")


if __name__ == "__main__":
    asyncio.run(main())
