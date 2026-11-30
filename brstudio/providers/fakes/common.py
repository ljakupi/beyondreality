"""What every fake shares: a stable request hash and a $0 receipt."""

from dataclasses import fields, is_dataclass
from decimal import Decimal
from enum import Enum
from pathlib import Path

from brstudio.db.models import CostSource
from brstudio.hashing import canonical_json, sha256_hex
from brstudio.providers.calls import CallReceipt


def fake_request_hash(request: object) -> str:
    """A SHA-256 of the request's type and fields, so equal requests get equal answers."""
    payload = {"fake": type(request).__name__, "request": _plain(request)}
    return sha256_hex(canonical_json(payload).encode("utf-8"))


def free_receipt(request: object) -> CallReceipt:
    """A fake call costs nothing and writes no ledger row."""
    return CallReceipt(
        request_hash=fake_request_hash(request),
        cached=False,
        cost_usd=Decimal(0),
        cost_source=CostSource.REPORTED,
        call_id=None,
    )


def _plain(value: object) -> object:
    """A request as JSON values: dataclasses become objects, paths strings, tuples lists."""
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _plain(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Path | Enum):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    return value
