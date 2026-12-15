"""The allocation ladder: rung order, configuration, and the downward-only override (spec 004)."""

import pytest

from app import ladder
from app.ladder import Rung, UpwardOverrideRefused


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv("ORDERMASTER_ASSESSOR", raising=False)
    ladder.clear_override()
    yield
    ladder.clear_override()


def configure(monkeypatch, rung):
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", {Rung.AGENT: "agent", Rung.RECOMMEND: "recommend", Rung.RULES: "rules", Rung.KILL_SWITCH: "off"}[rung])


def test_rungs_rank_agent_participation():
    assert Rung.AGENT > Rung.RECOMMEND > Rung.RULES > Rung.KILL_SWITCH
    assert [1, 2, 3, 4] == [Rung.KILL_SWITCH, Rung.RULES, Rung.RECOMMEND, Rung.AGENT]


def test_unset_configuration_is_the_rules_rung():
    assert Rung.RULES == ladder.configured_rung()


@pytest.mark.parametrize(
    "value,rung",
    [
        ("rules", Rung.RULES),
        ("agent", Rung.AGENT),
        ("recommend", Rung.RECOMMEND),
        ("off", Rung.KILL_SWITCH),
        ("bogus", Rung.KILL_SWITCH),
        ("", Rung.KILL_SWITCH),
        ("RULES", Rung.KILL_SWITCH),
        ("Agent", Rung.KILL_SWITCH),
    ],
)
def test_configuration_values_map_to_rungs_and_unknown_fails_closed(monkeypatch, value, rung):
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", value)
    assert rung == ladder.configured_rung()


def test_without_an_override_the_active_rung_is_the_configured_one(monkeypatch):
    configure(monkeypatch, Rung.AGENT)
    assert Rung.AGENT == ladder.active_rung()


PAIRS = [(c, t) for c in Rung for t in Rung]


@pytest.mark.parametrize("configured,target", PAIRS, ids=[f"{c.name}->{t.name}" for c, t in PAIRS])
def test_override_moves_only_down(monkeypatch, configured, target):
    configure(monkeypatch, configured)

    if target > configured:
        with pytest.raises(UpwardOverrideRefused):
            ladder.set_override(target)
        assert configured == ladder.active_rung()
        assert ladder.report()["override"] is None
    elif target == configured:
        ladder.set_override(target)
        assert configured == ladder.active_rung()
        assert ladder.report()["override"] is None  # equal target changes nothing
    else:
        ladder.set_override(target)
        assert target == ladder.active_rung()
        assert ladder.NAMES[target] == ladder.report()["override"]


def test_a_second_override_can_only_go_lower(monkeypatch):
    configure(monkeypatch, Rung.AGENT)
    ladder.set_override(Rung.RULES)

    with pytest.raises(UpwardOverrideRefused):
        ladder.set_override(Rung.RECOMMEND)
    ladder.set_override(Rung.RULES)  # equal: no change
    ladder.set_override(Rung.KILL_SWITCH)

    assert Rung.KILL_SWITCH == ladder.active_rung()


def test_clearing_the_override_restores_the_configured_rung(monkeypatch):
    configure(monkeypatch, Rung.RECOMMEND)
    ladder.set_override(Rung.KILL_SWITCH)

    ladder.clear_override()

    assert Rung.RECOMMEND == ladder.active_rung()


def test_report_uses_names(monkeypatch):
    configure(monkeypatch, Rung.AGENT)
    assert {"active": "agent", "configured": "agent", "override": None} == ladder.report()

    ladder.set_override(Rung.RECOMMEND)

    assert {"active": "recommend", "configured": "agent", "override": "recommend"} == ladder.report()


def test_a_configured_rung_below_the_override_wins(monkeypatch):
    """A restart with a lower configuration while an override value lingers
    in memory (tests only) still never raises the rung."""
    configure(monkeypatch, Rung.AGENT)
    ladder.set_override(Rung.RECOMMEND)
    configure(monkeypatch, Rung.KILL_SWITCH)

    assert Rung.KILL_SWITCH == ladder.active_rung()
