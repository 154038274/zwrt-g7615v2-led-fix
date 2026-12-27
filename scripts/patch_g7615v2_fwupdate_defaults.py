#!/usr/bin/env python3
"""
Seed factory-default luci-app-fwupdate settings for the G7615V2 build.

The baked defaults live in the installed `/etc/config/fwupdate` shipped by
the fwupdate package, so they survive a flash or factory reset and stay
editable in LuCI afterwards:

    repo          154038274/zwrt-g7615v2-led-fix
                  this builder's GitHub Releases; the sysupgrade images there
                  already carry the SHA-256 `digest` field.
    device_match  g7615v2
                  manual keyword (substring match) so the sysupgrade image
                  name `...zte_g7615v2-...` is recognised on this ONT.

`api_url` is left empty: the check/download go straight to the GitHub repo
above. `mirror` / `proxy` stay empty as well.

The script is idempotent and aborts loudly if the upstream config layout no
longer matches.

Usage:
    python3 patch_g7615v2_fwupdate_defaults.py <zwrt_dir>
"""

from __future__ import annotations

import sys
from pathlib import Path

CONFIG_REL = "package/utils/fwupdate/files/fwupdate.config"

REPO = "154038274/zwrt-g7615v2-led-fix"
DEVICE_MATCH = "g7615v2"

# option -> baked value
DEFAULTS = {
    "repo": REPO,
    "device_match": DEVICE_MATCH,
}

TAB = "\t"


def upsert_option(lines: list[str], key: str, value: str) -> list[str]:
    """Ensure an active `option <key> '<value>'` line in the main section.

    Updates an existing active option in place; converts a commented
    `#option <key> ''` line; otherwise inserts the active option right after
    the `config fwupdate 'main'` header.
    """
    in_main = False
    header_idx: int | None = None
    active_idx: int | None = None
    commented_idx: int | None = None

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("config "):
            in_main = stripped.endswith("'main'")
            if in_main:
                header_idx = idx
            continue
        if not in_main:
            continue
        if stripped.startswith(f"option {key} "):
            active_idx = idx
        elif stripped == f"#option {key} ''":
            commented_idx = idx

    active_line = f"{TAB}option {key} '{value}'\n"

    if active_idx is not None:
        lines[active_idx] = active_line
    elif commented_idx is not None:
        lines[commented_idx] = active_line
    else:
        if header_idx is None:
            sys.exit(f"[fwupdate-defaults] `config fwupdate 'main'` header not found in {CONFIG_REL}")
        lines.insert(header_idx + 1, active_line)

    return lines


def patch_config(text: str) -> str:
    lines = text.splitlines(keepends=True)
    if not lines or not lines[0].strip().startswith("config fwupdate"):
        sys.exit(f"[fwupdate-defaults] unexpected config header in {CONFIG_REL}")

    for key, value in DEFAULTS.items():
        lines = upsert_option(lines, key, value)

    return "".join(lines)


def verify(text: str) -> None:
    checks = {
        "repo baked": f"option repo '{REPO}'" in text,
        "device_match baked": f"option device_match '{DEVICE_MATCH}'" in text,
        "default repo replaced": "cnjn/immortalwrt" not in text,
        "no api_url seed": "option api_url" not in text,
    }
    for label, ok in checks.items():
        if not ok:
            sys.exit(f"[fwupdate-defaults] verification failed: {label}")


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    config = root / CONFIG_REL
    if not config.is_file():
        sys.exit(f"[fwupdate-defaults] config not found: {config}")

    text = patch_config(config.read_text(encoding="utf-8"))
    verify(text)
    config.write_text(text, encoding="utf-8")

    print(
        f"[fwupdate-defaults] OK: factory defaults repo={REPO}, "
        f"device_match={DEVICE_MATCH} (LuCI-editable)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
