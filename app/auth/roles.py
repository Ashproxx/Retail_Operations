"""Workspace labels for trusted grants. Never authorize requests from these labels."""

from enum import StrEnum

from app.api.schemas import Role


class TargetRole(StrEnum):
    ADMIN = "Admin"
    HR = "HR"
    MANAGER = "Manager"
    VIEWER = "Viewer"


_LABELS = {
    Role.ADMIN: TargetRole.ADMIN,
    Role.HR_ADMIN: TargetRole.HR,
    Role.HR_USER: TargetRole.HR,
    Role.MANAGEMENT: TargetRole.MANAGER,
    Role.TEAM_LEAD: TargetRole.MANAGER,
    Role.STORE_MANAGER: TargetRole.MANAGER,
    Role.INVENTORY_MANAGER: TargetRole.MANAGER,
    Role.ANALYST: TargetRole.VIEWER,
    Role.PRICING_ANALYST: TargetRole.VIEWER,
    Role.SUPPORT_AGENT: TargetRole.VIEWER,
    Role.EMPLOYEE: TargetRole.VIEWER,
}

_PROVISION = {
    TargetRole.ADMIN: Role.ADMIN,
    TargetRole.HR: Role.HR_ADMIN,
    TargetRole.MANAGER: Role.MANAGEMENT,
    TargetRole.VIEWER: Role.ANALYST,
}


def target_role(role: Role) -> TargetRole:
    return _LABELS[role]


def resolve_role(text: str) -> Role:
    """Resolve operator input only. Preserve exact legacy grants, including scoped HR_USER."""
    normalized = text.strip().upper()
    if normalized in TargetRole.__members__:
        return _PROVISION[TargetRole[normalized]]
    return Role(normalized)
