"""The configuration each real adapter runs with, built in one place.

The factory builds the adapters with it, and the dry run's estimators price requests with it,
so an estimate is always made for the request the live adapter would send (ADR 0025).
"""

from dataclasses import dataclass

from brstudio.config.models import ModelRegistry
from brstudio.providers.anthropic.critic import AnthropicConfig
from brstudio.providers.elevenlabs.common import ElevenLabsConfig
from brstudio.providers.higgsfield.common import HiggsfieldConfig
from brstudio.providers.openai.text import OpenAIConfig


@dataclass(frozen=True, slots=True)
class AdapterConfigs:
    """One config per vendor."""

    openai: OpenAIConfig
    anthropic: AnthropicConfig
    elevenlabs: ElevenLabsConfig
    higgsfield: HiggsfieldConfig


def adapter_configs(registry: ModelRegistry) -> AdapterConfigs:
    """The vendors' configs for `registry`, with their shipped defaults."""
    return AdapterConfigs(
        openai=OpenAIConfig(registry=registry),
        anthropic=AnthropicConfig(registry=registry),
        elevenlabs=ElevenLabsConfig(registry=registry),
        higgsfield=HiggsfieldConfig(registry=registry),
    )
