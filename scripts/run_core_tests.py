"""Run tests that do not require a Home Assistant installation."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path


CORE_MODULES = (
    "tests.test_async_delivery",
    "tests.test_delivery",
    "tests.test_domain",
    "tests.test_google_health",
    "tests.test_oauth",
    "tests.test_oauth_store",
    "tests.test_queue",
)

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    sys.path.insert(0, str(ROOT))
    package_name = "custom_components.mi_scale_google_health"
    package = types.ModuleType(package_name)
    package.__path__ = [str(ROOT / "custom_components" / "mi_scale_google_health")]
    sys.modules[package_name] = package
    suite = unittest.defaultTestLoader.loadTestsFromNames(CORE_MODULES)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful())


if __name__ == "__main__":
    main()
