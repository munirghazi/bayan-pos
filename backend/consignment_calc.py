"""Release 2j — what the shop owes a consignment supplier, per sale line and per return.

Two pricing models per consigned lot (chosen at intake, default from the consignor):

* percent — the supplier gets (100 - commission)% of the RETAIL PRICE BEFORE VAT.
            The shop's commission is the rest. VAT on the retail price is the shop's
            output VAT and never part of the split.
* fixed   — the supplier gets `supplier_price` per unit (before the supplier's VAT),
            whatever the item sold for. The shop's margin = retail net - supplier price.

If the supplier is VAT-registered it charges 15% VAT on its amount (recoverable input
VAT for the shop, against the supplier's tax invoice); otherwise nothing is added.
The supplier's VAT status is snapshotted on every ledger row, so a later change of
status never rewrites past dues.

All money is Decimal, rounded half-up to the halala.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

SUPPLIER_VAT_RATE = Decimal("15")
PERCENT, FIXED = "percent", "fixed"
MODELS = {PERCENT: "نسبة من سعر البيع قبل الضريبة", FIXED: "سعر ثابت للمورّد"}


def d(v) -> Decimal:
    return v if isinstance(v, Decimal) else Decimal(str(v if v is not None else 0))


def q2(v) -> Decimal:
    return d(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def supplier_unit_net(pricing_model: str, unit_price_gross, commission_percent, supplier_price,
                      vat_rate=15) -> Decimal:
    """Expected supplier amount for ONE unit (before supplier VAT) — used for previews."""
    if pricing_model == FIXED:
        return q2(supplier_price)
    net = d(unit_price_gross) / (1 + d(vat_rate) / 100) if vat_rate else d(unit_price_gross)
    return q2(net * (100 - d(commission_percent)) / 100)


def due_for_sale(*, pricing_model: str, commission_percent, supplier_price, qty,
                 line_total, line_vat, supplier_vat_registered: bool) -> dict:
    """Supplier due for one invoice line of a consigned lot."""
    gross = q2(line_total)
    net = q2(d(line_total) - d(line_vat))
    if pricing_model == FIXED:
        sup_net = q2(d(supplier_price) * d(qty))
    else:
        sup_net = q2(net * (100 - d(commission_percent)) / 100)
    sup_vat = q2(sup_net * SUPPLIER_VAT_RATE / 100) if supplier_vat_registered else Decimal("0.00")
    return {"qty": d(qty), "retail_gross": gross, "retail_net": net, "supplier_net": sup_net,
            "supplier_vat": sup_vat, "amount": q2(sup_net + sup_vat),
            "shop_margin": q2(net - sup_net), "vat_registered": bool(supplier_vat_registered)}


def reversal(accrual: dict, already_reversed: dict, qty) -> dict:
    """Negative due for `qty` units returned by the customer, pro rata to the original
    accrual. The last return of a line reverses exactly what is left (no halala drift).

    accrual / already_reversed: {qty, retail_gross, retail_net, supplier_net, supplier_vat}
    (already_reversed holds positive totals of earlier reversals of the same accrual).
    """
    total_q = d(accrual["qty"])
    left_q = total_q - d(already_reversed.get("qty", 0))
    qty = d(qty)
    if qty > left_q:
        raise ValueError("returned quantity exceeds what is left on the sale line")
    out = {"qty": -qty}
    for k in ("retail_gross", "retail_net", "supplier_net", "supplier_vat"):
        left = d(accrual[k]) - d(already_reversed.get(k, 0))
        out[k] = -(left if qty == left_q else q2(d(accrual[k]) * qty / total_q))
    out["amount"] = q2(out["supplier_net"] + out["supplier_vat"])
    return out
