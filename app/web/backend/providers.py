"""What differs between LLM providers, by the prefix of a LiteLLM model name (`<provider>/<model>`; a gateway nests another)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Provider:
    prefix: str                       # litellm model prefix, including the slash
    prompt_caching: bool = False      # accepts cache_control on a content block
    caching_models: tuple[str, ...] = ()  # or only for model names starting with one of these
    gateway: bool = False             # serves other providers' models under its own prefix


REGISTRY: tuple[Provider, ...] = (
    Provider(prefix="anthropic/", prompt_caching=True),
    Provider(prefix="openrouter/", gateway=True),
    Provider(prefix="openai/"),
    Provider(prefix="azure/"),
    Provider(prefix="gemini/"),
    Provider(prefix="vertex_ai/",
             caching_models=("claude",)),
    # Bedrock model ids are dotted (anthropic.claude-...), not a nested prefix,
    # so caching is matched on the name rather than resolved through `inner`.
    Provider(prefix="bedrock/", gateway=True,
             caching_models=("anthropic.",)),
    # Mistral has no cache_control block (docs.mistral.ai, read 2026-10-23).
    Provider(prefix="mistral/"),
    Provider(prefix="ollama_chat/"),
    Provider(prefix="ollama/"),
)

# Longest prefix first so `openrouter/` is never shadowed by a shorter match and
# `ollama_chat/` wins over `ollama/`.
_BY_LENGTH = tuple(sorted(REGISTRY, key=lambda p: len(p.prefix), reverse=True))

# Anything litellm can route but we have no record for: usable, not curated.
UNKNOWN = Provider(prefix="")


def of(model: str) -> Provider:
    """The provider record for a model string, or UNKNOWN."""
    for provider in _BY_LENGTH:
        if model.startswith(provider.prefix):
            return provider
    return UNKNOWN


def supports_prompt_caching(model: str) -> bool:
    """Caching is the model's property, so resolve through a gateway to it.

    OpenRouter passes cache_control through to Anthropic, so
    openrouter/anthropic/* caches while openrouter/meta-llama/* does not.
    """
    provider = of(model)
    name = model[len(provider.prefix):]
    if provider.prompt_caching or name.startswith(provider.caching_models):
        return True
    return provider.gateway and supports_prompt_caching(name)
