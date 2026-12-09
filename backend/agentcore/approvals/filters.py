from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.approvals.schemas import ProposalView
from agentcore.scripts.models import Script


class ApprovalFilters(BaseModel):
    q: Annotated[str, Field(max_length=120)] = ""
    agent: UUID | None = None
    category: Annotated[str | None, Field(max_length=64)] = None
    complexity: Literal["moderate", "review"] | None = None
    priority: Literal["high", "normal", "unknown"] | None = None
    min_tasks: Annotated[int | None, Field(ge=0, le=1_000_000)] = None
    since: AwareDatetime | None = None
    has_tool: bool | None = None
    sort: Literal["newest", "tasks", "savings", "cost"] = "newest"

    def matches(self, db: Session, item: ProposalView) -> bool:
        candidate = item.candidate
        details = candidate.proposal if candidate is not None else None
        tasks = candidate.task_count if candidate is not None else None
        if self.q:
            terms = [item.project_slug, str(item.id)]
            if details is not None:
                terms.extend(
                    [details.name, details.purpose, details.category, *details.supported_tasks]
                )
            if self.q.casefold() not in " ".join(terms).casefold():
                return False
        if self.category is not None and (details is None or self.category != details.category):
            return False
        if self.complexity is not None and (
            details is None or self.complexity != details.complexity
        ):
            return False
        if self.priority is not None:
            priority = "unknown" if tasks is None else "high" if tasks >= 5 else "normal"
            if self.priority != priority:
                return False
        if self.min_tasks is not None and (tasks is None or tasks < self.min_tasks):
            return False
        if self.since is not None and item.updated_at < self.since:
            return False
        if self.has_tool is not None and self.has_tool != bool(details and details.related_tools):
            return False
        if self.agent is not None:
            if candidate is None or not candidate.source_ids:
                return False
            if (
                db.scalar(
                    select(Script.id)
                    .where(Script.id.in_(candidate.source_ids), Script.agent_id == self.agent)
                    .limit(1)
                )
                is None
            ):
                return False
        return True

    def sort_key(self, item: ProposalView) -> tuple[bool, Decimal]:
        candidate = item.candidate
        details = candidate.proposal if candidate is not None else None
        observed: int | str | None = None
        if self.sort == "tasks" and candidate is not None:
            observed = candidate.task_count
        elif details is not None:
            observed = (
                details.economics.estimated_savings
                if self.sort == "savings"
                else details.economics.creation_cost
            )
        if observed is not None:
            try:
                amount = Decimal(observed)
                if amount.is_finite():
                    return False, amount if self.sort == "cost" else -amount
            except InvalidOperation:
                pass
        return True, Decimal(0)
