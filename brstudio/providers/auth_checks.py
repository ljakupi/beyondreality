"""Every vendor's `<vendor> auth` doctor check, on one shared HTTP client the caller closes."""

import httpx

from brstudio.config.models import ModelRegistry, Provider
from brstudio.config.secrets import SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.providers.anthropic.auth import AnthropicAuthProbe
from brstudio.providers.auth import AuthCheck, Probe, auth_sender
from brstudio.providers.clock import Clock, SystemClock
from brstudio.providers.elevenlabs.auth import ElevenLabsAuthProbe
from brstudio.providers.higgsfield.auth import HiggsfieldAuthProbe
from brstudio.providers.openai.auth import OpenAIAuthProbe


def auth_checks(
    settings: Settings,
    store: SecretStore,
    http: httpx.AsyncClient,
    registry: ModelRegistry,
    clock: Clock | None = None,
) -> list[AuthCheck]:
    """An auth check per vendor, in SecretName order. Offline, each one reports SKIP."""
    probes: dict[Provider, tuple[SecretName, Probe]] = {
        Provider.OPENAI: (SecretName.OPENAI, OpenAIAuthProbe(registry)),
        Provider.ANTHROPIC: (SecretName.ANTHROPIC, AnthropicAuthProbe(registry)),
        Provider.ELEVENLABS: (SecretName.ELEVENLABS, ElevenLabsAuthProbe()),
        Provider.HIGGSFIELD: (SecretName.HIGGSFIELD, HiggsfieldAuthProbe(registry)),
    }
    timer = clock or SystemClock()
    return [
        AuthCheck(
            provider=provider,
            secret=secret,
            probe=probe,
            store=store,
            sender=auth_sender(http, provider, timer),
            offline=settings.offline,
        )
        for provider, (secret, probe) in probes.items()
    ]
