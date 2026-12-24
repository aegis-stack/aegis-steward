"""The ledger tool: income, spending and net, month by month.

Split from ``tools`` when it outgrew its line budget; it is the shape of
the money over time, and the rows are ``transactions``.
"""

from app.core.db import get_async_session
from app.core.tools import register_tool
from app.services.finance.domains.ledger.cash_flow import month_review
from app.services.finance.schemas import CashFlow
from app.services.finance.schemas.agent_tools import CashFlowFigures, LedgerMonths
from app.services.finance.utils import current_date

# What the monthly figures count, said with them (#294): two reviews a day
# apart reported September as $13,635 and as $1,372, with no scope given.
LEDGER_SCOPE = (
    "Money in and out of every account tracked, all spending (bills "
    "included); transfers between your own accounts and rows excluded "
    "from reports are left out. Income is what is filed as income; a "
    "refund nets against the category it is filed under; a credit filed "
    "as nothing is in neither and counted apart as unfiled."
)


def _figures(income: int, spend: int, net: int, unfiled: int) -> CashFlowFigures:
    """``ledger``'s figures by one set of names, for a whole month and part
    of one: she read 'spending_usd' off a part that said 'spending'
    (2026-12-23)."""
    return {
        "income_cents": income,
        "spend_cents": spend,
        "net_cents": net,
        "unfiled_cents": unfiled,
    }


def _so_far(flow: CashFlow) -> CashFlowFigures:
    return _figures(flow.income, flow.spending, flow.saved, flow.unfiled)


async def ledger(months: int = 12) -> LedgerMonths:
    """Cash flow by month from the transaction ledger: the SHAPE of
    spending. The rows are ``transactions`` (``since=`` alone is a window).

    Args:
        months: How many months back to include (1-24).

    Returns 'scope' (what is counted - say it when you report a figure),
    'months': a list, oldest first, of entries carrying 'month',
    'income_cents', 'spend_cents', 'net_cents' and 'unfiled_cents'
    (credits filed as nothing, in neither figure - name it when it is big
    enough to change the picture; the current month is only so far), and
    'month_to_date': 'through_day', and 'this_month' beside
    'last_month_same_days' (each the same four figures). Compare a
    part-finished month with 'last_month_same_days', never with last month's
    whole total.
    """
    span = max(1, min(int(months), 24))
    async with get_async_session() as session:
        rows, so_far = await month_review(
            session, owner_user_id=None, months=span, today=current_date()
        )
    return {
        "scope": LEDGER_SCOPE,
        "month_to_date": {
            "through_day": so_far.through_day,
            "this_month": _so_far(so_far.this_month),
            "last_month_same_days": _so_far(so_far.last_month_same_days),
        },
        "months": [
            {
                "month": row.month,
                **_figures(row.income, row.expense, row.net, row.unfiled),
            }
            for row in rows
        ],
    }


register_tool(
    "ledger",
    ledger,
    description="Cash flow by month: income, spending and net",
    effect="read",
    replace=True,
)
