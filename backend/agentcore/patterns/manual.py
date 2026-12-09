from datetime import UTC, datetime
from itertools import combinations
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.patterns.evidence import MAX_GROUP, members
from agentcore.patterns.grouping import audit, lock_scope, replace_pair
from agentcore.patterns.models import GroupMember, PatternExclusion, ScriptGroup, SkillCandidate
from agentcore.patterns.similarity import ALGORITHM, compare


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["merge", "split", "exclude"]
    reason: Literal["same_purpose", "different_rules", "incorrect_member", "reviewed_evidence"]
    other_group_id: UUID | None = None
    script_ids: list[UUID] = Field(default_factory=list, max_length=MAX_GROUP)


def owned_group(db: Session, owner: UUID, group: UUID) -> ScriptGroup:
    found = db.scalar(
        select(ScriptGroup).where(ScriptGroup.id == group, ScriptGroup.owner_id == owner)
    )
    if found is None:
        raise ApiError(404, "pattern_group_not_found", "Pattern group was not found.")
    return found


def apply_decision(db: Session, owner: UUID, identity: UUID, decision: Decision) -> ScriptGroup:
    group = owned_group(db, owner, identity)
    lock_scope(db, owner, group.project_slug)
    source = members(db, owner, group.project_slug, group=group.id)
    ids = set(decision.script_ids)
    action = decision.action
    if action == "merge":
        target_id = decision.other_group_id
        if target_id is None or target_id == identity or ids:
            raise ApiError(422, "invalid_pattern_selection", "Choose another group.")
        other = owned_group(db, owner, target_id)
        if other.project_slug != group.project_slug:
            raise ApiError(404, "pattern_group_not_found", "Pattern group was not found.")
        incoming = members(db, owner, group.project_slug, group=other.id)
        if not source or not incoming or len(source) + len(incoming) > MAX_GROUP:
            raise ApiError(409, "pattern_group_limit", "Combined group exceeds the allowed size.")
        for first, second in combinations(source + incoming, 2):
            comparison = compare(first.evidence, second.evidence)
            if comparison.conflicts:
                raise ApiError(
                    409, "pattern_conflict", "The group has incompatible semantic rules."
                )
            replace_pair(db, first, second, comparison)
        db.execute(
            update(GroupMember)
            .where(GroupMember.script_id.in_([item.id for item in incoming]))
            .values(group_id=group.id)
        )
        other.locked = True
        audit(db, owner, other, "merged_into", decision.reason)
    elif (
        decision.other_group_id is not None
        or not ids
        or not ids <= {item.id for item in source}
        or (action == "split" and len(ids) == len(source))
    ):
        raise ApiError(422, "invalid_pattern_selection", "Choose a valid subset of the group.")
    elif action == "split":
        split = ScriptGroup(
            id=uuid4(),
            owner_id=owner,
            project_slug=group.project_slug,
            algorithm=ALGORITHM,
            locked=True,
        )
        db.add(split)
        db.flush()
        db.execute(
            update(GroupMember).where(GroupMember.script_id.in_(ids)).values(group_id=split.id)
        )
        audit(db, owner, split, "split_created", decision.reason)
    else:
        db.execute(delete(GroupMember).where(GroupMember.script_id.in_(ids)))
        db.add_all([PatternExclusion(script_id=item) for item in ids])
    group.locked = True
    group.analyzed_at = datetime.now(UTC)
    changed = [group.id, decision.other_group_id] if action == "merge" else [group.id]
    db.execute(
        update(SkillCandidate)
        .where(SkillCandidate.group_id.in_(changed), SkillCandidate.status != "rejected")
        .values(status="stale")
    )
    audit(db, owner, group, action, decision.reason)
    db.flush()
    return group
