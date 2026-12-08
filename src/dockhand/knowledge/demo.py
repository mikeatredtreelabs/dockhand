"""The demo 3PL's knowledge base: invented procedures and brand rules.

The text of each document is a Markdown file in the demo/ folder. The brand rules expand
on the short handling rules in the warehouse catalog and agree with them.
"""

from pathlib import Path

from dockhand.knowledge.store import Document
from dockhand.warehouse import catalog

DEMO_FOLDER = Path(__file__).with_name("demo")

# (file, brand or None for a 3PL procedure)
DEMO_FILES = (
    ("receiving-shortages.md", None),
    ("damaged-goods.md", None),
    ("cycle-counts.md", None),
    ("order-exceptions.md", None),
    ("brand-communication.md", None),
    ("billing-disputes.md", None),
    ("kettle-ridge.md", "kettle-ridge"),
    ("switchgrass.md", "switchgrass"),
    ("barkwell.md", "barkwell"),
)


def demo_documents() -> list[Document]:
    documents = []
    for file_name, brand_id in DEMO_FILES:
        body = (DEMO_FOLDER / file_name).read_text(encoding="utf-8")
        title = body.splitlines()[0].removeprefix("# ").strip()
        kind = "procedure" if brand_id is None else "brand_rules"
        documents.append(Document(catalog.THREEPL_ID, brand_id, kind, title, body))
    return documents
