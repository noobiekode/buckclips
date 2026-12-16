"""buckclips core: gameplay-aware highlight detection and clip rendering."""

import os
from importlib.metadata import PackageNotFoundError, version

# LiteLLM's default "DEV" mode calls dotenv.load_dotenv() on import, which searches
# upward from LiteLLM's *install* directory. With a virtualenv inside a checkout it
# finds that checkout's .env whatever the current directory is, bypassing our own
# rule (./.env only, and never when load_dotenv_file=False) and putting API keys
# into runs and tests that were meant to have none. buckclips loads .env itself
# (buckclips.config); "PRODUCTION" turns off only LiteLLM's loading.
os.environ.setdefault("LITELLM_MODE", "PRODUCTION")

try:
    __version__ = version("buckclips-core")
except PackageNotFoundError:  # running from a source tree without installation
    __version__ = "0.0.0+unknown"

__all__ = ["__version__"]
