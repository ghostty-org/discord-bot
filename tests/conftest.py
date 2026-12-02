from typing import TYPE_CHECKING

import pytest

from app.bot import set_caches

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def caches() -> Iterator[None]:
    # Cache lookups read bot-owned context variables; provide fresh caches per test.
    tokens = set_caches()
    yield
    for token in tokens:
        token.var.reset(token)
