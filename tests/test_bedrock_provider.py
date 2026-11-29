"""Fictional-only provider boundary, privacy, spend and credential tests."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import jwt
import pytest
from botocore.exceptions import ClientError, ReadTimeoutError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.ai_usage import BudgetLedger, budget_keys
from app.bedrock_provider import BedrockResearchProvider, FederatedClients, ModelPolicy
from app.db import Base
from app.models import (
    Organisation,
    Project,
    ResearchAIBudget,
    ResearchAIUsage,
    Study,
    User,
)
from app.research_assistant import AssistantUnavailable, provider_from_settings

MODEL = "anthropic.claude-sonnet-4-6"
ARN = f"arn:aws:bedrock:eu-west-2::foundation-model/{MODEL}"


def policy(**kw):
    return ModelPolicy(
        **dict(
            model_id=MODEL,
            region="eu-west-2",
            destinations=(ARN,),
            input_rate=Decimal(3),
            output_rate=Decimal(15),
            expires=datetime.now(timezone.utc) + timedelta(days=1),
            reference="fictional-test-approval",
            **kw,
        )
    )


def settings(**overrides):
    now = datetime.now(timezone.utc)
    p = dict(
        model_id=MODEL,
        region="eu-west-2",
        destination_model_arns=[ARN],
        input_microusd_per_token="3",
        output_microusd_per_token="15",
        expires_at=(now + timedelta(days=1)).isoformat(),
        pricing_verified_at=now.isoformat(),
        approval_reference="fictional-test-approval",
    )
    values = dict(
        bedrock_model_id=MODEL,
        bedrock_region="eu-west-2",
        bedrock_policy_json=json.dumps(p),
        bedrock_role_arn="arn:aws:iam::123456789012:role/test-bedrock",
        bedrock_account_id="123456789012",
        bedrock_entra_tenant_id="11111111-1111-1111-1111-111111111111",
        bedrock_entra_subject="22222222-2222-2222-2222-222222222222",
        bedrock_entra_audience="api://33333333-3333-3333-3333-333333333333",
        bedrock_managed_identity_client_id=None,
        research_intelligence_enabled=True,
        research_intelligence_ai_coding_enabled=True,
        research_ai_provider="bedrock",
        bedrock_enabled=True,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def clients():
    control = Mock()
    control.get_account_data_retention.return_value = {"mode": "none"}
    control.get_model_invocation_logging_configuration.return_value = {}
    control.get_foundation_model.return_value = {
        "modelDetails": {"modelArn": ARN, "modelLifecycle": {"status": "ACTIVE"}}
    }
    runtime = Mock()
    runtime.count_tokens.return_value = {"inputTokens": 100}
    runtime.converse.return_value = {
        "usage": {"inputTokens": 100, "outputTokens": 20},
        "stopReason": "end_turn",
        "output": {
            "message": {
                "content": [
                    {
                        "text": json.dumps(
                            {
                                "claims": [
                                    {
                                        "text": "Fictional observation",
                                        "source_ids": ["response:1"],
                                    }
                                ],
                                "limitations": [],
                            }
                        )
                    }
                ]
            }
        },
    }
    factory = Mock()
    factory.client.side_effect = lambda service, region: (
        control if service == "bedrock" else runtime
    )
    return factory, control, runtime


@pytest.fixture
def ledger(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'usage.db'}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    with sessions.begin() as db:
        db.add(Organisation(id=1, name="Fictional council", slug="fictional"))
        db.flush()
        db.add(
            User(
                id=1,
                organisation_id=1,
                name="Fictional researcher",
                email="fictional@example.test",
            )
        )
        db.flush()
        db.add(
            Project(
                id=1,
                organisation_id=1,
                title="Fictional project",
                code="F",
                created_by_id=1,
            )
        )
        db.flush()
        db.add(
            Study(
                id=1,
                organisation_id=1,
                project_id=1,
                title="Fictional study",
                code="F",
                created_by_id=1,
            )
        )
        db.flush()
        for key in budget_keys(1, 1, month):
            db.add(
                ResearchAIBudget(
                    key=key,
                    organisation_id=1,
                    study_id=1 if key.startswith("study") else None,
                    month=month,
                    enabled=True,
                    limit_microusd=100000,
                    max_concurrent=1,
                )
            )
    yield BudgetLedger(sessions)
    engine.dispose()


def payload():
    return dict(
        task="retrieval",
        question="Fictional bus experiences",
        methodology={},
        sources=[{"citation_id": "response:1", "content": "Fictional evidence"}],
    )


def provider(ledger):
    f, c, r = clients()
    p = BedrockResearchProvider(
        policy(),
        clients=f,
        ledger=ledger,
        max_input=1000,
        max_output=100,
        max_attempts=2,
        sleep=lambda _: None,
    ).with_scope(1, 1)
    return p, c, r


def test_converse_and_usage_are_bounded_without_history(ledger):
    p, c, r = provider(ledger)
    assert p.answer(system_prompt="Fixed instruction", payload=payload())["claims"]
    call = r.converse.call_args.kwargs
    assert set(call) == {
        "modelId",
        "system",
        "messages",
        "inferenceConfig",
        "serviceTier",
    }
    assert call["inferenceConfig"] == {"maxTokens": 100}
    assert len(call["messages"]) == 1 and not any(
        "cachePoint" in block for block in call["system"]
    )
    with ledger.sessions() as db:
        use = db.scalar(select(ResearchAIUsage))
        assert (
            use.input_tokens,
            use.output_tokens,
            use.attempts,
            use.status,
            use.charged_microusd,
        ) == (100, 20, 1, "completed", 600)
        assert not {"question", "answer", "participant_id", "sources"} & set(
            ResearchAIUsage.__table__.columns.keys()
        )
        assert all(
            b.reserved_microusd == 0 and b.spent_microusd == 600
            for b in db.scalars(select(ResearchAIBudget))
        )


@pytest.mark.parametrize("mode", ["default", "inherit", "aws_review", None])
def test_no_content_sent_without_zero_retention(ledger, mode):
    p, c, r = provider(ledger)
    c.get_account_data_retention.return_value = {"mode": mode}
    with pytest.raises(AssistantUnavailable):
        p.answer(system_prompt="system", payload=payload())
    r.count_tokens.assert_not_called()
    r.converse.assert_not_called()


def test_invocation_logging_or_unknown_model_blocks(ledger):
    p, c, r = provider(ledger)
    c.get_model_invocation_logging_configuration.return_value = {
        "loggingConfig": {"textDataDeliveryEnabled": True}
    }
    with pytest.raises(AssistantUnavailable):
        p.answer(system_prompt="x", payload=payload())
    r.count_tokens.assert_not_called()
    c.get_model_invocation_logging_configuration.return_value = {}
    c.get_foundation_model.return_value = {
        "modelDetails": {"modelArn": ARN, "modelLifecycle": {"status": "LEGACY"}}
    }
    with pytest.raises(AssistantUnavailable):
        p.answer(system_prompt="x", payload=payload())


def test_profile_destination_drift_fails_closed(ledger):
    p, c, r = provider(ledger)
    p.policy = ModelPolicy(
        model_id="eu." + MODEL,
        region="eu-west-2",
        destinations=(ARN,),
        input_rate=Decimal(3),
        output_rate=Decimal(15),
        expires=policy().expires,
        reference="test",
    )
    p.model = p.policy.model_id
    c.get_inference_profile.return_value = {
        "status": "ACTIVE",
        "models": [{"modelArn": ARN.replace("eu-west-2", "us-east-1")}],
    }
    with pytest.raises(AssistantUnavailable):
        p.answer(system_prompt="x", payload=payload())
    r.count_tokens.assert_not_called()


@pytest.mark.parametrize("bad", [0, 1001, True, "10"])
def test_input_limit_releases_unused_reservation(ledger, bad):
    p, c, r = provider(ledger)
    r.count_tokens.return_value = {"inputTokens": bad}
    with pytest.raises(AssistantUnavailable):
        p.answer(system_prompt="x", payload=payload())
    r.converse.assert_not_called()
    with ledger.sessions() as db:
        assert all(
            b.spent_microusd == 0 and b.reserved_microusd == 0
            for b in db.scalars(select(ResearchAIBudget))
        )


def test_unsupported_token_count_is_no_fallback(ledger):
    p, c, r = provider(ledger)
    r.count_tokens.side_effect = ClientError(
        {"Error": {"Code": "ValidationException", "Message": "sensitive text"}},
        "CountTokens",
    )
    with pytest.raises(AssistantUnavailable) as exc:
        p.answer(system_prompt="x", payload=payload())
    assert "sensitive" not in str(exc.value)
    r.converse.assert_not_called()


def test_throttle_retry_is_bounded_and_reserves_ambiguous_attempt(ledger):
    p, c, r = provider(ledger)
    ok = r.converse.return_value
    r.converse.side_effect = [
        ClientError({"Error": {"Code": "ThrottlingException"}}, "Converse"),
        ok,
    ]
    p.answer(system_prompt="x", payload=payload())
    assert r.converse.call_count == 2
    with ledger.sessions() as db:
        assert db.scalar(select(ResearchAIUsage)).charged_microusd == 5100


@pytest.mark.parametrize(
    "error",
    [
        ClientError(
            {"Error": {"Code": "AccessDeniedException", "Message": "private"}},
            "Converse",
        ),
        ReadTimeoutError(endpoint_url="https://example.test", error="private"),
    ],
)
def test_auth_and_ambiguous_timeout_are_not_retried_or_logged(ledger, error, caplog):
    p, c, r = provider(ledger)
    r.converse.side_effect = error
    with pytest.raises(AssistantUnavailable) as exc:
        p.answer(system_prompt="x", payload=payload())
    assert (
        r.converse.call_count == 1
        and "private" not in str(exc.value)
        and "private" not in caplog.text
    )
    with ledger.sessions() as db:
        assert db.scalar(select(ResearchAIUsage)).charged_microusd == 4500


@pytest.mark.parametrize(
    "change",
    [
        {"stopReason": "max_tokens"},
        {"usage": {"inputTokens": 100, "outputTokens": 9999}},
        {"output": {"message": {"content": [{"toolUse": {}}]}}},
    ],
)
def test_invalid_or_excessive_output_is_rejected(ledger, change):
    p, c, r = provider(ledger)
    r.converse.return_value.update(change)
    with pytest.raises(AssistantUnavailable):
        p.answer(system_prompt="x", payload=payload())


def test_budget_two_scopes_concurrent_and_duplicate_settlement(ledger):
    def reserve(_):
        try:
            return ledger.reserve(
                organisation_id=1,
                study_id=1,
                amount=6000,
                model=MODEL,
                region="eu-west-2",
            )
        except AssistantUnavailable:
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(reserve, range(4)))
    assert len([i for i in ids if i]) == 1
    identifier = next(i for i in ids if i)
    ledger.settle(identifier, charge=100, status="completed")
    ledger.settle(identifier, charge=100, status="completed")
    with ledger.sessions() as db:
        assert all(
            b.spent_microusd == 100 and b.active_requests == 0
            for b in db.scalars(select(ResearchAIBudget))
        )


def test_disabled_study_budget_rolls_back_organisation_reservation(ledger):
    with ledger.sessions.begin() as db:
        b = db.scalar(select(ResearchAIBudget).where(ResearchAIBudget.study_id == 1))
        b.enabled = False
    p, c, r = provider(ledger)
    with pytest.raises(AssistantUnavailable):
        p.answer(system_prompt="x", payload=payload())
    r.count_tokens.assert_not_called()
    with ledger.sessions() as db:
        assert all(
            b.reserved_microusd == 0 for b in db.scalars(select(ResearchAIBudget))
        )


def test_spending_limit_blocks_before_content_and_crash_reservation_stays(ledger):
    with ledger.sessions.begin() as db:
        for b in db.scalars(select(ResearchAIBudget)):
            b.limit_microusd = 9000
    identifier = ledger.reserve(
        organisation_id=1, study_id=1, amount=9000, model=MODEL, region="eu-west-2"
    )
    p, c, r = provider(ledger)
    with pytest.raises(AssistantUnavailable):
        p.answer(system_prompt="x", payload=payload())
    r.count_tokens.assert_not_called()
    with ledger.sessions() as db:
        assert db.get(ResearchAIUsage, identifier).status == "reserved"


def test_wrong_tenant_or_study_has_no_reservation(ledger):
    for org, study in [(2, 1), (1, 2)]:
        with pytest.raises(AssistantUnavailable):
            ledger.reserve(
                organisation_id=org,
                study_id=study,
                amount=10,
                model=MODEL,
                region="eu-west-2",
            )


@pytest.mark.parametrize(
    "field,value",
    [
        ("region", "us-east-1"),
        ("model_id", "global." + MODEL),
        ("input_microusd_per_token", "NaN"),
        ("input_microusd_per_token", "0"),
        ("expires_at", "2020-01-01T00:00:00Z"),
        ("destination_model_arns", [ARN, ARN]),
    ],
)
def test_policy_is_explicit_and_fail_closed(field, value):
    s = settings()
    v = json.loads(s.bedrock_policy_json)
    v[field] = value
    s.bedrock_policy_json = json.dumps(v)
    with pytest.raises(AssistantUnavailable):
        ModelPolicy.read(s)


def test_provider_factory_default_off_and_never_uses_azure_fallback():
    with pytest.raises(AssistantUnavailable):
        provider_from_settings(settings(bedrock_enabled=False))
    with pytest.raises(AssistantUnavailable):
        provider_from_settings(settings(research_ai_provider="unapproved"))


def test_federation_claim_checks_refresh_and_temporary_credentials(monkeypatch):
    s = settings()
    identity = Mock()
    sts = Mock()
    claims = dict(
        iss=f"https://sts.windows.net/{s.bedrock_entra_tenant_id}/",
        aud=s.bedrock_entra_audience,
        sub=s.bedrock_entra_subject,
        tid=s.bedrock_entra_tenant_id,
        exp=int((datetime.now(timezone.utc) + timedelta(hours=1)).timestamp()),
    )
    identity.get_token.return_value = SimpleNamespace(
        token=jwt.encode(
            claims, "fictional-test-key-with-thirty-two-bytes", algorithm="HS256"
        )
    )
    sts.assume_role_with_web_identity.return_value = {
        "Credentials": {
            "AccessKeyId": "fictional",
            "SecretAccessKey": "fictional",
            "SessionToken": "fictional",
            "Expiration": datetime.now(timezone.utc) + timedelta(minutes=15),
        }
    }
    session = Mock()
    monkeypatch.setattr("app.bedrock_provider.boto3.session.Session", session)
    f = FederatedClients(s, identity=identity, sts=sts)
    f.client("bedrock", "eu-west-2")
    f.client("bedrock-runtime", "eu-west-2")
    assert sts.assume_role_with_web_identity.call_count == 1
    assert identity.get_token.call_args.args == (
        s.bedrock_entra_audience + "/.default",
    )
    assert session.call_args.kwargs["aws_session_token"] == "fictional"
    f.expiry = datetime.now(timezone.utc)
    f.client("bedrock", "eu-west-2")
    assert sts.assume_role_with_web_identity.call_count == 2
    f.expiry = datetime.now(timezone.utc)
    claims["sub"] = "wrong"
    identity.get_token.return_value = SimpleNamespace(
        token=jwt.encode(
            claims, "fictional-test-key-with-thirty-two-bytes", algorithm="HS256"
        )
    )
    with pytest.raises(AssistantUnavailable):
        f.client("bedrock", "eu-west-2")
    assert sts.assume_role_with_web_identity.call_count == 2


def test_restricted_and_withdrawn_sources_are_excluded(ledger):
    from app.models import Participant, StudyEnrolment, Activity, ActivityResponse
    from app.research_assistant import retrieve_study_sources

    with ledger.sessions.begin() as db:
        db.add(
            Activity(
                id=1,
                organisation_id=1,
                study_id=1,
                title="Fictional diary",
                activity_type="long_text",
            )
        )
        for i, status, consent, enrol in [
            (1, "active", "granted", "enrolled"),
            (2, "withdrawn", "granted", "withdrawn"),
            (3, "active", "pending", "enrolled"),
        ]:
            db.add(
                Participant(
                    id=i,
                    organisation_id=1,
                    reference=f"FICTIONAL-{i}",
                    name=f"Fictional {i}",
                    created_by_id=1,
                    status=status,
                    consent_status=consent,
                )
            )
            db.add(
                StudyEnrolment(
                    organisation_id=1, study_id=1, participant_id=i, status=enrol
                )
            )
        db.flush()
        for i in range(1, 4):
            db.add(
                ActivityResponse(
                    organisation_id=1,
                    study_id=1,
                    activity_id=1,
                    participant_id=i,
                    status="submitted",
                    value_json=json.dumps({"answer": "Fictional bus account"}),
                )
            )
    with ledger.sessions() as db:
        sources = retrieve_study_sources(
            db,
            organisation_id=1,
            project_id=1,
            study_id=1,
            question="bus",
            include_researcher_analysis=False,
            exclude_restricted=True,
        )
        assert len(sources) == 1
        with pytest.raises(ValueError):
            retrieve_study_sources(
                db,
                organisation_id=1,
                project_id=1,
                study_id=1,
                question="bus",
                include_researcher_analysis=True,
                exclude_restricted=True,
            )


def test_fabricated_quotation_rejected_even_with_valid_citation():
    from app.research_assistant import (
        AssistantSource,
        UnsafeAssistantResponse,
        run_assistant,
        methodology_decision,
    )
    from tests.test_research_assistant import methodology_configuration

    p = Mock(name="provider")
    p.name = "bedrock"
    p.model = "fictional-test"
    p.answer.return_value = {
        "claims": [
            {
                "text": "Description: The source says “invented quotation”.",
                "source_ids": ["response:1"],
            }
        ],
        "limitations": [],
    }
    source = AssistantSource(
        citation_id="response:1",
        source_type="response",
        source_id=1,
        label="Fictional entry",
        excerpt="The bus was late.",
        source_url="/fictional",
    )
    with pytest.raises(UnsafeAssistantResponse, match="quotation"):
        run_assistant(
            provider=p,
            question="bus",
            task="retrieval",
            sources=[source],
            decision=methodology_decision(
                methodology_configuration(), "retrieval", "bus"
            ),
        )


def test_real_sdk_accepts_converse_shape_and_no_stream_or_tools(ledger):
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config
    from botocore.stub import Stubber

    p, c, _r = provider(ledger)
    runtime = boto3.client(
        "bedrock-runtime",
        region_name="eu-west-2",
        config=Config(signature_version=UNSIGNED),
    )
    stub = Stubber(runtime)
    stub.add_response("count_tokens", {"inputTokens": 100})
    stub.add_response(
        "converse",
        {
            "usage": {"inputTokens": 100, "outputTokens": 20, "totalTokens": 120},
            "stopReason": "end_turn",
            "metrics": {"latencyMs": 10},
            "output": {
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "text": json.dumps(
                                {
                                    "claims": [
                                        {
                                            "text": "Description: Fictional source.",
                                            "source_ids": ["response:1"],
                                        }
                                    ],
                                    "limitations": [],
                                }
                            )
                        }
                    ],
                }
            },
        },
    )
    p.clients.client.side_effect = lambda service, region: (
        c if service == "bedrock" else runtime
    )
    with stub:
        assert p.answer(system_prompt="Fixed", payload=payload())["claims"]
        stub.assert_no_pending_responses()


def test_source_guard_stops_inference_if_withdrawal_occurs_after_count(ledger):
    p, c, r = provider(ledger)
    p.guard = Mock(side_effect=[None, AssistantUnavailable("Source access changed.")])
    with pytest.raises(AssistantUnavailable):
        p.answer(system_prompt="x", payload=payload())
    r.count_tokens.assert_called_once()
    r.converse.assert_not_called()
    with ledger.sessions() as db:
        assert db.scalar(select(ResearchAIUsage)).charged_microusd == 0


def test_external_sources_need_current_accepted_nonrevoked_bundle(ledger):
    from app.models import (
        Activity,
        ActivityResponse,
        Participant,
        StudyEnrolment,
        StudyConsentBundle,
        ParticipantInvitation,
    )
    from app.research_assistant import retrieve_study_sources

    with ledger.sessions.begin() as db:
        db.add(
            Activity(
                id=1,
                organisation_id=1,
                study_id=1,
                title="Fictional diary",
                activity_type="long_text",
            )
        )
        db.add(
            Participant(
                id=1,
                organisation_id=1,
                reference="FICTIONAL",
                name="Fictional resident",
                created_by_id=1,
                status="active",
                consent_status="granted",
            )
        )
        db.add(
            StudyEnrolment(
                organisation_id=1, study_id=1, participant_id=1, status="enrolled"
            )
        )
        db.add(
            StudyConsentBundle(
                id=1, organisation_id=1, study_id=1, bundle_sha256="f" * 64
            )
        )
        db.flush()
        db.add(
            ActivityResponse(
                organisation_id=1,
                study_id=1,
                activity_id=1,
                participant_id=1,
                status="submitted",
                value_json='{"answer":"Fictional bus journey"}',
            )
        )
        db.add(
            ParticipantInvitation(
                id=1,
                organisation_id=1,
                study_id=1,
                participant_id=1,
                token_hash="fictional-token-hash",
                invited_by_id=1,
                expires_at=datetime.now(timezone.utc) + timedelta(days=1),
                accepted_at=datetime.now(timezone.utc),
                consent_bundle_id=1,
            )
        )

    def read(bundle):
        with ledger.sessions() as db:
            return retrieve_study_sources(
                db,
                organisation_id=1,
                project_id=1,
                study_id=1,
                question="bus",
                include_researcher_analysis=False,
                exclude_restricted=True,
                required_consent_bundle_id=bundle,
            )

    assert len(read(1)) == 1 and read(2) == []
    with ledger.sessions.begin() as db:
        db.get(ParticipantInvitation, 1).revoked_at = datetime.now(timezone.utc)
    assert read(1) == []
