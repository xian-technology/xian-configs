from contextlib import contextmanager

import pytest


@pytest.fixture
def file_limit():
    """Make the kernel fail a real write, then restore the process limit."""
    resource = pytest.importorskip("resource")

    @contextmanager
    def limit(size):
        limits = resource.getrlimit(resource.RLIMIT_FSIZE)
        try:
            resource.setrlimit(resource.RLIMIT_FSIZE, (size, limits[1]))
            yield
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, limits)

    return limit
