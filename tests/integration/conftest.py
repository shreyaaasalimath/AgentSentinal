import os
import signal

import pytest

from tests.support import harness as h


def pytest_collection_modifyitems(config, items):
    if not h.stack_up():
        skip = pytest.mark.skip(reason="local stack not running (make dev)")
        for it in items:
            it.add_marker(skip)


@pytest.fixture
def fresh():
    h.clear_faults()
    h.reseed()
    yield
    h.clear_faults()


@pytest.fixture
def paused_worker():
    """Pause the long-running dev worker (SIGSTOP) so a test can drive a specific worker process."""
    pid_file = h.ROOT / ".run/worker.pid"
    pid = int(pid_file.read_text()) if pid_file.exists() else None
    if pid:
        os.kill(pid, signal.SIGSTOP)
    try:
        yield pid
    finally:
        if pid:
            os.kill(pid, signal.SIGCONT)
