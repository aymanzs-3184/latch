"""Root conftest. Shared and frozen after Phase 0: it only registers plugins."""

pytest_plugins = ["latch.testing.db"]
