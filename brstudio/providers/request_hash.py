"""The request hash: one stable key per provider request, for the cache and the cost ledger.

Two requests that would produce the same response get the same hash, however their params were
ordered. Any change to the provider, the vendor model id, a param or an input file's content
gives a new hash. `provider_calls.request_hash` stores it, and `ResponseCache` files by it.
"""

import re
from collections.abc import Mapping

from brstudio.hashing import canonical_json, sha256_hex

# Bump when the hashed payload's shape changes, so new keys never collide with old cache entries.
FORMAT_VERSION = 1
_SHA256 = re.compile(r"[0-9a-f]{64}")


def request_hash(
    *,
    provider: str,
    model: str,
    params: Mapping[str, object],
    inputs: Mapping[str, str] | None = None,
) -> str:
    """The SHA-256 of the canonical JSON of the request.

    `model` is the vendor model id actually called (from the registry), not the registry key,
    so remapping a key to a new model never serves the old model's cached answer. `params` must
    be JSON values exactly as sent. `inputs` maps each input file's role, such as `keyframe`, to
    the SHA-256 of its contents, so a changed file changes the hash even if its path doesn't.
    """
    for name, value in (("provider", provider), ("model", model)):
        if not value.strip():
            raise ValueError(f"{name} must not be blank")
    files = dict(inputs or {})
    for role, digest in files.items():
        if not _SHA256.fullmatch(digest):
            raise ValueError(f"input {role!r} must be a SHA-256 (64 lowercase hex), got {digest!r}")
    payload = {
        "v": FORMAT_VERSION,
        "provider": provider,
        "model": model,
        "params": dict(params),
        "inputs": files,
    }
    return sha256_hex(canonical_json(payload).encode("utf-8"))
