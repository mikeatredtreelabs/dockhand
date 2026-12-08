"""Embeddings: turning text into numbers so similar meanings can be found (decision 0004).

An embedding model turns a piece of text into a list of numbers, a vector, such that texts
with similar meaning get similar vectors. "Fewer units arrived than the ASN said" and
"receiving shortage" share no words, but their vectors are close. The knowledge base stores
a vector for every chunk of every document, and retrieval finds the chunks whose vectors
are closest to the task's.

Like the model client, the rest of the code depends only on the small `Embedder`
interface, so the model can be swapped (for example to a hosted provider for the public
demo) by writing one new class. Tests use a simple fake that needs no download.
"""

from typing import Protocol


class Embedder(Protocol):
    """Anything that can turn text into vectors.

    name: identifies the model. It is stored with every vector, because vectors from
        different models cannot be compared with each other.
    dimensions: how many numbers are in each vector.
    """

    name: str
    dimensions: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Vectors for text being stored (the knowledge base's chunks)."""
        ...

    def embed_query(self, text: str) -> list[float]:
        """The vector for a search. Some models treat questions and passages differently."""
        ...


class FastEmbedEmbedder:
    """A small open-source embedding model, run on this machine with the fastembed library.

    BAAI/bge-small-en-v1.5: 384 numbers per text, MIT licence, fast on an ordinary CPU.
    The first use downloads the model (about 130 MB) into fastembed's cache folder; after
    that it works offline. Text never leaves the machine.
    """

    name = "BAAI/bge-small-en-v1.5"
    dimensions = 384

    def __init__(self) -> None:
        # Imported here, not at the top of the file, so code that never embeds (including
        # most tests) does not pay for loading the library
        from fastembed import TextEmbedding

        self._model = TextEmbedding(model_name=self.name)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        # passage_embed and query_embed add the small prefixes this model was trained with
        return [vector.tolist() for vector in self._model.passage_embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._model.query_embed([text]))).tolist()
