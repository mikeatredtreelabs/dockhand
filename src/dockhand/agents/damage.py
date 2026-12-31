"""The damage and claims agent: investigates damaged goods, found at the dock when a truck
is unloaded or reported by a customer after delivery.

For each damage report it works out who caused the damage (the carrier, in transit, or the
warehouse), takes damaged stock out of sellable inventory, asks for a carrier claim when
the carrier is liable and the damage is worth claiming, and proposes what happens to the
goods under the brand's rules.

Like every agent, it is the shared harness plus its own instructions and tools (common.py
does the rest). Run it on an open damage exception from the simulator:

    uv run python -m dockhand.agents.damage              # oldest open damage exception
    uv run python -m dockhand.agents.damage EXC-000031   # a specific one

Its two acting tools (tools/damage.py) are tied to the exception's own damage report. The
permission hook decides each time: recording damage worth up to the 3PL's limit runs at
once, and a carrier claim always waits for a person. A held call pauses the run, and the
person's decision resumes it (agents/resume.py, component 9).
"""

from dockhand.agents.common import AgentDefinition, ExceptionRecord, run_cli
from dockhand.agents.prompt_files import load_prompt

# The job description Claude reads first, in its own prompt file (decision 0029)
INSTRUCTIONS = load_prompt("damage")

TOOL_NAMES = [
    "get_shipment",
    "get_photos",
    "get_brand_rules",
    "record_damage",
    "open_carrier_claim",
]


def describe_task(record: ExceptionRecord) -> str:
    # The task is also the knowledge search's query (component 4): it names the decisions,
    # which finds the damaged goods procedure and the brand's damage rule. The value is
    # given as the total ("worth $32.50 in all"): written "5 x SKU ($32.50)" it read as a
    # unit price, and the agent multiplied it again (eval 03, 2026-12-16).
    (line,) = record.details
    value = line["damaged_value_cents"] / 100
    if line["source"] == "receiving":
        where = (
            f"found at the dock when the truck on {record.asn_number} was unloaded "
            f"(receipt {record.receipt_number})"
        )
    else:
        where = f"reported by the customer after order {record.order_number} was delivered"
    return (
        f"{record.brand_id} damaged goods: investigate exception {record.exception_number}. "
        f"Damage report {record.damage_number}: {line['damaged_qty']} units of SKU "
        f"{line['sku']} damaged, worth ${value:,.2f} in all, {where}. Decide who caused the "
        "damage (the carrier in transit or the warehouse), whether to record the damaged stock "
        "and file a carrier claim, and what happens to the damaged goods under the brand's "
        "rules."
    )


DAMAGE = AgentDefinition(
    name="damage",
    exception_type="damage",
    instructions=INSTRUCTIONS,
    tool_names=TOOL_NAMES,
    describe_task=describe_task,
    # Measured with the real embedder on the simulator's damage exceptions: the procedure's
    # "Who caused the damage" and "Carrier claims" sections came back as low as 11th, and
    # the brand's damage rule as low as 10th, because each brand's other rules (returns,
    # adjustments) also mention damage. 12 finds all of them; each section is short.
    knowledge_limit=12,
    cites_sources=True,  # checked citations (decision 0042)
)


if __name__ == "__main__":
    run_cli(DAMAGE)
