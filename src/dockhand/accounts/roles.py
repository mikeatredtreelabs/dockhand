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
    # Ask for a new operations briefing, which the worker writes with the model (decision 0021)
    "request_briefing": frozenset({"admin", "supervisor"}),
    # Users, roles, limits, enabled actions and the AI budget
    "manage_tenant": frozenset({"admin"}),
    # The brand portal
    "use_brand_portal": frozenset({"brand_user"}),
    # Make, see and revoke your own access tokens for the MCP server (decision 0031). A
    # token can do only what its person's role can, so every role may have one.
    "manage_own_tokens": frozenset(ROLES),
}


# Which permission a person needs to decide a held call, by the tool that was held. Warehouse
# actions are for supervisors; what is said or paid to a brand is also for account managers.
# A tool not listed here can be decided by nobody, like a tool missing from the policy.
DECIDE_PERMISSION_BY_TOOL: dict[str, str] = {
    "request_recount": "decide_approvals",
    "create_adjustment": "decide_approvals",
    "record_damage": "decide_approvals",
    "open_carrier_claim": "decide_approvals",
    "draft_credit": "decide_brand_matters",
    "send_reply": "decide_brand_matters",
    "escalate": "decide_brand_matters",
}


def allowed(role: str, permission: str) -> bool:
    """True only if the permission exists and lists the role."""
    return role in PERMISSIONS.get(permission, frozenset())


def is_staff(role: str) -> bool:
    return role in STAFF_ROLES


def may_decide(role: str, tool: str) -> bool:
    """True if this role may approve or reject a held call to this tool."""
    permission = DECIDE_PERMISSION_BY_TOOL.get(tool)
    return permission is not None and allowed(role, permission)
