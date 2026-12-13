import httpx
import pytest

from tests.support import harness as h

GATEWAY = h.GATEWAY or "http://127.0.0.1:8080"


def pytest_collection_modifyitems(config, items):
    if not h.stack_up():
        skip = pytest.mark.skip(reason="local stack not running (make dev)")
        for it in items:
            it.add_marker(skip)


@pytest.fixture(scope="session", autouse=True)
def seeded():
    h.clear_faults()
    h.reseed()
    yield


@pytest.fixture(scope="session")
def gateway():
    try:
        httpx.get(f"{GATEWAY}/healthz", timeout=2).raise_for_status()
    except Exception:  # noqa: BLE001
        pytest.skip("gateway not running (scripts/gateway-restart.sh)")
    return GATEWAY


@pytest.fixture(scope="session")
def acme_owner():
    return h.role("acme", "owner")


@pytest.fixture(scope="session")
def lumen_owner():
    return h.role("lumen", "owner")
