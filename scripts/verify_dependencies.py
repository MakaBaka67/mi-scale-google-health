"""Fail if the integration gains unreviewed third-party dependencies."""

from __future__ import annotations

import json
from pathlib import Path
import tomllib


def main() -> None:
    data = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    dependencies = data["project"].get("dependencies", [])
    optional = data["project"].get("optional-dependencies", {})
    if dependencies:
        raise SystemExit("Runtime dependencies require a license and vulnerability review")
    if optional:
        raise SystemExit("Optional dependencies require a license and vulnerability review")
    manifest = json.loads(
        Path("custom_components/mi_scale_google_health/manifest.json").read_text(encoding="utf-8")
    )
    if manifest.get("requirements"):
        raise SystemExit("Custom-component requirements require a license and vulnerability review")
    print(
        "Dependency review: no runtime, optional, or component dependencies declared."
    )


if __name__ == "__main__":
    main()
