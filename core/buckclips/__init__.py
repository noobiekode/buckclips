"""buckclips core: gameplay-aware highlight detection and clip rendering."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("buckclips-core")
except PackageNotFoundError:  # running from a source tree without installation
    __version__ = "0.0.0+unknown"

__all__ = ["__version__"]
