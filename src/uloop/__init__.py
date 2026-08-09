"""Universal Loop Engineering CLI."""

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _version

try:  # Single source of truth: the installed distribution metadata.
    __version__ = _version("universal-loop")
except PackageNotFoundError:  # running from a source tree without an install
    __version__ = "0.0.0+unknown"

__all__ = ["__version__"]
