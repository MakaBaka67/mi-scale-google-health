"""Build a reviewable archive for private manual Home Assistant deployment."""

from __future__ import annotations

import hashlib
import json
import tarfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "mi_scale_google_health"
MANIFEST = COMPONENT / "manifest.json"
DIST = ROOT / "dist"


def component_version() -> str:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    version = manifest.get("version")
    if not isinstance(version, str) or not version:
        raise ValueError("Component manifest must declare a non-empty version")
    return version


def source_files() -> list[Path]:
    files = [
        path
        for path in COMPONENT.rglob("*")
        if path.is_file()
        and "__pycache__" not in path.parts
        and path.suffix not in {".pyc", ".pyo"}
    ]
    if not files:
        raise ValueError("Component source tree is empty")
    return sorted(files)


def main() -> None:
    DIST.mkdir(exist_ok=True)
    archive = DIST / f"mi_scale_google_health-{component_version()}.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle:
        for source in source_files():
            bundle.add(source, arcname=source.relative_to(ROOT), recursive=False)

    checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
    checksum_path = archive.with_suffix(archive.suffix + ".sha256")
    checksum_path.write_text(f"{checksum}  {archive.name}\n", encoding="ascii")
    print(archive.relative_to(ROOT))
    print(checksum_path.relative_to(ROOT))


if __name__ == "__main__":
    main()
