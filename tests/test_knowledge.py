"""Tests for the knowledge base: chunking, storing, and searching within a scope.

Uses the test database and the fake WordEmbedder from conftest.py, so no model is
downloaded. Searches run as the read-only dockhand_agent user, as they do in a real run.
"""

import psycopg
import pytest

from dockhand.harness.tools import RunScope
from dockhand.knowledge.store import (
    Document,
    KnowledgeBase,
    add_document,
    split_into_chunks,
    to_vector,
)
from dockhand.warehouse import catalog

KETTLE = RunScope(catalog.THREEPL_ID, "kettle-ridge")
SWITCHGRASS = RunScope(catalog.THREEPL_ID, "switchgrass")

# Switchgrass's own wording about tents, used to search from other scopes
TENT_RULE = "Tents and sleeping bags must be stored off the floor."


KETTLE_RULES = "Kettle Ridge Coffee: handling rules"
SWITCHGRASS_RULES = "Switchgrass Outdoor: handling rules"
BARKWELL_RULES = "Barkwell Pet Provisions: handling rules"


def documents_in(snippets):
    """The titles of the documents the snippets came from ("Title > Section")."""
    return {snippet.source.split(" > ")[0] for snippet in snippets}


def test_documents_are_split_at_their_section_headings():
    body = "# Title\n\nIntro line.\n\n## Shortages\n\nReport them.\n\n## Storage\n\nOff the floor."

    chunks = split_into_chunks(body)

    assert [(c.heading, c.text) for c in chunks] == [
        ("Introduction", "Intro line."),
        ("Shortages", "Report them."),
        ("Storage", "Off the floor."),
    ]


def test_a_long_section_is_split_at_blank_lines():
    paragraph = "word " * 200  # about 1,000 characters
    body = f"## Long\n\n{paragraph}\n\n{paragraph}\n\n{paragraph}"

    chunks = split_into_chunks(body)

    assert len(chunks) == 3
    assert all(chunk.heading == "Long" for chunk in chunks)


def test_vectors_are_written_in_pgvectors_text_form():
    assert to_vector([0.5, -1.0, 0.25]) == "[0.5,-1,0.25]"


def test_a_search_finds_the_section_that_matches(knowledge_base):
    results = knowledge_base.search("Kettle Ridge receiving shortages tolerance", KETTLE, limit=1)

    assert results[0].source == "Kettle Ridge Coffee: handling rules > Receiving shortages"
    assert "2% or less" in results[0].text


def test_a_brand_run_never_sees_another_brands_rules(knowledge_base):
    # Even searching with Switchgrass's exact words, a Kettle Ridge run gets none of them
    results = knowledge_base.search(TENT_RULE, KETTLE, limit=29)

    assert SWITCHGRASS_RULES not in documents_in(results)
    assert BARKWELL_RULES not in documents_in(results)
    assert KETTLE_RULES in documents_in(results)


def test_a_brand_run_also_sees_the_3pls_procedures(knowledge_base):
    results = knowledge_base.search("confirm the count recount", SWITCHGRASS, limit=29)

    assert "Receiving shortages and overages" in documents_in(results)


def test_a_3pl_wide_run_sees_every_brand_of_its_own_3pl(knowledge_base):
    results = knowledge_base.search(TENT_RULE, RunScope(catalog.THREEPL_ID), limit=1)

    assert results[0].source == "Switchgrass Outdoor: handling rules > Storage"


def test_another_3pls_documents_are_never_returned(knowledge_base, warehouse_conn, embedder):
    add_document(
        warehouse_conn,
        Document("other-3pl", None, "procedure", "Other 3PL procedure", f"## Tents\n{TENT_RULE}"),
        embedder,
    )

    results = knowledge_base.search(TENT_RULE, RunScope(catalog.THREEPL_ID), limit=50)

    assert "Other 3PL procedure" not in documents_in(results)


def test_vectors_from_a_different_model_are_ignored(knowledge_base, agent_conn):
    class OtherModel(type(knowledge_base.embedder)):
        name = "some-other-model"

    results = KnowledgeBase(agent_conn, OtherModel()).search(TENT_RULE, KETTLE)

    assert results == []


def test_the_retriever_is_locked_to_its_scope(knowledge_base):
    retrieve = knowledge_base.retriever(KETTLE, limit=29)

    assert SWITCHGRASS_RULES not in documents_in(retrieve(TENT_RULE))


def test_agent_user_can_read_but_not_change_the_knowledge_base(knowledge_base, agent_conn):
    assert agent_conn.execute("SELECT count(*) FROM knowledge.chunks").fetchone()[0] == 49
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        agent_conn.execute("DELETE FROM knowledge.chunks")


def test_agent_role_cannot_write_even_outside_read_only_mode(knowledge_base, agent_conn):
    # The second lock: without the read-only session, the role itself has no write permission
    agent_conn.execute("SET default_transaction_read_only = off")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        agent_conn.execute("DELETE FROM knowledge.chunks")
