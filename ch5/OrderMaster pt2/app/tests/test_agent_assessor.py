"""``call_model`` is the only function in the system that touches a vendor.

This whole module skips when the provider SDK is absent, which is the
point: uninstall it and everything except these tests still runs.
"""

from __future__ import annotations

import pytest

import app.refund_assessors as assessors

anthropic = pytest.importorskip("anthropic")


class _FakeMessages:
    def __init__(self, outcome):
        self._outcome = outcome

    def create(self, **kwargs):
        self.kwargs = kwargs
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


class _FakeClient:
    def __init__(self, outcome, **kwargs):
        self.init_kwargs = kwargs
        self.messages = _FakeMessages(outcome)


def _install(monkeypatch, outcome):
    holder = {}

    def factory(**kwargs):
        holder["client"] = _FakeClient(outcome, **kwargs)
        return holder["client"]

    monkeypatch.setattr(anthropic, "Anthropic", factory)
    return holder


class _Block:
    def __init__(self, text):
        self.type, self.text = "text", text


class _Msg:
    def __init__(self, text):
        self.content = [_Block(text)]


def test_call_model_returns_the_reply_text(monkeypatch):
    _install(monkeypatch, _Msg('{"ground": "DAMAGED"}'))
    assert assessors.call_model("p", "m", 4.0) == '{"ground": "DAMAGED"}'


def test_call_model_disables_sdk_retries(monkeypatch):
    """Retries would silently triple the latency budget the caller chose."""
    holder = _install(monkeypatch, _Msg("{}"))
    assessors.call_model("p", "m", 4.0)
    assert holder["client"].init_kwargs["max_retries"] == 0
    assert holder["client"].init_kwargs["timeout"] == 4.0


def _raise(kind, msg):
    err = kind.__new__(kind)
    Exception.__init__(err, msg)
    return err


def test_a_rejected_credential_returns_an_empty_reply(monkeypatch, capsys):
    _install(monkeypatch, _raise(anthropic.AuthenticationError, "401"))
    assert assessors.call_model("p", "m", 4.0) == ""
    assert "credential" in capsys.readouterr().out


def test_a_transient_failure_returns_an_empty_reply(monkeypatch, capsys):
    _install(monkeypatch, _raise(anthropic.APIError, "503"))
    assert assessors.call_model("p", "m", 4.0) == ""
    assert "provider" in capsys.readouterr().out


def test_a_missing_credential_returns_an_empty_reply(monkeypatch, capsys):
    """Found in spec 004's quickstart (row 4n): with no credential the real
    SDK raises TypeError while building headers, before any network call.
    It must not escape as a 500."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)

    assert "" == assessors.call_model("p", "m", 4.0)
    assert "credential" in capsys.readouterr().out


def test_no_vendor_exception_escapes_call_model(monkeypatch):
    """The assessor above must never need to know who the provider is."""
    _install(monkeypatch, _raise(anthropic.AuthenticationError, "401"))
    assessors.call_model("p", "m", 4.0)  # returns, does not raise