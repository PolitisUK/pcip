"""Atomic organisation AND study spending reservations, independent of request rollback.

A crash keeps its full reservation and concurrency slot. Operators must reconcile
against billing/in-flight state; time alone never authorises releasing a reservation.
USD micro-units, not binary floats. These limits exclude taxes and unrelated AWS costs.
"""

from datetime import datetime, timezone
from uuid import uuid4
from sqlalchemy import select, update
from .models import ResearchAIBudget, ResearchAIUsage, Study
from .research_assistant import AssistantUnavailable


def budget_keys(org, study, month):
    return (f"org:{org}:{month}", f"study:{study}:{month}")


class BudgetLedger:
    def __init__(self, session_factory):
        self.sessions = session_factory

    def reserve(self, *, organisation_id, study_id, amount, model, region):
        if not isinstance(amount, int) or not 0 < amount <= 100_000_000:
            raise AssistantUnavailable(
                "AI request cost exceeds the configured safety limit."
            )
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        with self.sessions() as db, db.begin():
            if (
                db.scalar(
                    select(Study.id).where(
                        Study.id == study_id, Study.organisation_id == organisation_id
                    )
                )
                is None
            ):
                raise AssistantUnavailable("AI usage scope is unavailable.")
            for index, key in enumerate(budget_keys(organisation_id, study_id, month)):
                result = db.execute(
                    update(ResearchAIBudget)
                    .where(
                        ResearchAIBudget.key == key,
                        ResearchAIBudget.organisation_id == organisation_id,
                        ResearchAIBudget.month == month,
                        ResearchAIBudget.study_id == (None if index == 0 else study_id),
                        ResearchAIBudget.enabled.is_(True),
                        ResearchAIBudget.active_requests
                        < ResearchAIBudget.max_concurrent,
                        ResearchAIBudget.spent_microusd
                        + ResearchAIBudget.reserved_microusd
                        + amount
                        <= ResearchAIBudget.limit_microusd,
                    )
                    .values(
                        reserved_microusd=ResearchAIBudget.reserved_microusd + amount,
                        active_requests=ResearchAIBudget.active_requests + 1,
                    )
                )
                if result.rowcount != 1:
                    raise AssistantUnavailable(
                        "AI is disabled or its monthly spending/concurrency limit has been reached."
                    )
            identifier = str(uuid4())
            db.add(
                ResearchAIUsage(
                    id=identifier,
                    organisation_id=organisation_id,
                    study_id=study_id,
                    month=month,
                    model_id=model,
                    region=region,
                    reserved_microusd=amount,
                )
            )
        return identifier

    def settle(
        self,
        identifier,
        *,
        charge,
        input_tokens=0,
        output_tokens=0,
        attempts=0,
        status="failed",
    ):
        with self.sessions() as db, db.begin():
            usage = db.scalar(
                select(ResearchAIUsage)
                .where(ResearchAIUsage.id == identifier)
                .with_for_update()
            )
            if usage is None or usage.status != "reserved":
                return
            if not 0 <= charge <= usage.reserved_microusd or status not in {
                "completed",
                "failed",
                "rejected",
            }:
                raise ValueError("Invalid AI usage settlement")
            # CAS also makes duplicate settlement safe on SQLite, which ignores FOR UPDATE.
            result = db.execute(
                update(ResearchAIUsage)
                .where(
                    ResearchAIUsage.id == identifier,
                    ResearchAIUsage.status == "reserved",
                )
                .values(
                    status=status,
                    charged_microusd=charge,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    attempts=attempts,
                    completed_at=datetime.now(timezone.utc),
                )
            )
            if result.rowcount != 1:
                return
            for key in budget_keys(usage.organisation_id, usage.study_id, usage.month):
                db.execute(
                    update(ResearchAIBudget)
                    .where(ResearchAIBudget.key == key)
                    .values(
                        reserved_microusd=ResearchAIBudget.reserved_microusd
                        - usage.reserved_microusd,
                        spent_microusd=ResearchAIBudget.spent_microusd + charge,
                        active_requests=ResearchAIBudget.active_requests - 1,
                    )
                )
