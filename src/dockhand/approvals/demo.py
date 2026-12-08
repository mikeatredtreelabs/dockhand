"""The demo 3PL's action settings (decisions 0010 and 0011). Each 3PL sets its own in Phase 5.

Both of the inventory agent's acting tools are switched on, and adjustments worth up to
$200 run without a person, matching the demo procedure, where an inventory lead may
approve adjustments up to $200. Above that, a person approves each one.

The damage agent's record_damage is on, with the same $200 limit; its carrier claims always
need a person (policy), as do the billing agent's credits. The supervisor's routing tools
are on too (component 10): it routes messages on its own. So is the brand support agent's
escalate, which only hands a message to a person; its replies always need a person
(policy, decision 0015).
"""

from dockhand.harness.permissions import Settings

DEMO_SETTINGS = Settings(
    enabled_actions=frozenset(
        {
            "request_recount",
            "create_adjustment",
            "record_damage",
            "assign_agent",
            "assign_brand_support",
            "route_to_person",
            "escalate",
        }
    ),
    limits_cents={"auto_adjust_limit": 20_000},  # $200.00
)
