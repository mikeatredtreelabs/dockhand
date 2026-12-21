"""The software factory page's data (decision 0040): GET /api/factory, no sign-in.

It shows the factory at work: spec issues and pull requests on a board, what each factory
agent is doing, and the week's totals, all read from the public GitHub repository. Nothing
here touches Dockhand's database, and nothing a visitor sends reaches GitHub: the repository
comes from the settings, and every visitor shares one snapshot rebuilt at most once a minute.
"""

import threading
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from dockhand.api.settings import Settings, get_settings
from dockhand.factory.github import GitHubError, GitHubReader
from dockhand.factory.snapshot import FactoryCache, Snapshot

router = APIRouter(prefix="/api")

UNAVAILABLE = "The factory's activity could not be read from GitHub right now."

# One cache per repository and token, kept for the life of the server process
_caches: dict[tuple[str, str | None], FactoryCache] = {}
_caches_lock = threading.Lock()


def get_factory(settings: Annotated[Settings, Depends(get_settings)]) -> FactoryCache:
    key = (settings.factory_repo, settings.github_read_token)
    with _caches_lock:
        if key not in _caches:
            _caches[key] = FactoryCache(
                lambda: GitHubReader(settings.factory_repo, settings.github_read_token)
            )
        return _caches[key]


@router.get("/factory")
def factory(cache: Annotated[FactoryCache, Depends(get_factory)]) -> Snapshot:
    try:
        return cache.snapshot()
    except GitHubError:
        raise HTTPException(status_code=503, detail=UNAVAILABLE) from None
