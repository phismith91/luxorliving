"""Build a tiny LXP project for one device with one channel (invented data only).

Only structure comes from real exports: appId, whether the channel is `affected`,
sensor type, the activateRTR parameter and the datapoint role names.
"""

from __future__ import annotations

from xml.sax.saxutils import quoteattr

NS = "http://www.theben.de/LUXORplug/2016/12"


def build_lxp(
    *,
    name: str,
    app_id: str,
    kind: str,
    affected: str,
    roles: list[str],
    sensor_type: str = "",
    parameters: dict[str, str] | None = None,
) -> str:
    """Return LXP XML with one device holding one sensor or actuator channel."""
    dps = "\n".join(
        f'        <datapoint address="{4096 + i}" role={quoteattr(r)} id="dp{i}"/>'
        for i, r in enumerate(roles)
    )
    params = "".join(
        f'        <parameter value={quoteattr(v)} name={quoteattr(k)} type="int"/>\n'
        for k, v in (parameters or {}).items()
    )
    st = f' sensorType="{sensor_type}"' if kind == "sensor" and sensor_type else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="{NS}" name="Synthetic">
  <adapter address="192.168.1.50:3671"/>
  <devices>
    <device serialNumber="SN0" name={quoteattr(name)} appId="{app_id}" address="1.1.1"
            id="dev_0" affected="1">
      <{kind} name="{name} Ch1" channel="1" id="ch_0"{st} affected="{affected}">
{params}{dps}
      </{kind}>
    </device>
  </devices>
</project>
"""
