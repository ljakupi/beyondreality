import pytest

from brstudio.errors import BrStudioError


class _SampleError(BrStudioError):
    pass


def test_brstudio_error_catches_subclasses() -> None:
    with pytest.raises(BrStudioError, match="boom"):
        raise _SampleError("boom")
