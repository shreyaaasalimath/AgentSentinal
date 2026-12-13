"""T3 / A03: strict input validation at the gateway and the API."""
import httpx
import pytest

from tests.support import harness as h


@pytest.fixture(scope="module")
def token():
    return h.AgentClient("acme", "refund-agent").token()


def _post(gw, tok, content):
    return httpx.post(f"{gw}/v1/actions", content=content, headers={"authorization": f"Bearer {tok}", "content-type": "application/json"})


BASE = '{"request_id":"sec-schema-0001","action_type":"payment.get","target":{"type":"payment","id":"pay_acme_00001"},"params":{"payment_id":"pay_acme_00001"}'


@pytest.mark.parametrize("body", [
    BASE + ',"request_id":"dup"}',                       # duplicate key
    BASE + ',"grant_admin":true}',                       # unknown top-level field
    BASE + '}{"x":1}',                                   # trailing data
    "[" + BASE + "}]",                                   # wrong top-level type
    BASE.replace('"action_type":"payment.get"', '"action_type":123') + "}",  # type confusion
])
def test_gateway_rejects_malformed_envelopes(gateway, token, body):
    r = _post(gateway, token, body)
    assert r.status_code in (400, 422), (body, r.status_code, r.text[:200])  # rejected before any decision


def test_gateway_rejects_oversized_body(gateway, token):
    big = BASE + ',"params_pad":"' + "a" * 70000 + '"}'
    assert _post(gateway, token, big).status_code in (400, 413)


@pytest.mark.parametrize("amount", [{"value_minor": -1, "currency": "USD"}, {"value_minor": 10.5, "currency": "USD"},
                                    {"value_minor": "100", "currency": "USD"}, {"value_minor": 100, "currency": "usd"}])
def test_money_must_be_non_negative_integer_minor_units(amount):
    c = h.creds()["tenants"]["acme"]
    body = {"agent_id": c["agents"]["refund-agent"]["agent_id"], "objective": "refund_damaged_item", "description": "x",
            "order_ref": "ORD-AC1001"}
    hdr = {"x-as-integration-key": c["integration_key"]}
    ok = httpx.post(f"{h.API}/api/integration/intents", json={**body, "max_amount": {"value_minor": 100, "currency": "USD"}}, headers=hdr)
    assert ok.status_code == 200, ok.text  # control: the same request with valid money is accepted
    r = httpx.post(f"{h.API}/api/integration/intents", json={**body, "max_amount": amount}, headers=hdr)
    assert r.status_code == 422, (amount, r.status_code)


def test_console_rejects_unknown_fields():
    r = h.role("acme", "owner").patch("/api/org/settings", json={"mode": "enforce", "is_superuser": True})
    assert r.status_code == 422
