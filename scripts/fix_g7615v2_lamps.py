#!/usr/bin/env python3
"""
ZTE ZXHN G7615V2 front-panel LED overlay applied to the checked-out upstream
fxfall/ZWRT tree by the cloud-compile workflow.

Real-machine verified mapping (vid=77, this ONT):

  panel silk   physical        role/LED node    controlled by
  -----------  --------------  ---------------  --------------------------
  电源灯       gpio1.6         led-power        LED subsystem (boot/upgrade)
  WLAN 灯      gpio1.13        led-wlan         phy0tpt native trigger
  宽带灯       gpio1.12        led-net  / net   zte-pond net role
  光纤接入灯   PWM ch.3 p0-13  led-pon  / pon  zte-pond pon role
  光信号红灯   gpio1.11        led-los  / los   zte-pond los role
  WPS         gpio0.6         led-wps          native LED subsystem

Upstream `next` already carries the merged DTS mapping: led-net (gpio1.12),
the PWM3 inverted led-pon node, the WPS / rfkill buttons, and the kmod-leds-pwm
board package. This overlay therefore keeps only the deltas specific to this
ONT's BOM batch:

  1. Swap the power/wlan GPIOs: power gpio1.13 -> gpio1.6, wlan gpio1.6 ->
     gpio1.13; the wlan node keeps its phy0tpt trigger.
  2. Keeps the WPS gpio0.5 -> gpio0.6 delta.

The power/wlan swap is specific to this ONT's BOM batch (upstream keeps the
opposite assignment to stay compatible with the other recorded batch). This
overlay ships no shell polling daemon, does not remove phy0tpt, and does not
write the PWM chip directly from userspace.

The script is idempotent and aborts loudly if the upstream DTS layout no
longer matches.

Usage:
    python3 fix_g7615v2_lamps.py <zwrt_dir>
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

DTS_REL = (
    "target/linux/zte/files/arch/arm64/boot/dts/zte/"
    "zx279133-zte-g7615v2.dts"
)


def _fix_node_gpio(text: str, anchor: str, old: str, new: str) -> str:
    """Replace the gpios line inside one node block; node-aware and idempotent."""
    pat = re.compile(
        r"(?P<head>" + re.escape(anchor) + r"\s*\{)(?P<body>.*?)(\n\t\t\};)",
        re.S,
    )
    m = pat.search(text)
    if not m:
        sys.exit(f"[led-fix] node not found: {anchor!r}")
    body = m.group("body")
    if new in body:
        return text  # already fixed
    if old not in body:
        sys.exit(f"[led-fix] {anchor}: expected {old} not in node")
    body2 = body.replace(old, new, 1)
    return text[: m.start("body")] + body2 + text[m.end("body") :]


def patch_dts(text: str) -> str:
    # 1. WPS gpio0.5 -> gpio0.6.
    wps_old = "<&gpio0 5 GPIO_ACTIVE_LOW>"
    wps_new = "<&gpio0 6 GPIO_ACTIVE_LOW>"
    if wps_new not in text:
        if wps_old not in text:
            sys.exit("[led-fix] led-wps gpio0.5 not found in DTS")
        text = text.replace(wps_old, wps_new, 1)

    # 2. power/wlan swap for this BOM batch; wlan keeps its phy0tpt trigger.
    text = _fix_node_gpio(
        text, "led_power: led-power",
        "<&gpio1 13 GPIO_ACTIVE_LOW>", "<&gpio1 6 GPIO_ACTIVE_LOW>",
    )
    text = _fix_node_gpio(
        text, "led-wlan",
        "<&gpio1 6 GPIO_ACTIVE_LOW>", "<&gpio1 13 GPIO_ACTIVE_LOW>",
    )

    return text


def _node_body(text: str, anchor: str) -> str:
    m = re.search(
        re.escape(anchor) + r"\s*\{(.*?)(\n\t\t\};)", text, re.S
    )
    if not m:
        sys.exit(f"[led-fix] verification: node not found {anchor}")
    return m.group(1)


def verify(text: str) -> None:
    checks = {
        "wps gpio0.6": '<&gpio0 6 GPIO_ACTIVE_LOW>' in text,
        "net gpio1.12": 'led-net' in text and '<&gpio1 12 GPIO_ACTIVE_LOW>' in text,
        "pon PWM3 inverted": '<&pwm 3 1000000 PWM_POLARITY_INVERTED>' in text,
    }
    power = _node_body(text, "led_power: led-power")
    wlan = _node_body(text, "led-wlan")
    checks["power gpio1.6"] = '<&gpio1 6 GPIO_ACTIVE_LOW>' in power
    checks["wlan gpio1.13"] = '<&gpio1 13 GPIO_ACTIVE_LOW>' in wlan
    checks["wlan keeps phy0tpt"] = 'linux,default-trigger = "phy0tpt"' in wlan
    for label, ok in checks.items():
        if not ok:
            sys.exit(f"[led-fix] verification failed: {label}")


def main() -> int:
    if len(sys.argv) != 2:
        print(f"Usage: {sys.argv[0]} <zwrt_dir>", file=sys.stderr)
        return 2

    zwrt = Path(sys.argv[1])
    dts = zwrt / DTS_REL
    if not dts.is_file():
        sys.exit(f"[led-fix] DTS not found: {dts}")

    dts_text = patch_dts(dts.read_text(encoding="utf-8"))
    verify(dts_text)
    dts.write_text(dts_text, encoding="utf-8")

    print("[led-fix] OK: power=gpio1.6, wlan=gpio1.13(phy0tpt), wps=gpio0.6; net/pon/los inherited from upstream")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
