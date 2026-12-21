"""The personal-data guardrail (decision 0038): the detector itself, and the four places it
is used (the portal, the message loader, the reply tool and the approval page)."""

import pytest
from test_brand_support_agent import ScriptedModel, add_message, load, run, tools
from test_portal_questions import _ask, _client, _route, portal  # noqa: F401 - fixture

from dockhand import privacy
from dockhand.api.console import _warnings
from dockhand.harness.conversation import ToolCall
from dockhand.messages.store import list_messages, load_message

# --- What it finds -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Charge my card 4111 1111 1111 1111 please", "card"),
        ("card 4111-1111-1111-1111", "card"),
        ("card 4111.1111.1111.1111 or 4111/1111/1111/1111", "card"),
        ("Amex 378282246310005", "card"),
        ("My SSN is 123-45-6789.", "ssn"),
        ("ssn: 123456789", "ssn"),
        ("Bank account number: 00123456789", "bank"),
        ("routing # 021000021 and checking account 4455667788", "bank"),
        ("IBAN GB82 WEST 1234 5698 7654 32", "bank"),
        ("Reach Dana at dana.whitfield@example.com", "email"),
        ("Call (555) 201-7788", "phone"),
        ("Call 555-201-7788 or 555.201.7788", "phone"),
        ("Call +1 555 201 7788", "phone"),
    ],
)
def test_it_finds_personal_data(text, kind):
    assert kind in privacy.kinds(text)


@pytest.mark.parametrize(
    "text",
    [
        "Do you have tracking for order ORD-000123? Our customer is asking.",
        "Tracking 1Z839201734 shows it in transit.",  # 9 digits after a prefix
        "Invoice INV-000042 charged $1,234.50 for 6 pallets on 2026-12-14.",
        "Card 4111 1111 1111 1112 fails the checksum",  # not a real card number
        "Our account 884213 with you",  # a bare account: often a customer number
        "SSN 000-12-3456 can never be issued",
        "Shelf A-03-2 has 5551234567 units",  # ten digits with no separators
        "SKU KR-COF-001, EXC-000037, ASN-000210, MSG-000004, APR-000002",
    ],
)
def test_it_leaves_ordinary_warehouse_text_alone(text):
    assert privacy.find(text) == []


def test_masking_replaces_each_piece_and_keeps_the_rest():
    text = "Order ORD-000123 for Dana, dana@example.com or 555-201-7788. Card 4111111111111111."

    assert privacy.mask(text) == (
        "Order ORD-000123 for Dana, [email address removed] or [phone number removed]. "
        "Card [card number removed]."
    )
    assert privacy.mask("Nothing here.") == "Nothing here."


def test_a_bank_number_keeps_its_words_and_loses_its_digits():
    assert (
        privacy.mask("bank account no. 00123456789")
        == "bank account no. [bank account number removed]"
    )


def test_describe_and_warnings_are_plain_words():
    assert privacy.describe({"phone", "card"}) == "a card number and a phone number"
    assert privacy.describe({"email"}) == "an email address"
    assert privacy.warnings("Your order shipped.") == []
    (sensitive, other) = privacy.warnings("Card 4111111111111111, call 555-201-7788")
    assert "a card number" in sensitive and "reject it" in sensitive
    assert "a phone number" in other
    (placeholder,) = privacy.warnings("We'll call you at [phone number removed].")
    assert "placeholder" in placeholder


# --- Where it is used ----------------------------------------------------------------------


def test_agents_read_messages_masked_and_the_warehouse_keeps_the_original(warehouse_conn):
    body = "Where is ORD-000001? Customer is dana@example.com, 555-201-7788."
    message = add_message(warehouse_conn, body)

    assert message.body == (
        "Where is ORD-000001? Customer is [email address removed], [phone number removed]."
    )
    assert load_message(warehouse_conn, message.message_number).body == message.body
    assert list_messages(warehouse_conn)[0].body == message.body
    stored = warehouse_conn.execute(
        "SELECT body FROM messages WHERE message_number = %s", (message.message_number,)
    ).fetchone()[0]
    assert stored == body


def test_a_portal_question_with_a_card_number_is_refused_and_not_stored(
    portal,  # noqa: F811 - the fixture imported above
    warehouse_conn,
):
    kettle = _client("kettle@brands.example")

    refused = _ask(kettle, "Refund it to my card 4111 1111 1111 1111")

    assert refused.status_code == 422
    assert "a card number" in refused.json()["detail"]
    stored = warehouse_conn.execute(
        "SELECT count(*) FROM messages WHERE body LIKE '%%4111%%'"
    ).fetchone()[0]
    assert stored == 0


def test_a_portal_question_with_a_phone_number_is_masked_for_the_agents(
    portal,  # noqa: F811 - the fixture imported above
    agent_conn,
    actor_conn,
):
    kettle = _client("kettle@brands.example")
    asked = _ask(kettle, "Has ORD-000001 shipped? The customer is at 555-201-7788.")
    assert asked.status_code == 202
    # The brand sees its own words
    assert "555-201-7788" in asked.json()["body"]

    supervisor = ScriptedModel(
        [ToolCall("assign_brand_support", {"brief": "The brand asks whether an order shipped."})]
    )
    # The agent repeats the placeholder in its draft: the approver is warned
    agent = ScriptedModel([ToolCall("send_reply", {"text": "We'll call [phone number removed]."})])
    _route(portal, agent_conn, actor_conn, supervisor, agent)

    for model in (supervisor, agent):
        assert "555-201-7788" not in model.tasks[0]
        assert "[phone number removed]" in model.tasks[0]
    staff = _client("accounts@redclay.example")
    (pending,) = staff.get("/api/console/approvals?status=pending").json()
    detail = staff.get(f"/api/console/approvals/{pending['approval_number']}").json()
    (warning,) = detail["warnings"]
    assert "placeholder" in warning


def test_the_approval_page_warns_about_personal_data_in_any_text_field():
    assert _warnings({"text": "Your parcel shipped."}) == []
    assert _warnings({"change": -12, "reason": "Recount."}) == []
    (warning,) = _warnings({"text": "Write to dana@example.com"})
    assert "an email address" in warning


def test_send_reply_refuses_sensitive_numbers_even_after_approval(
    warehouse_conn, agent_conn, actor_conn
):
    message, _ = load(warehouse_conn, "01-tracking-in-transit")
    send = tools(agent_conn, actor_conn, message, approval="APR-000001")["send_reply"]

    refused = send.run({"text": "We refunded card 4111 1111 1111 1111."})
    sent = run(send, {"text": "On its way. Questions? Call us at 555-201-7788."})

    assert refused.startswith("Refused: the reply contains a card number.")
    # A phone number is allowed: the 3PL may give its own; the approver was warned
    assert sent["sent"] == message.message_number
