import base64
import io
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from scripts import diagnose_github_oidc as diagnostic


TRUST = json.loads(diagnostic.TRUST_PATH.read_text())
SUBJECT = "repo:PolitisUK@307562415/pcip@1307661072:environment:bedrock-audit"
LEGACY_SUBJECT = "repo:PolitisUK/pcip:environment:bedrock-audit"


def claims(**changes):
    return {"iss": "https://token.actions.githubusercontent.com", "aud": "sts.amazonaws.com",
            "sub": SUBJECT, "repository": "PolitisUK/pcip", "repository_owner": "PolitisUK",
            "repository_id": "1307661072", "repository_owner_id": "307562415",
            "environment": "bedrock-audit", "ref": "refs/heads/main",
            "event_name": "workflow_dispatch", "run_attempt": "1", **changes}


def context(**changes):
    return {"GITHUB_REPOSITORY": "PolitisUK/pcip", "GITHUB_REF": "refs/heads/main",
            "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_RUN_ATTEMPT": "1",
            "ACTIONS_ID_TOKEN_REQUEST_URL": "https://vstoken.actions.githubusercontent.com/token?x=1",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "private-request-bearer", **changes}


def token_for(payload):
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return "privateheader." + encoded + ".privatesignature"


def fake_opener(payload=None, token=None, error=None):
    calls = []

    def open_request(request, timeout):
        calls.append((request, timeout))
        if error:
            raise error
        value = token if token is not None else token_for(claims() if payload is None else payload)
        return io.BytesIO(json.dumps({"value": value}).encode())
    return SimpleNamespace(open=open_request), calls


def test_exact_claims_match_recorded_trust():
    report = diagnostic.compare_claims(claims(), TRUST)
    assert report["status"] == "claims_match"
    assert report["subject_format"] == "matches_recorded_trust"
    assert report["live_aws_trust_read"] is False


@pytest.mark.parametrize("key", ["iss", "aud", "sub", "repository", "environment"])
def test_capitalisation_is_compared_exactly(key):
    report = diagnostic.compare_claims(claims(**{key: claims()[key].upper()}), TRUST)
    assert report["status"] == "claims_mismatch"
    assert report["comparisons"][key]["case_only_difference"] is True
    assert report["comparisons"][key]["exact_match"] is False


def test_immutable_subject_is_detected_against_historical_legacy_trust():
    subject = SUBJECT
    historical = json.loads(json.dumps(TRUST))
    historical["Statement"][0]["Condition"]["StringEquals"]["token.actions.githubusercontent.com:sub"] = LEGACY_SUBJECT
    report = diagnostic.compare_claims(claims(sub=subject), historical)
    assert report["subject_format"] == "immutable_repository_ids"
    assert report["comparisons"]["sub"]["actual"] == subject
    assert report["comparisons"]["sub"]["exact_match"] is False


def test_custom_subject_and_missing_environment_are_explicit():
    payload = claims(sub=SUBJECT + ":job_workflow_ref:PolitisUK/pcip/.github/workflows/example.yml@refs/heads/main")
    del payload["environment"]
    report = diagnostic.compare_claims(payload, TRUST)
    assert report["subject_format"] == "custom_or_other_format"
    assert report["comparisons"]["environment"]["actual"] is None
    assert report["status"] == "claims_mismatch"


def test_one_github_request_with_explicit_audience_and_no_token_output(capsys):
    payload = claims(jti="private-token-id", extra_secret="private-other-value")
    raw = token_for(payload)
    opener, calls = fake_opener(token=raw)
    assert diagnostic.main(context(), opener) == 0
    output = capsys.readouterr().out
    report = json.loads(output)
    assert len(calls) == report["token_requests"] == 1
    request, timeout = calls[0]
    assert urlsplit(request.full_url).hostname == "vstoken.actions.githubusercontent.com"
    assert parse_qs(urlsplit(request.full_url).query)["audience"] == ["sts.amazonaws.com"]
    assert timeout == 20
    assert report["aws_requests"] == 0
    assert report["raw_token_retained"] is False
    assert all(value not in output for value in [raw, "private-request-bearer", "private-token-id", "private-other-value"])
    assert set(report["observed_claims"]) == set(diagnostic.CLAIMS)


@pytest.mark.parametrize("url", ["http://vstoken.actions.githubusercontent.com/token",
    "https://sts.amazonaws.com", "https://vstoken.actions.githubusercontent.com.evil.test/token",
    "https://user:password@vstoken.actions.githubusercontent.com/token",
    "https://vstoken.actions.githubusercontent.com:444/token",
    "https://vstoken.actions.githubusercontent.com/token#fragment"])
def test_unapproved_endpoint_fails_before_network(url, capsys):
    opener, calls = fake_opener()
    assert diagnostic.main(context(ACTIONS_ID_TOKEN_REQUEST_URL=url), opener) == 1
    assert calls == []
    assert json.loads(capsys.readouterr().out) == {"status": "diagnostic_failed", "details_suppressed": True}


@pytest.mark.parametrize("key,value", [("GITHUB_REPOSITORY", "politisuk/pcip"),
    ("GITHUB_REF", "refs/heads/other"), ("GITHUB_EVENT_NAME", "pull_request"),
    ("GITHUB_RUN_ATTEMPT", "2")])
def test_wrong_execution_context_fails_before_network(key, value, capsys):
    opener, calls = fake_opener()
    assert diagnostic.main(context(**{key: value}), opener) == 1
    assert calls == []
    capsys.readouterr()


def test_redirect_is_never_followed():
    with pytest.raises(diagnostic.DiagnosticFailure):
        diagnostic.NoRedirects().redirect_request(None, None, 302, "secret", {}, "https://sts.amazonaws.com")


def test_audience_query_is_replaced_not_duplicated():
    url = diagnostic.request_url(context()["ACTIONS_ID_TOKEN_REQUEST_URL"] + "&audience=wrong")
    assert parse_qs(urlsplit(url).query)["audience"] == ["sts.amazonaws.com"]


@pytest.mark.parametrize("raw", ["private-malformed-token", "x.bm90LWpzb24.z", "x.W10.z"])
def test_malformed_token_never_reaches_logs(raw, capsys):
    opener, calls = fake_opener(token=raw)
    assert diagnostic.main(context(), opener) == 1
    output = capsys.readouterr().out
    assert raw not in output
    assert len(calls) == 1


def test_exception_text_with_secret_is_suppressed_without_retry(capsys):
    opener, calls = fake_opener(error=RuntimeError("private-request-bearer private-JWT"))
    assert diagnostic.main(context(), opener) == 1
    assert len(calls) == 1
    assert "private" not in capsys.readouterr().out


def test_token_shaped_claim_is_not_exposed(capsys):
    opener, _ = fake_opener(payload=claims(sub="a" * 20 + "." + "b" * 20 + "." + "c" * 20))
    assert diagnostic.main(context(), opener) == 1
    assert "aaaa" not in capsys.readouterr().out


def test_no_token_or_payload_files_are_written(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(diagnostic, "TRUST_PATH", Path(__file__).resolve().parents[1] / "docs/bedrock/github-audit-trust.proposed.json")
    opener, _ = fake_opener()
    assert diagnostic.main(context(), opener) == 0
    assert list(tmp_path.iterdir()) == []
    capsys.readouterr()


def test_protected_single_execution_workflow_has_no_aws_or_upload_steps():
    assert not Path(".github/workflows/bedrock-oidc-diagnostic.yml").exists()
    workflow = Path("checks/fixtures/retired-bedrock-oidc-diagnostic.yml").read_text()
    assert "on:\n  workflow_dispatch:\npermissions:" in workflow
    assert "github.repository == 'PolitisUK/pcip' && github.ref == 'refs/heads/main'" in workflow
    assert "github.run_number == 1 && github.run_attempt == 1" in workflow
    assert "    environment: bedrock-audit\n" in workflow
    assert "      id-token: write\n" in workflow
    assert "          persist-credentials: false\n" in workflow
    assert "run: python -B -m scripts.diagnose_github_oidc" in workflow
    assert all(word not in workflow for word in ["aws-actions/", "upload-artifact", "pull_request:", "secrets.", "curl ", "pip install", "tee "])


@pytest.mark.parametrize("subject", [LEGACY_SUBJECT, SUBJECT.lower(),
    SUBJECT.replace("@307562415", "@111111111"),
    SUBJECT.replace("@1307661072", "@1111111111"),
    SUBJECT.replace(":environment:bedrock-audit", ":environment:production"),
    "repo:PolitisUK*/*:environment:bedrock-audit"])
def test_only_verified_immutable_subject_matches_current_template(subject):
    report = diagnostic.compare_claims(claims(sub=subject), TRUST)
    assert report["status"] == "claims_mismatch"
    assert report["comparisons"]["sub"]["exact_match"] is False
