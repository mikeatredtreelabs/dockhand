"""What each role may do (Phase 5, decision 0019).

Like the tool policy (policies/default.toml), the rules live in one place, and anything not
listed is refused: a role gets a permission only if it is written here. The pages and the
API ask `allowed(role, permission)`; which rows a person sees (their 3PL, their brand) is
the database's job (row-level security), not this file's.
"""

ROLES = ("admin", "supervisor", "account_manager", "viewer", "brand_user")

# The 3PL's own staff see every brand of their 3PL; a brand user sees only their brand.
STAFF_ROLES = frozenset({"admin", "supervisor", "account_manager", "viewer"})

PERMISSIONS: dict[str, frozenset[str]] = {
    # Look at exceptions, the warehouse's products and stock
    "view_warehouse": frozenset(ROLES),
    # The operations console: queue, audit trail, dashboards, briefings
    "view_console": STAFF_ROLES,
    # Approve or reject a held agent action (the amount limits per role come later)
    "decide_approvals": frozenset({"admin", "supervisor"}),
    # Approve brand replies and billing credits
    "decide_brand_matters": frozenset({"admin", "supervisor", "account_manager"}),
    # Users, roles, limits, enabled actions and the AI budget
    "manage_tenant": frozenset({"admin"}),
    # The brand portal
    "use_brand_portal": frozenset({"brand_user"}),
}


def allowed(role: str, permission: str) -> bool:
    """True only if the permission exists and lists the role."""
    return role in PERMISSIONS.get(permission, frozenset())


def is_staff(role: str) -> bool:
    return role in STAFF_ROLES
