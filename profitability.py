"""CSV validation, contribution accounting, and scenario calculations."""

import csv
from dataclasses import dataclass
from io import TextIOBase
from itertools import product

import numpy as np
import pandas as pd

GROSS = "Gross_Sales_INR"
NET = "Net_Sales_INR"
DELIVERY = "Delivery_Cost_INR"
HANDLING = "Return_Handling_Cost_INR"
REPORTED = "Contribution_Profit_INR"
REQUIRED = ("Units", GROSS, NET, "Unit_Cost_INR", DELIVERY, HANDLING, "Returned")
SEGMENTS = {
    "Category": "Category", "Campaign": "Campaign", "City": "City",
    "Product": "Product", "Sales_Channel": "Sales channel",
}


class DataError(ValueError):
    """An upload error safe to show without including data values."""


def read_orders(source: TextIOBase) -> tuple[pd.DataFrame, list[str]]:
    """Read and validate one row per order, retaining only supported fields."""
    try:
        reader = csv.reader(source, strict=True)
        headers = [name.strip().lstrip("\ufeff").strip() for name in next(reader, [])]
        if not headers or len(set(headers)) != len(headers) or "" in headers:
            raise DataError("Use a CSV with a single header row and unique, nonempty column names.")
        missing = set(REQUIRED).difference(headers)
        if missing:
            raise DataError("Missing required columns: " + ", ".join(sorted(missing)))
        supported = set(REQUIRED) | set(SEGMENTS) | {
            "Order_ID", "Order_Date", "Customer_Rating", "Actual_Delivery_Hours",
            "Promised_Delivery_Hours", "Return_Reason", REPORTED, "Discount_Pct", "List_Price_INR",
        }
        columns = [(i, name) for i, name in enumerate(headers) if name in supported]
        records = []
        for row in reader:
            if not row or all(not value.strip() for value in row):
                continue
            if len(row) != len(headers):
                raise DataError(f"CSV record ending on line {reader.line_num:,} has the wrong number of fields.")
            records.append([row[i].strip() for i, _ in columns])
    except (UnicodeError, csv.Error):
        raise DataError("The file could not be read as a UTF-8, comma-separated CSV.") from None

    frame = pd.DataFrame(records, columns=[name for _, name in columns])
    del records
    if frame.empty:
        raise DataError("The CSV has headers but no order rows.")

    notes = []
    for name in (*REQUIRED[:-1], REPORTED, "Discount_Pct", "List_Price_INR",
                 "Customer_Rating", "Actual_Delivery_Hours", "Promised_Delivery_Hours"):
        if name not in frame:
            continue
        raw = frame[name]
        numeric = pd.to_numeric(raw, errors="coerce")
        valid = np.isfinite(numeric)
        if name in REQUIRED:
            valid &= numeric.ge(0)
        if name == "Units":
            valid &= numeric.gt(0) & numeric.mod(1).eq(0)
        if name == "Customer_Rating":
            valid &= numeric.between(1, 5)
        if name.endswith("Delivery_Hours"):
            valid &= numeric.ge(0)
        if name in REQUIRED and not valid.all():
            raise DataError(f"{name} has {(~valid).sum():,} missing or invalid values. Check the required numeric fields.")
        invalid = (~valid & raw.ne("")).sum()
        if invalid:
            notes.append(f"{name} has {invalid:,} invalid optional values treated as missing.")
        frame[name] = numeric.where(valid)

    returns = frame["Returned"].str.lower().map({
        "yes": True, "no": False, "true": True, "false": False, "1": True, "0": False,
    })
    if returns.isna().any():
        raise DataError("Returned must be Yes/No, True/False, or 1/0 on every row.")
    frame["Returned"] = returns.astype(bool)

    if "Order_ID" in frame:
        ids = frame["Order_ID"]
        if ids.eq("").any() or ids.duplicated().any():
            raise DataError("Order_ID must be present and unique on every row when supplied. Use one row per order.")
        frame = frame.drop(columns="Order_ID")

    if frame[NET].gt(frame[GROSS]).any():
        raise DataError("Net_Sales_INR exceeds Gross_Sales_INR on some orders. Net sales must be after discounts and before refunds.")

    if "Order_Date" in frame:
        frame["Order_Date"] = pd.to_datetime(frame["Order_Date"], format="ISO8601", errors="coerce", utc=True).dt.tz_localize(None)
        count = frame["Order_Date"].isna().sum()
        if count:
            notes.append(f"{count:,} orders lack a valid ISO date. Date filters exclude those orders.")

    for name in SEGMENTS.keys() & frame.columns:
        frame[name] = frame[name].replace("", "(Unspecified)")
    if "Return_Reason" in frame:
        frame["Return_Reason"] = frame["Return_Reason"].replace("", pd.NA)

    frame["Discount"] = frame[GROSS] - frame[NET]
    frame["Refund"] = frame[NET].where(frame["Returned"], 0)
    frame["Revenue"] = frame[NET] - frame["Refund"]
    frame["Product cost"] = frame["Units"] * frame["Unit_Cost_INR"]
    frame["Profit"] = frame["Revenue"] - frame["Product cost"] - frame[DELIVERY] - frame[HANDLING]
    if not np.isfinite(frame[["Discount", "Refund", "Revenue", "Product cost", "Profit"]]).all().all():
        raise DataError("Financial values are too large to calculate safely.")
    if REPORTED in frame:
        reported = frame[REPORTED].notna()
        mismatch = ((frame[REPORTED] - frame["Profit"]).abs().gt(0.010001) & reported).sum()
        missing = (~reported).sum()
        notes.append(f"Reported contribution audited to ₹0.01 per order. Differences: {mismatch:,} of {reported.sum():,} checked; {missing:,} unavailable. KPIs use reconciled contribution.")
    if "Discount_Pct" in frame:
        expected = frame[GROSS] * (1 - frame["Discount_Pct"] / 100)
        mismatch = (expected - frame[NET]).abs().gt(0.010001).sum()
        if mismatch:
            notes.append(f"Displayed discount percentages do not reconstruct net sales within ₹0.01 on {mismatch:,} orders. The ledger uses the observed gross-to-net difference.")
    if "List_Price_INR" in frame:
        mismatch = (frame["Units"] * frame["List_Price_INR"] - frame[GROSS]).abs().gt(0.010001).sum()
        if mismatch:
            notes.append(f"Units × list price differs from recorded gross sales on {mismatch:,} orders. The ledger uses recorded gross sales.")
    if "Customer_Rating" in frame:
        missing = frame["Customer_Rating"].isna().sum()
        if missing:
            notes.append(f"{missing:,} orders have no usable rating. Satisfaction uses available ratings only.")
    if {"Actual_Delivery_Hours", "Promised_Delivery_Hours"} <= set(frame):
        actual, promised = frame["Actual_Delivery_Hours"], frame["Promised_Delivery_Hours"]
        frame["On time"] = actual.le(promised).astype(float).where(actual.notna() & promised.notna())
    return frame, notes


@dataclass(frozen=True)
class Levers:
    discount: float = 0
    returns: float = 0
    delivery: float = 0
    product: float = 0


LEVERS = {
    "discount": "Recover discount value",
    "returns": "Prevent observed returns",
    "delivery": "Reduce delivery cost",
    "product": "Reduce product cost",
}


@dataclass(frozen=True)
class Results:
    orders: int
    gross: float
    discounts: float
    refunds: float
    revenue: float
    product: float
    delivery: float
    handling: float
    returned_orders: float

    @property
    def booked(self):
        return self.revenue + self.refunds

    @property
    def profit(self):
        return self.revenue - self.product - self.delivery - self.handling

    @property
    def margin(self):
        return self.profit / self.revenue if self.revenue > 0 else None

    @property
    def return_rate(self):
        return self.returned_orders / self.orders if self.orders else None


@dataclass(frozen=True)
class Portfolio:
    orders: int
    gross: float
    discounts: float
    kept_net: float
    kept_discount: float
    returned_net: float
    returned_discount: float
    product_cost: float
    delivery_cost: float
    kept_handling: float
    returned_handling: float
    returned_orders: int

    @classmethod
    def from_orders(cls, orders):
        returned = orders.loc[orders["Returned"]]
        kept = orders.loc[~orders["Returned"]]
        return cls(
            len(orders), float(orders[GROSS].sum()), float(orders["Discount"].sum()),
            float(kept[NET].sum()), float(kept["Discount"].sum()),
            float(returned[NET].sum()), float(returned["Discount"].sum()),
            float(orders["Product cost"].sum()), float(orders[DELIVERY].sum()),
            float(kept[HANDLING].sum()), float(returned[HANDLING].sum()), len(returned),
        )

    def evaluate(self, levers=Levers()):
        if any(not 0 <= getattr(levers, field) <= 1 for field in LEVERS):
            raise ValueError("Every intervention must be between 0% and 100%.")
        potential_refund = self.returned_net + self.returned_discount * levers.discount
        kept_revenue = self.kept_net + self.kept_discount * levers.discount
        return Results(
            self.orders, self.gross, self.discounts * (1 - levers.discount),
            potential_refund * (1 - levers.returns), kept_revenue + potential_refund * levers.returns,
            self.product_cost * (1 - levers.product),
            self.delivery_cost * (1 - levers.delivery),
            self.kept_handling + self.returned_handling * (1 - levers.returns),
            self.returned_orders * (1 - levers.returns),
        )


def seek_goal(portfolio, bounds, target, *, margin=False):
    """Certify feasibility at box corners and scale feasible plans toward baseline."""
    if not np.isfinite(target):
        raise ValueError("Enter a finite target.")
    portfolio.evaluate(bounds)
    limits = [getattr(bounds, field) for field in LEVERS]

    def score(result):
        value = result.margin if margin else result.profit
        return value if value is not None else -np.inf

    def meets(result):
        return score(result) >= target

    corners = [Levers(*values) for values in product(*[(0, limit) for limit in limits])]
    evaluated = [(plan, portfolio.evaluate(plan)) for plan in corners]
    best = max(score(result) for _, result in evaluated)
    if meets(portfolio.evaluate()):
        return Levers(), best

    candidates = []
    for corner, result in evaluated:
        if not meets(result):
            continue
        low, high = 0.0, 1.0
        for _ in range(45):
            middle = (low + high) / 2
            plan = Levers(*(getattr(corner, field) * middle for field in LEVERS))
            if meets(portfolio.evaluate(plan)):
                high = middle
            else:
                low = middle
        candidates.append(Levers(*(getattr(corner, field) * high for field in LEVERS)))
    return min(candidates, key=lambda plan: sum(getattr(plan, field) for field in LEVERS), default=None), best
