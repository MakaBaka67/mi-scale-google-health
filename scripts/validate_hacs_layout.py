"""Validate the repository invariants required for a HACS custom integration."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENTS = ROOT / "custom_components"
REQUIRED_MANIFEST_KEYS = {
    "domain",
    "name",
    "codeowners",
    "config_flow",
    "documentation",
    "issue_tracker",
    "version",
}


def fail(message: str) -> None:
    print(f"HACS layout error: {message}", file=sys.stderr)
    raise SystemExit(1)


def main() -> None:
    components = sorted(path for path in COMPONENTS.iterdir() if path.is_dir())
    if len(components) != 1:
        fail("exactly one integration directory is required")

    manifest_path = components[0] / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    missing = sorted(REQUIRED_MANIFEST_KEYS - manifest.keys())
    if missing:
        fail(f"manifest is missing: {', '.join(missing)}")
    if not manifest["codeowners"]:
        fail("manifest codeowners must not be empty")
    for key in ("documentation", "issue_tracker"):
        if not str(manifest[key]).startswith("https://github.com/"):
            fail(f"manifest {key} must be a GitHub HTTPS URL")
    if not (ROOT / "hacs.json").is_file():
        fail("hacs.json is required")
    brand_icon = components[0] / "brand" / "icon.png"
    if not brand_icon.is_file():
        fail("custom integrations require brand/icon.png")
    for language in ("en", "es"):
        translation = components[0] / "translations" / f"{language}.json"
        if not translation.is_file():
            fail(f"custom integrations require translations/{language}.json")
        try:
            json.loads(translation.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            fail(f"invalid translations/{language}.json: {error.msg}")
    print(f"HACS layout valid for {manifest['domain']} {manifest['version']}")


if __name__ == "__main__":
    main()
