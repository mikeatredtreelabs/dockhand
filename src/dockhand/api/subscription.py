"""Pretend billing for a 3PL's admins (Phase 5 step 5, decision 0024): the plan, this
month's usage, monthly invoices, and choosing next month's plan. No payment is taken. The
arithmetic is in sales/billing.py."""

from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from dockhand.accounts.admin import AdminError
from dockhand.accounts.store import User
from dockhand.api.admin import admin_desk
from dockhand.api.auth import requires
from dockhand.api.settings import Settings, get_settings
from dockhand.sales import billing

router = APIRouter(prefix="/api/admin/billing")

Admin = Annotated[User, Depends(requires("manage_tenant"))]
SettingsDep = Annotated[Settings, Depends(get_settings)]


class PlanOut(BaseModel):
    id: str
    name: str
    price_cents: int
    included_exceptions: int
    overage_cents: int


class InvoiceOut(BaseModel):
    month: date
    plan: str
    warehouses: int
    handled: int
    included: int
    base_cents: int
    extra_exceptions: int
    extra_cents: int
    total_cents: int
    so_far: bool


class BillingOut(BaseModel):
    plans: list[PlanOut]
    current_plan: str
    warehouses: int
    next_month: date
    next_plan: str
    invoices: list[InvoiceOut]


class ChoosePlan(BaseModel):
    plan_id: str


def today() -> date:
    return datetime.now(UTC).date()


def _out(found: billing.Billing) -> BillingOut:
    return BillingOut(
        plans=[PlanOut(**vars(p)) for p in found.plans],
        current_plan=found.current.id,
        warehouses=found.warehouses,
        next_month=found.next_month,
        next_plan=found.next_plan.id,
        invoices=[InvoiceOut(**{**vars(i), "plan": i.plan.name}) for i in found.invoices],
    )


@router.get("")
def get_billing(admin: Admin, settings: SettingsDep) -> BillingOut | None:
    """The 3PL's billing, or null if it has no subscription."""
    with admin_desk(settings, admin) as conn:
        try:
            return _out(billing.load(conn, admin, today()))
        except LookupError:
            return None


@router.post("/plan")
def choose_plan(body: ChoosePlan, admin: Admin, settings: SettingsDep) -> BillingOut:
    with admin_desk(settings, admin) as conn:
        try:
            return _out(billing.choose_plan(conn, admin, body.plan_id, today()))
        except LookupError:
            raise HTTPException(status_code=404, detail="No subscription.") from None
        except AdminError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
