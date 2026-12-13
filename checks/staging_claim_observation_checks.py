import base64
import json
import logging
import sys
from types import ModuleType
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import observe_staging_bedrock_claims as probe
from scripts.render_bedrock_staging_trust import render

AUDIENCE = "api://11111111-1111-4111-8111-111111111111"
SUBJECT = "22222222-2222-4222-8222-222222222222"


@pytest.fixture(autouse=True)
def restore_logging():
    previous = logging.root.manager.disable
    yield
    logging.disable(previous)


def claims():
    # Entirely synthetic; never represented as observed staging evidence.
    return {"iss": probe.ISSUER, "aud": AUDIENCE, "sub": SUBJECT,
            "tid": probe.TENANT, "oid": probe.PRINCIPAL, "appid": probe.CLIENT,
            "ver": "1.0", "roles": [probe.ROLE], "nbf": 1, "exp": 9999999999,
            "unapproved": "DO-NOT-EMIT"}


def token(value):
    payload = base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")
    return "synthetic-header." + payload + ".synthetic-signature"


def environment():
    return {"WEBSITE_SITE_NAME": probe.SITE, "WEBSITE_INSTANCE_ID": "instance",
            "IDENTITY_ENDPOINT": "local-endpoint-do-not-emit",
            "IDENTITY_HEADER": "secret-header-do-not-emit"}


def credential(value=None):
    result = Mock()
    result.get_token.return_value = SimpleNamespace(token=token(claims() if value is None else value))
    return result


def test_synthetic_observation_emits_only_renderer_input_and_closes_once():
    c = credential()
    record = probe.observe(AUDIENCE, environment(), factory=lambda: c, clock=lambda: 100)
    assert set(record) == set(probe.FIELDS)
    assert record["sub"] == SUBJECT != probe.PRINCIPAL
    assert render(record)["provider"]["ClientIDList"] == [AUDIENCE]
    c.get_token.assert_called_once_with(AUDIENCE + "/.default")
    c.close.assert_called_once_with()


@pytest.mark.parametrize("key,value", [
    ("iss", "wrong"), ("aud", "api://wrong"), ("tid", "wrong"),
    ("oid", "wrong"), ("appid", "wrong"), ("ver", "2.0"),
    ("sub", "*"), ("sub", "raw.jwt.value"), ("sub", None),
    ("roles", []), ("roles", [probe.ROLE, "Other"]), ("roles", probe.ROLE),
    ("nbf", 101), ("nbf", True), ("nbf", None), ("exp", 160),
    ("exp", True), ("exp", None), ("exp", 90),
])
def test_wrong_or_expired_claims_fail_closed_and_close(key, value):
    body = claims()
    body[key] = value
    c = credential(body)
    with pytest.raises(probe.ObservationBlocked):
        probe.observe(AUDIENCE, environment(), factory=lambda: c, clock=lambda: 100)
    c.close.assert_called_once_with()


@pytest.mark.parametrize("key,value", [
    ("WEBSITE_SITE_NAME", "citizencentric-pcip-prod"),
    ("WEBSITE_INSTANCE_ID", ""), ("IDENTITY_ENDPOINT", ""),
    ("IDENTITY_HEADER", ""), ("IDENTITY_SERVER_THUMBPRINT", "unexpected"),
])
def test_nonstaging_context_fails_before_credential_creation(key, value):
    env = environment()
    env[key] = value
    factory = Mock()
    with pytest.raises(probe.ObservationBlocked):
        probe.observe(AUDIENCE, env, factory=factory)
    factory.assert_not_called()


@pytest.mark.parametrize("audience", ["api://*", "not-an-audience", None])
def test_invalid_audience_fails_before_token_request(audience):
    factory = Mock()
    with pytest.raises(probe.ObservationBlocked):
        probe.observe(audience, environment(), factory=factory)
    factory.assert_not_called()


@pytest.mark.parametrize("value", ["", "not.jwt", ".x.y", "a.!.c", "x" * 65537,
                                  token([])])
def test_malformed_token_is_not_accepted(value):
    with pytest.raises(probe.ObservationBlocked):
        probe.decode_validated_claims(value, AUDIENCE, 100)


def test_duplicate_payload_fields_are_rejected():
    payload = base64.urlsafe_b64encode(b'{"sub":"one","sub":"two"}').decode()
    with pytest.raises(probe.ObservationBlocked):
        probe.decode_validated_claims("a." + payload + ".c", AUDIENCE, 100)


def test_main_suppresses_failure_tokens_headers_and_untrusted_claims(capsys):
    c = credential()
    c.get_token.side_effect = RuntimeError("raw.jwt.token secret-header-do-not-emit")
    assert probe.main([AUDIENCE], environment(), lambda: c) == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"status": "blocked", "details_suppressed": True}
    assert captured.err == ""
    c.close.assert_called_once_with()


def test_success_does_not_emit_token_or_extra_claims(capsys):
    c = credential()
    assert probe.main([AUDIENCE], environment(), lambda: c) == 0
    captured = capsys.readouterr()
    assert set(json.loads(captured.out)) == set(probe.FIELDS)
    assert "DO-NOT-EMIT" not in captured.out
    assert "synthetic-header" not in captured.out
    assert "secret-header" not in captured.out
    assert captured.err == ""


def test_core_dump_preflight_failure_cannot_request_a_token(monkeypatch, capsys):
    factory = Mock()
    monkeypatch.setattr(probe.resource, "setrlimit", Mock(side_effect=OSError("sensitive")))
    assert probe.main([AUDIENCE], environment(), factory) == 1
    factory.assert_not_called()
    assert "sensitive" not in capsys.readouterr().out


def test_credential_construction_has_no_selector_fallback_or_retries(monkeypatch):
    identity = ModuleType("azure.identity")
    identity.ManagedIdentityCredential = Mock()
    monkeypatch.setitem(sys.modules, "azure", ModuleType("azure"))
    monkeypatch.setitem(sys.modules, "azure.identity", identity)
    probe.make_credential()
    identity.ManagedIdentityCredential.assert_called_once_with(
        retry_total=0, retry_connect=0, retry_read=0, retry_status=0,
        connection_timeout=5, read_timeout=15, logging_enable=False,
    )
