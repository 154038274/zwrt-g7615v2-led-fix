#!/usr/bin/env python3
"""
Seed the WLAN lamp as a factory-default netdev LED for the ZTE ZXHN G7615V2
(vid=77), through the board-level `01_leds` uci-defaults pipeline.

Baked default (factory fresh / after reset), still editable in LuCI:

    sysfs  green:wlan
    trigger netdev
    dev     phy0-ap0   (2.4G AP; one LED = one netdev, no 5G entry)
    mode    link tx rx

The seed is gated on `board_name`, so the shared zx279133 base-files do not
seed a phy0-ap0 netdev LED on other boards. No custom daemon or polling loop
is added. The DTS `phy0tpt` native trigger on this board is left untouched.

The script is idempotent and aborts loudly if the upstream 01_leds layout no
longer matches.

Usage:
    python3 patch_g7615v2_wlan_led.py <zwrt_dir>
"""

from __future__ import annotations

import sys
from pathlib import Path

LEDS_REL = (
    "target/linux/zte/zx279133/base-files/etc/board.d/01_leds"
)

MARKER = "# G7615V2: bind the WLAN lamp to the 2.4G AP."

ANCHOR = "board_config_update\n"
SEED_BLOCK = (
    "board_config_update\n"
    "\n"
    "# G7615V2: bind the WLAN lamp to the 2.4G AP. Kept board-specific so the\n"
    "# shared zx279133 base-files do not seed a phy0-ap0 netdev LED on other boards.\n"
    "if [ \"$(board_name)\" = \"zte,g7615v2\" ] || [ \"$(board_name)\" = \"zte,zxhn-g7615v2\" ]; then\n"
    "\tucidef_set_led_netdev \"wlan\" \"WIFI2G\" \"green:wlan\" \"phy0-ap0\" \"link tx rx\"\n"
    "fi\n"
)


def patch_leds(text: str) -> str:
    if MARKER in text:
        return text  # already injected

    if ANCHOR not in text:
        sys.exit("[wlan-led] board_config_update anchor not found in 01_leds")

    return text.replace(ANCHOR, SEED_BLOCK, 1)


def verify(text: str) -> None:
    checks = {
        "wlan seed marker": MARKER in text,
        "board-name gate": 'zte,g7615v2' in text and 'zte,zxhn-g7615v2' in text,
        "wlan section key": 'ucidef_set_led_netdev "wlan"' in text,
        "wlan sysfs": '"green:wlan"' in text,
        "2G AP device": '"phy0-ap0"' in text,
        "mode link tx rx": '"link tx rx"' in text,
    }
    for label, ok in checks.items():
        if not ok:
            sys.exit(f"[wlan-led] verification failed: {label}")


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    leds = root / LEDS_REL
    if not leds.is_file():
        sys.exit(f"[wlan-led] 01_leds not found: {leds}")

    text = patch_leds(leds.read_text(encoding="utf-8"))
    verify(text)
    leds.write_text(text, encoding="utf-8")

    print("[wlan-led] OK: factory default green:wlan = netdev phy0-ap0 link tx rx (board-gated, LuCI-editable)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
