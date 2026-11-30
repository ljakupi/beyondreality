"""The request hash: one stable key per provider request, for the cache and the cost ledger.

Two requests that would produce the same response get the same hash, however their params were
ordered. Any change to the provider, the vendor model id, a param or an input file's content
gives a new hash. `provider_calls.request_hash` stores it, and `ResponseCache` files by it.
"""

from collections.abc import Mapping

from brstudio.config.models import Provider
from brstudio.hashing import canonical_json, is_sha256, sha256_hex

# Bump when the hashed payload's shape changes, so new keys never collide with old cache entries.
FORMAT_VERSION = 1


def request_hash(
    *,
    provider: Provider,
    model: str,
    params: Mapping[str, object],
    inputs: Mapping[str, str] | None = None,
) -> str:
    """The SHA-256 of the canonical JSON of the request.

    `provider` must be a registered Provider; a name such as "OpenAI" is refused rather than
    hashed as a different provider. `model` is the vendor model id actually called (from the
    registry), not the registry key, so remapping a key never serves the old model's cached
    answer. `params` must be JSON values exactly as sent. `inputs` maps each input file's role,
    such as `keyframe`, to the SHA-256 of its contents, so a changed file changes the hash.

    Bad arguments raise ValueError (and non-JSON params TypeError, from canonical_json). They
    are bugs in the calling adapter, not runtime events, so they aren't BrStudioErrors.
    """
    vendor = Provider(provider)
    if not model.strip():
        raise ValueError("model must not be blank")
    files = dict(inputs or {})
    for role, digest in files.items():
        if not is_sha256(digest):
            raise ValueError(f"input {role!r} must be a SHA-256 (64 lowercase hex), got {digest!r}")
    payload = {
        "v": FORMAT_VERSION,
        "provider": vendor.value,
        "model": model,
        "params": dict(params),
        "inputs": files,
    }
    return sha256_hex(canonical_json(payload).encode("utf-8"))
