"""The trivial Phase 1 test — proves the CI skeleton runs."""

from arachne import __version__


def test_version_is_defined() -> None:
    assert __version__ == "0.1.0"
