"""Test-side plan control: stand in for the Stripe webhooks.

Production code never writes org_billing outside the webhook handlers; tests
use this helper to put an org on a plan without a Stripe round-trip.
"""

from datetime import datetime

from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db import get_sessionmaker
from app.models import Organization, OrgBilling, PlanName


async def set_org_plan(
    org_id: str,
    plan: PlanName,
    *,
    status: str = "active",
    period_start: datetime | None = None,
    period_end: datetime | None = None,
) -> None:
    async with get_sessionmaker()() as session:
        await session.execute(
            pg_insert(Organization).values(id=org_id).on_conflict_do_nothing()
        )
        values = {
            "plan": plan,
            "status": status,
            "seats": 1,
            "current_period_start": period_start,
            "current_period_end": period_end,
        }
        statement = pg_insert(OrgBilling).values(org_id=org_id, **values)
        await session.execute(
            statement.on_conflict_do_update(index_elements=[OrgBilling.org_id], set_=values)
        )
        await session.commit()
