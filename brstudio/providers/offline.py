"""The offline guard every real adapter calls first. A leaf module, so adapters can import it
without importing the factory that imports them."""

from brstudio.config.settings import Settings
from brstudio.errors import OfflineModeError


def require_online(settings: Settings, adapter: str) -> None:
    """Refuse to build a real adapter while offline mode (BR_OFFLINE or --offline) is on."""
    if settings.offline:
        raise OfflineModeError(
            f"{adapter} calls a paid API, and offline mode is on (BR_OFFLINE or --offline)"
        )
