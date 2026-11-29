"""Bedrock Converse adapter: explicit workload federation, live privacy checks,
reviewed destinations, pre-reserved spending and no fallback or external history.
Only SDK clients constructed here may cross this boundary; never use default AWS
credential discovery or bearer/API keys. Clinical/administrative decisions and
unreviewed analytical mutations are deliberately outside this adapter.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from functools import lru_cache
from threading import Lock

from azure.core.exceptions import AzureError
from azure.identity import ManagedIdentityCredential
import boto3
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
import jwt

from .research_assistant import AssistantUnavailable, MAX_CONTEXT_CHARS

_SAFE_REGIONS = {
    "eu-west-2",
    "eu-west-1",
    "eu-west-3",
    "eu-central-1",
    "eu-north-1",
    "eu-south-1",
    "eu-south-2",
}
_MODEL_ARN = re.compile(
    r"arn:aws:bedrock:([a-z0-9-]+)::foundation-model/([a-zA-Z0-9.:_-]+)"
)
_UUID = re.compile(r"[a-fA-F0-9-]{36}")
_TRANSIENT = {
    "ThrottlingException",
    "ServiceUnavailableException",
    "InternalServerException",
}


def _deny():
    return AssistantUnavailable(
        "Bedrock safeguards or approved configuration could not be verified. No fallback was used."
    )


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise _deny()
    return value


@dataclass(frozen=True)
class ModelPolicy:
    model_id: str
    region: str
    destinations: tuple[str, ...]
    input_rate: Decimal
    output_rate: Decimal
    expires: datetime
    reference: str

    @classmethod
    def read(cls, settings):
        try:
            value = json.loads(settings.bedrock_policy_json)
            required = {
                "model_id",
                "region",
                "destination_model_arns",
                "input_microusd_per_token",
                "output_microusd_per_token",
                "expires_at",
                "approval_reference",
                "pricing_verified_at",
            }
            if not isinstance(value, dict) or set(value) != required:
                raise _deny()
            model, region = value["model_id"], value["region"]
            if (model, region) != (settings.bedrock_model_id, settings.bedrock_region):
                raise _deny()
            if region not in _SAFE_REGIONS or not re.fullmatch(
                r"(?:eu\.)?[a-z0-9][a-z0-9.:_-]{2,200}", model
            ):
                raise _deny()
            if model.startswith(("global.", "us.", "apac.")):
                raise _deny()
            arns = value["destination_model_arns"]
            if (
                not isinstance(arns, list)
                or not 1 <= len(arns) <= 8
                or len(set(arns)) != len(arns)
            ):
                raise _deny()
            matches = [_MODEL_ARN.fullmatch(arn) for arn in arns]
            if any(m is None or m[1] not in _SAFE_REGIONS for m in matches):
                raise _deny()
            if len({m[2] for m in matches}) != 1:
                raise _deny()
            foundation = matches[0][2]
            if (model.startswith("eu.") and model[3:] != foundation) or (
                not model.startswith("eu.")
                and (
                    model != foundation
                    or arns != [f"arn:aws:bedrock:{region}::foundation-model/{model}"]
                )
            ):
                raise _deny()
            rates = [
                Decimal(str(value[key]))
                for key in ("input_microusd_per_token", "output_microusd_per_token")
            ]
            if any(not rate.is_finite() or rate <= 0 or rate > 1000 for rate in rates):
                raise _deny()
            expires = datetime.fromisoformat(value["expires_at"].replace("Z", "+00:00"))
            verified = datetime.fromisoformat(
                value["pricing_verified_at"].replace("Z", "+00:00")
            )
            now = datetime.now(timezone.utc)
            if (
                expires.tzinfo is None
                or verified.tzinfo is None
                or not now < expires <= now + timedelta(days=31)
                or not now - timedelta(days=30) <= verified <= now
            ):
                raise _deny()
            reference = value["approval_reference"]
            if not isinstance(reference, str) or not 3 <= len(reference) <= 100:
                raise _deny()
            return cls(model, region, tuple(sorted(arns)), *rates, expires, reference)
        except (KeyError, TypeError, ValueError, InvalidOperation, AttributeError):
            raise _deny() from None

    def cost(self, inputs, outputs):
        return int(
            (inputs * self.input_rate + outputs * self.output_rate).to_integral_value(
                rounding=ROUND_CEILING
            )
        )


class FederatedClients:
    """Refresh under a lock before expiry. STS verifies the JWT cryptographically;
    local claim checks are additional restrictions, not signature verification.
    No credential values, JWTs or provider exceptions are logged.
    """

    def __init__(self, settings, *, identity=None, sts=None):
        self.role = settings.bedrock_role_arn
        self.account = settings.bedrock_account_id
        self.tenant = settings.bedrock_entra_tenant_id
        self.subject = settings.bedrock_entra_subject
        self.audience = settings.bedrock_entra_audience
        if (
            not re.fullmatch(r"\d{12}", self.account)
            or not re.fullmatch(
                r"arn:aws:iam::" + self.account + r":role/[A-Za-z0-9+=,.@_/-]{1,200}",
                self.role,
            )
            or not _UUID.fullmatch(self.tenant)
            or not _UUID.fullmatch(self.subject)
            or not re.fullmatch(r"api://[a-fA-F0-9-]{36}", self.audience)
        ):
            raise _deny()
        # Disable SDK body debug logs even if application logging is verbose.
        for name in (
            "boto3",
            "botocore",
            "azure.identity",
            "azure.core.pipeline.policies.http_logging_policy",
        ):
            logging.getLogger(name).setLevel(logging.WARNING)
        config = Config(
            connect_timeout=3,
            read_timeout=15,
            retries={"total_max_attempts": 1},
            ignore_configured_endpoint_urls=True,
        )
        self.identity = identity or ManagedIdentityCredential(
            client_id=settings.bedrock_managed_identity_client_id
        )
        self.sts = sts or boto3.client(
            "sts",
            region_name=settings.bedrock_region,
            config=config.merge(Config(signature_version=UNSIGNED)),
        )
        self.config = config
        self.lock = Lock()
        self.credentials = None
        self.expiry = datetime.min.replace(tzinfo=timezone.utc)

    def client(self, service, region):
        if service not in {"bedrock", "bedrock-runtime"} or region not in _SAFE_REGIONS:
            raise _deny()
        if os.environ.get("AWS_BEARER_TOKEN_BEDROCK"):
            raise _deny()
        with self.lock:
            if datetime.now(timezone.utc) + timedelta(minutes=5) >= self.expiry:
                try:
                    token = self.identity.get_token(self.audience + "/.default").token
                    claims = jwt.decode(token, options={"verify_signature": False})
                    if (
                        claims.get("iss") != f"https://sts.windows.net/{self.tenant}/"
                        or claims.get("aud") != self.audience
                        or claims.get("sub") != self.subject
                        or claims.get("tid") != self.tenant
                        or type(claims.get("exp")) is not int
                        or claims["exp"] <= time.time() + 60
                    ):
                        raise _deny()
                    result = self.sts.assume_role_with_web_identity(
                        RoleArn=self.role,
                        RoleSessionName="citizen-centric-research",
                        WebIdentityToken=token,
                        DurationSeconds=900,
                    )
                    creds = result["Credentials"]
                    expiry = creds["Expiration"]
                    if expiry.tzinfo is None or expiry <= datetime.now(
                        timezone.utc
                    ) + timedelta(minutes=5):
                        raise _deny()
                    self.credentials, self.expiry = creds, expiry
                except (
                    AzureError,
                    BotoCoreError,
                    ClientError,
                    KeyError,
                    TypeError,
                    ValueError,
                    jwt.PyJWTError,
                ):
                    raise _deny() from None
            return boto3.session.Session(
                aws_access_key_id=self.credentials["AccessKeyId"],
                aws_secret_access_key=self.credentials["SecretAccessKey"],
                aws_session_token=self.credentials["SessionToken"],
            ).client(service, region_name=region, config=self.config)


@lru_cache(maxsize=4)
def _federation(role, account, tenant, subject, audience, client_id, region):
    from types import SimpleNamespace

    return FederatedClients(
        SimpleNamespace(
            bedrock_role_arn=role,
            bedrock_account_id=account,
            bedrock_entra_tenant_id=tenant,
            bedrock_entra_subject=subject,
            bedrock_entra_audience=audience,
            bedrock_managed_identity_client_id=client_id,
            bedrock_region=region,
        )
    )


class BedrockResearchProvider:
    name = "bedrock"

    def __init__(
        self,
        policy,
        *,
        clients,
        ledger,
        max_input=12000,
        max_output=1200,
        max_attempts=2,
        sleep=time.sleep,
    ):
        self.policy, self.clients, self.ledger = policy, clients, ledger
        self.model = policy.model_id
        self.max_input = _integer(max_input, 100, 32000)
        self.max_output = _integer(max_output, 100, 4096)
        self.max_attempts = _integer(max_attempts, 1, 2)
        self.sleep = sleep
        self.scope = None
        self.guard = lambda: (
            None
        )  # authorised route revalidates live source/governance state

    def with_scope(self, organisation_id, study_id):
        self.scope = (organisation_id, study_id)
        return self

    def verify_privacy(self):
        if self.policy.expires <= datetime.now(timezone.utc):
            raise _deny()
        control = self.clients.client("bedrock", self.policy.region)
        if self.model.startswith("eu."):
            profile = control.get_inference_profile(
                inferenceProfileIdentifier=self.model
            )
            destinations = tuple(sorted(item["modelArn"] for item in profile["models"]))
            if (
                profile.get("status") != "ACTIVE"
                or destinations != self.policy.destinations
            ):
                raise _deny()
        else:
            model = control.get_foundation_model(modelIdentifier=self.model)[
                "modelDetails"
            ]
            if (
                model.get("modelArn") not in self.policy.destinations
                or model.get("modelLifecycle", {}).get("status") != "ACTIVE"
            ):
                raise _deny()
        regions = {self.policy.region} | {
            _MODEL_ARN.fullmatch(arn)[1] for arn in self.policy.destinations
        }
        for region in sorted(regions):
            client = self.clients.client("bedrock", region)
            # No project identifier/override is used in Converse. Region account
            # policy therefore applies. Any uncertain/legacy SDK response denies.
            if client.get_account_data_retention().get("mode") != "none":
                raise _deny()
            if client.get_model_invocation_logging_configuration().get("loggingConfig"):
                raise _deny()

    def answer(self, *, system_prompt, payload):
        if self.scope is None:
            raise _deny()
        identifier = None
        attempted = 0
        worst = self.policy.cost(self.max_input, self.max_output)
        charge, inputs, outputs, status = 0, 0, 0, "failed"
        try:
            sources = payload.get("sources")
            if (
                not isinstance(sources, list)
                or not 1 <= len(sources) <= 20
                or len(json.dumps(sources, ensure_ascii=False)) > MAX_CONTEXT_CHARS
                or set(payload) != {"task", "question", "methodology", "sources"}
                or len(json.dumps(payload, ensure_ascii=False).encode()) > 100_000
            ):
                raise _deny()
            identifier = self.ledger.reserve(
                organisation_id=self.scope[0],
                study_id=self.scope[1],
                amount=worst * self.max_attempts,
                model=self.model,
                region=self.policy.region,
            )
            self.verify_privacy()
            runtime = self.clients.client("bedrock-runtime", self.policy.region)
            content = {
                "system": [{"text": system_prompt}],
                "messages": [
                    {
                        "role": "user",
                        "content": [{"text": json.dumps(payload, ensure_ascii=False)}],
                    }
                ],
            }
            # Exact model counting; no character/token heuristic. Unsupported
            # CountTokens => fail closed, never relax the hard input limit.
            self.guard()
            inputs = _integer(
                runtime.count_tokens(
                    modelId=self.policy.destinations[0].split("/")[-1],
                    input={"converse": content},
                )["inputTokens"],
                1,
                self.max_input,
            )
            for attempt in range(self.max_attempts):
                self.guard()
                attempted += 1
                charge = (
                    worst * attempted
                )  # preserve conservative charge on ambiguous failures
                try:
                    result = runtime.converse(
                        modelId=self.model,
                        **content,
                        inferenceConfig={"maxTokens": self.max_output},
                        serviceTier={"type": "default"},
                    )
                    break
                except ClientError as exc:
                    code = exc.response.get("Error", {}).get("Code")
                    if code not in _TRANSIENT or attempted >= self.max_attempts:
                        raise _deny() from None
                    # Fixed bound, no retry of auth/validation or read timeouts.
                    self.sleep((0.1 + secrets.randbelow(100) / 1000) * (2**attempt))
            usage = result["usage"]
            inputs = _integer(usage["inputTokens"], 1, self.max_input)
            outputs = _integer(usage["outputTokens"], 0, self.max_output)
            if result.get("stopReason") != "end_turn":
                raise _deny()
            blocks = result["output"]["message"]["content"]
            if (
                not isinstance(blocks, list)
                or len(blocks) != 1
                or set(blocks[0]) != {"text"}
            ):
                raise _deny()
            text = blocks[0]["text"]
            if not isinstance(text, str) or len(text.encode()) > 64_000:
                raise _deny()
            output = json.loads(text)
            if not isinstance(output, dict) or set(output) != {"claims", "limitations"}:
                raise _deny()
            charge = worst * (attempted - 1) + self.policy.cost(inputs, outputs)
            status = "completed"
            return output  # full per-claim validation remains in run_assistant
        except (
            BotoCoreError,
            ClientError,
            AzureError,
            KeyError,
            TypeError,
            ValueError,
            AttributeError,
        ):
            raise _deny() from None
        finally:
            if identifier is not None:
                try:
                    self.ledger.settle(
                        identifier,
                        charge=charge,
                        input_tokens=inputs,
                        output_tokens=outputs,
                        attempts=attempted,
                        status=status,
                    )
                except Exception:
                    # Atomic settlement failure keeps the original reservation.
                    raise AssistantUnavailable(
                        "AI usage reconciliation is required before another request."
                    ) from None


def provider_from_bedrock_settings(settings):
    if not settings.bedrock_enabled:
        raise AssistantUnavailable(
            "Bedrock is disabled. Research remains available without AI."
        )
    policy = ModelPolicy.read(settings)
    from .ai_usage import BudgetLedger
    from .db import SessionLocal

    clients = _federation(
        settings.bedrock_role_arn,
        settings.bedrock_account_id,
        settings.bedrock_entra_tenant_id,
        settings.bedrock_entra_subject,
        settings.bedrock_entra_audience,
        settings.bedrock_managed_identity_client_id,
        settings.bedrock_region,
    )
    return BedrockResearchProvider(
        policy,
        clients=clients,
        ledger=BudgetLedger(SessionLocal),
        max_input=settings.bedrock_max_input_tokens,
        max_output=settings.bedrock_max_output_tokens,
        max_attempts=settings.bedrock_max_attempts,
    )
