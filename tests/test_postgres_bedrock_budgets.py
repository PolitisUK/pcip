"""Real PostgreSQL locking/atomicity test; CI migration job runs this separately."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import uuid4
import pytest
from sqlalchemy import select
from app.ai_usage import BudgetLedger, budget_keys
from app.db import SessionLocal, engine
from app.models import Organisation, User, Project, Study, ResearchAIBudget
from app.research_assistant import AssistantUnavailable

pytestmark = pytest.mark.skipif(
    engine.dialect.name != "postgresql",
    reason="requires disposable CI PostgreSQL service",
)


def test_postgres_budget_reservation_is_atomic_across_both_scopes():
    marker = uuid4().hex
    with SessionLocal.begin() as db:
        org = Organisation(
            name="Fictional budget " + marker, slug="fictional-budget-" + marker
        )
        db.add(org)
        db.flush()
        user = User(
            organisation_id=org.id,
            name="Fictional operator",
            email=marker + "@example.test",
        )
        db.add(user)
        db.flush()
        project = Project(
            organisation_id=org.id,
            title="Fictional",
            code=marker,
            created_by_id=user.id,
        )
        db.add(project)
        db.flush()
        study = Study(
            organisation_id=org.id,
            project_id=project.id,
            title="Fictional",
            code=marker,
            created_by_id=user.id,
        )
        db.add(study)
        db.flush()
        org_id, study_id = org.id, study.id
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        for key in budget_keys(org_id, study_id, month):
            db.add(
                ResearchAIBudget(
                    key=key,
                    organisation_id=org_id,
                    study_id=study_id if key.startswith("study") else None,
                    month=month,
                    enabled=True,
                    limit_microusd=100,
                    max_concurrent=10,
                )
            )
    ledger = BudgetLedger(SessionLocal)

    def reserve(_):
        try:
            return ledger.reserve(
                organisation_id=org_id,
                study_id=study_id,
                amount=60,
                model="fictional-test",
                region="eu-west-2",
            )
        except AssistantUnavailable:
            return None

    with ThreadPoolExecutor(max_workers=6) as pool:
        ids = list(pool.map(reserve, range(6)))
    assert len([i for i in ids if i]) == 1
    identifier = next(i for i in ids if i)
    with SessionLocal() as db:
        assert all(
            b.reserved_microusd == 60
            for b in db.scalars(
                select(ResearchAIBudget).where(
                    ResearchAIBudget.organisation_id == org_id
                )
            )
        )
    ledger.settle(identifier, charge=20, status="completed")
    ledger.settle(identifier, charge=20, status="completed")
    with SessionLocal() as db:
        assert all(
            b.reserved_microusd == 0 and b.spent_microusd == 20
            for b in db.scalars(
                select(ResearchAIBudget).where(
                    ResearchAIBudget.organisation_id == org_id
                )
            )
        )
