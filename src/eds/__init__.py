"""EDS Blueprint: a health-data warehouse platform with compliance as code."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("eds-blueprint")
except PackageNotFoundError:  # running from a source tree that was never installed
    __version__ = "0.0.0"

__all__ = ["__version__"]
