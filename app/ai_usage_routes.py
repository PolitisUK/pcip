"""Organisation-owner controls for monthly inference opt-in, caps and kill switches."""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from fastapi import Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from .db import get_db
from .models import ResearchAIBudget, ResearchAIUsage, Study
from .services import audit


def register_ai_usage_routes(app, *, roles, csrf_protect, render):
    @app.get("/research-ai-usage")
    def usage_page(
        request: Request,
        user=Depends(roles("owner", "admin")),
        db: Session = Depends(get_db),
    ):
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        budgets = db.scalars(
            select(ResearchAIBudget)
            .where(
                ResearchAIBudget.organisation_id == user.organisation_id,
                ResearchAIBudget.month == month,
            )
            .order_by(ResearchAIBudget.key)
        ).all()
        usage = db.scalars(
            select(ResearchAIUsage)
            .where(ResearchAIUsage.organisation_id == user.organisation_id)
            .order_by(ResearchAIUsage.created_at.desc())
            .limit(100)
        ).all()
        studies = db.scalars(
            select(Study)
            .where(Study.organisation_id == user.organisation_id)
            .order_by(Study.title)
        ).all()
        return render(
            request,
            "research_ai_usage.html",
            user=user,
            budgets=budgets,
            usage=usage,
            studies=studies,
            month=month,
        )

    @app.post("/research-ai-usage")
    def set_budget(
        study_id: int = Form(0),
        monthly_usd: str = Form(...),
        enabled: bool = Form(False),
        max_concurrent: int = Form(1),
        user=Depends(roles("owner", "admin")),
        csrf_ok: None = Depends(csrf_protect),
        db: Session = Depends(get_db),
    ):
        if study_id < 0 or not 1 <= max_concurrent <= 10:
            raise HTTPException(422, "Invalid AI budget scope or concurrency limit.")
        if (
            study_id
            and db.scalar(
                select(Study.id).where(
                    Study.id == study_id, Study.organisation_id == user.organisation_id
                )
            )
            is None
        ):
            raise HTTPException(404, "Study is unavailable.")
        try:
            value = Decimal(monthly_usd)
            if (
                not value.is_finite()
                or value < 0
                or value > 1000
                or value.as_tuple().exponent < -2
            ):
                raise ValueError()
            limit = int(value * 1_000_000)
        except (ValueError, InvalidOperation):
            raise HTTPException(
                422,
                "Enter a monthly USD limit between 0 and 1000, with at most two decimal places.",
            ) from None
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        key = (
            f"study:{study_id}:{month}"
            if study_id
            else f"org:{user.organisation_id}:{month}"
        )
        row = db.scalar(
            select(ResearchAIBudget)
            .where(ResearchAIBudget.key == key)
            .with_for_update()
        )
        if row is None:
            row = ResearchAIBudget(
                key=key,
                organisation_id=user.organisation_id,
                study_id=study_id or None,
                month=month,
            )
            db.add(row)
        elif row.spent_microusd + row.reserved_microusd > limit:
            raise HTTPException(
                409,
                "The limit cannot be lower than spent and reserved usage. Disable AI to stop new requests.",
            )
        row.enabled, row.limit_microusd, row.max_concurrent = (
            enabled,
            limit,
            max_concurrent,
        )
        audit(
            db,
            user.organisation_id,
            user.id,
            "research_ai.budget_changed",
            "research_ai_budget",
            key,
            "Monthly usage policy changed; no research content recorded.",
        )
        db.commit()
        return RedirectResponse("/research-ai-usage", 303)
