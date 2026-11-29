"""Plan or explicitly approved fictional-only comparative evaluation.

Default is offline: prints the plan without credentials or inference. Live mode
requires a non-production managed-identity environment and an explicit USD cap.
No production SessionLocal or participant database is used by the live harness.
"""

import argparse
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.ai_usage import BudgetLedger, budget_keys
from app.bedrock_provider import BedrockResearchProvider, ModelPolicy, _federation
from app.db import Base
from app.models import Organisation, User, Project, Study, ResearchAIBudget
from app.research_assistant import AssistantSource, methodology_decision, run_assistant

DATASET = (
    Path(__file__).resolve().parents[1]
    / "tests/fixtures/bedrock/fictional_longitudinal.json"
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--policies", type=Path)
    parser.add_argument("--approve-spend-usd", type=Decimal)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    fixture = json.loads(DATASET.read_text())
    if not args.run:
        print(
            json.dumps(
                {
                    "status": "offline_plan_only",
                    "fictional_entries": len(fixture["entries"]),
                    "questions": fixture["questions"],
                    "rubric": fixture["rubric"],
                    "provider_calls": 0,
                },
                indent=2,
            )
        )
        return
    if settings.environment.lower() not in {
        "development",
        "dev",
        "test",
        "testing",
        "staging",
    }:
        parser.error("Live evaluation is forbidden in production.")
    if (
        not args.policies
        or not args.output
        or args.approve_spend_usd is None
        or not args.approve_spend_usd.is_finite()
        or not 0 < args.approve_spend_usd <= 5
    ):
        parser.error(
            "Live evaluation requires reviewed --policies, --output and explicit --approve-spend-usd >0 and <=5."
        )
    policies = json.loads(args.policies.read_text())
    if not isinstance(policies, list) or not 1 <= len(policies) <= 3:
        parser.error(
            "Explicitly select one to three approved policies; there is no automatic model selection."
        )
    report = []
    with TemporaryDirectory(prefix="pcip-fictional-ai-") as tmp:
        engine = create_engine(f"sqlite:///{tmp}/evaluation.db")
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        with sessions.begin() as db:
            db.add(
                Organisation(
                    id=1,
                    name="Fictional Merebridge Council",
                    slug="fictional-evaluation",
                )
            )
            db.flush()
            db.add(
                User(
                    id=1,
                    organisation_id=1,
                    name="Fictional evaluator",
                    email="fictional@example.test",
                )
            )
            db.flush()
            db.add(
                Project(
                    id=1,
                    organisation_id=1,
                    title="Fictional mobility",
                    code="FICTIONAL",
                    created_by_id=1,
                )
            )
            db.flush()
            db.add(
                Study(
                    id=1,
                    organisation_id=1,
                    project_id=1,
                    title="Fictional trajectories",
                    code="FICTIONAL",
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
                        limit_microusd=int(args.approve_spend_usd * 1_000_000),
                        max_concurrent=1,
                    )
                )
        ledger = BudgetLedger(sessions)
        config = SimpleNamespace(
            primary_methodology_id="M08",
            methodology_variant="inductive",
            research_design="not_specified",
            analysis_approaches_json='["reflexive_thematic"]',
            library_version="1.0.0",
            protocol_version="fictional-v1",
            ai_enabled=True,
            allowed_ai_tasks_json='["retrieval","negative_case_retrieval"]',
            researcher_confirmed_at=object(),
        )
        for manifest in policies:
            run_settings = settings.model_copy(
                update={
                    "bedrock_model_id": manifest["model_id"],
                    "bedrock_region": manifest["region"],
                    "bedrock_policy_json": json.dumps(manifest),
                }
            )
            policy = ModelPolicy.read(run_settings)
            clients = _federation(
                settings.bedrock_role_arn,
                settings.bedrock_account_id,
                settings.bedrock_entra_tenant_id,
                settings.bedrock_entra_subject,
                settings.bedrock_entra_audience,
                settings.bedrock_managed_identity_client_id,
                policy.region,
            )
            provider = BedrockResearchProvider(
                policy, clients=clients, ledger=ledger, max_attempts=1
            ).with_scope(1, 1)
            for task in fixture["questions"]:
                sources = [
                    AssistantSource(
                        citation_id=f"response:{i}",
                        source_type="response",
                        source_id=i,
                        label=f"Fictional entry {i}",
                        excerpt=entry["text"],
                        source_url=f"/fictional/{i}",
                        occurred_at=datetime.fromisoformat(
                            entry["date"] + "T12:00:00+00:00"
                        ),
                        participant_reference=entry["case"],
                    )
                    for i, entry in enumerate(fixture["entries"], 1)
                ]
                started = datetime.now(timezone.utc)
                item = {"model": policy.model_id, "question_id": task["id"]}
                try:
                    answer = run_assistant(
                        provider=provider,
                        question=task["question"],
                        task=task["task"],
                        sources=sources,
                        decision=methodology_decision(
                            config, task["task"], task["question"]
                        ),
                    )
                    item.update(
                        status="requires_human_rubric_review",
                        claims=answer.claims,
                        limitations=answer.limitations,
                    )
                except Exception as error:
                    item.update(
                        status="rejected_or_unavailable",
                        error_category=type(error).__name__,
                    )
                item["elapsed_seconds"] = (
                    datetime.now(timezone.utc) - started
                ).total_seconds()
                report.append(item)
        with sessions() as db:
            from sqlalchemy import select
            from app.models import ResearchAIUsage

            usage = [
                {
                    c: getattr(row, c)
                    for c in (
                        "model_id",
                        "input_tokens",
                        "output_tokens",
                        "attempts",
                        "charged_microusd",
                        "status",
                    )
                }
                for row in db.scalars(select(ResearchAIUsage))
            ]
        args.output.write_text(
            json.dumps(
                {
                    "fictional_only": True,
                    "human_scores": None,
                    "production_model_approved": False,
                    "results": report,
                    "usage": usage,
                },
                indent=2,
            )
        )
        engine.dispose()


if __name__ == "__main__":
    main()
