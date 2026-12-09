"""The price plans for the public website's Pricing page (Phase 5 step 6).

No sign-in. Read as the public request desk (dockhand_public), which may read the plans
table and add demo requests, nothing else. The prices are the same rows the Billing page
charges from, so the website can never show a price the product doesn't use.
"""

from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends

from dockhand.api.settings import Settings, get_settings
from dockhand.api.subscription import PlanOut
from dockhand.sales import billing

router = APIRouter(prefix="/api")


@router.get("/plans")
def list_plans(settings: Annotated[Settings, Depends(get_settings)]) -> list[PlanOut]:
    with psycopg.connect(settings.public_database_url, connect_timeout=5) as conn:
        return [PlanOut(**vars(plan)) for plan in billing.load_plans(conn)]
