"""Coverage for app/resolution/extraction.py's three strategies (T028)."""

from datetime import datetime, timezone

import pytest

from app.models import Order, OrderItem, OrderStatus
from app.resolution.extraction import agent_extractor, rule_based_extractor, stub_extractor
from app.resolution.models import StructuredClaim

anthropic = pytest.importorskip("anthropic")


def make_order(products):
    now = datetime.now(timezone.utc)
    return Order(
        id="order-1",
        customer_name="Ada",
        items=[OrderItem(product=p, quantity=1, unit_price=10.0) for p in products],
        status=OrderStatus.SHIPPED,
        created_at=now,
        updated_at=now,
        tenant_id="acme",
    )


# ---------------------------------------------------------------------------
# rule_based_extractor
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "message,expected_reason",
    [
        ("It arrived completely damaged.", "item damaged"),
        ("The package never arrived at all.", "item not received"),
        ("This is the wrong item entirely.", "wrong item received"),
        ("I changed my mind, don't want it anymore.", "customer changed mind"),
        ("Something entirely unrelated happened.", "unspecified"),
    ],
)
def test_rule_based_extractor_categorizes_reason(message, expected_reason):
    order = make_order(["widget"])
    claim = rule_based_extractor()(order, message, None)
    assert claim.reason == expected_reason


def test_rule_based_extractor_categorizes_remedy_as_replacement():
    order = make_order(["widget"])
    claim = rule_based_extractor()(order, "please replace this broken widget", None)
    assert claim.requested_remedy == "replacement"


def test_rule_based_extractor_defaults_remedy_to_refund():
    order = make_order(["widget"])
    claim = rule_based_extractor()(order, "just give me my money back", None)
    assert claim.requested_remedy == "refund"


def test_rule_based_extractor_matches_item_named_in_message():
    order = make_order(["widget", "gadget"])
    claim = rule_based_extractor()(order, "the gadget arrived damaged", None)
    assert claim.item == "gadget"


def test_rule_based_extractor_falls_back_to_the_single_item_on_the_order():
    order = make_order(["widget"])
    claim = rule_based_extractor()(order, "this thing is broken", None)
    assert claim.item == "widget"


def test_rule_based_extractor_leaves_item_blank_when_multiple_items_and_no_match():
    order = make_order(["widget", "gadget"])
    claim = rule_based_extractor()(order, "this thing is broken", None)
    assert claim.item == ""


def test_rule_based_extractor_folds_caption_into_the_scanned_text():
    order = make_order(["widget"])
    claim = rule_based_extractor()(order, "see attached", "it arrived damaged")
    assert claim.reason == "item damaged"


# ---------------------------------------------------------------------------
# agent_extractor
# ---------------------------------------------------------------------------

class _Block:
    def __init__(self, text):
        self.type, self.text = "text", text


class _Msg:
    def __init__(self, text):
        self.content = [_Block(text)]


class _FakeMessages:
    def __init__(self, outcome):
        self._outcome = outcome

    def create(self, **kwargs):
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


class _FakeClient:
    def __init__(self, outcome, **kwargs):
        self.messages = _FakeMessages(outcome)


def _install(monkeypatch, outcome):
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: _FakeClient(outcome, **kwargs))


def test_agent_extractor_parses_a_valid_json_reply(monkeypatch):
    _install(monkeypatch, _Msg('{"item": "widget", "reason": "item damaged", "requested_remedy": "refund"}'))
    order = make_order(["widget"])

    claim = agent_extractor()(order, "it broke", "photo attached")

    assert claim == StructuredClaim(item="widget", reason="item damaged", requested_remedy="refund")


def test_agent_extractor_unwraps_a_code_fenced_reply(monkeypatch):
    _install(monkeypatch, _Msg('```json\n{"item": "widget", "reason": "item damaged", "requested_remedy": "refund"}\n```'))
    order = make_order(["widget"])

    claim = agent_extractor()(order, "it broke", None)

    assert claim.item == "widget"


def test_agent_extractor_returns_an_empty_claim_on_unparseable_reply(monkeypatch):
    _install(monkeypatch, _Msg("not json at all"))
    order = make_order(["widget"])

    claim = agent_extractor(model="claude-x", timeout_s=1.0)(order, "it broke", None)

    assert claim == StructuredClaim()


def _raise(kind, msg):
    err = kind.__new__(kind)
    Exception.__init__(err, msg)
    return err


def test_agent_extractor_returns_an_empty_claim_when_the_provider_fails(monkeypatch, capsys):
    _install(monkeypatch, _raise(anthropic.APIError, "503"))
    order = make_order(["widget"])

    claim = agent_extractor()(order, "it broke", None)

    assert claim == StructuredClaim()
    assert "provider" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# stub_extractor
# ---------------------------------------------------------------------------

def test_stub_extractor_always_returns_the_canned_claim():
    canned = StructuredClaim(item="widget", reason="item damaged", requested_remedy="refund")
    order = make_order(["widget"])

    assert stub_extractor(canned)(order, "anything at all", "any caption") is canned
