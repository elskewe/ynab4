"""YNAB 4 category assignments and monthly carryover."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from ynab4._records import active_records, entity_id, name


class SpecialCategory(StrEnum):
    """Transaction groups that YNAB does not list as spending categories."""

    CURRENT_INCOME = "Income for this month"
    DEFERRED_INCOME = "Income for next month"
    TRANSFER = "Transfer"
    OFF_BUDGET = "Off-budget"
    UNCATEGORIZED = "Uncategorized"


# Income uses the IDs stored by YNAB. The other filters describe entries without a category ID.
SPECIAL_CATEGORY_IDS = {
    SpecialCategory.CURRENT_INCOME: "Category/__ImmediateIncome__",
    SpecialCategory.DEFERRED_INCOME: "Category/__DeferredIncome__",
    SpecialCategory.TRANSFER: "ynab4:transfer",
    SpecialCategory.OFF_BUDGET: "ynab4:off-budget",
    SpecialCategory.UNCATEGORIZED: "ynab4:uncategorized",
}
SPECIAL_CATEGORIES = {key: label for label, key in SPECIAL_CATEGORY_IDS.items()}


@dataclass(frozen=True)
class CategoryInfo:
    category: str
    category_id: str | None = None
    master_category: str | None = None


@dataclass(frozen=True)
class CategoryBudget:
    category: str
    budgeted: Decimal
    activity: Decimal
    available: Decimal
    category_id: str | None = None
    master_category: str | None = None


@dataclass(frozen=True)
class Assignment:
    budgeted: Decimal = Decimal(0)
    carry_overspending: bool = False


@dataclass(frozen=True)
class Category:
    id: str
    name: str
    assignments: dict[date, Assignment]
    master_category: str | None = None

    def monthly_budget(self, month: date, activity: dict[date, Decimal]) -> CategoryBudget:
        """Apply carryover from earlier months with assignments or activity."""
        carry = Decimal(0)
        for start in sorted(self.assignments.keys() | activity.keys()):
            if start >= month:
                break
            assignment = self.assignments.get(start, Assignment())
            carry += assignment.budgeted + activity.get(start, Decimal(0))
            if not assignment.carry_overspending:
                carry = max(carry, Decimal(0))

        budgeted = self.assignments.get(month, Assignment()).budgeted
        spent = activity.get(month, Decimal(0))
        return CategoryBudget(
            self.name, budgeted, spent, carry + budgeted + spent,
            category_id=self.id, master_category=self.master_category,
        )


def read_categories(snapshot: dict) -> dict[str, Category]:
    categories = {}
    for master in active_records(snapshot, "masterCategories", optional=True):
        if master.get("type", "OUTFLOW") != "OUTFLOW" or not master.get("subCategories"):
            continue
        for record in active_records(master, "subCategories"):
            category_id = entity_id(record, "category")
            categories[category_id] = Category(
                category_id, name(record, "name"), {}, master_category=master.get("name")
            )

    for month in active_records(snapshot, "monthlyBudgets", optional=True):
        try:
            start = date.fromisoformat(month["month"]).replace(day=1)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Invalid YNAB budget month.") from exc
        for line in active_records(month, "monthlySubCategoryBudgets", optional=True):
            category_id = line.get("categoryId")
            if not isinstance(category_id, str) or not category_id:
                raise ValueError("Invalid YNAB budget category ID.")
            category = categories.get(category_id)
            if category is None:
                continue
            amount = line.get("budgeted", 0)
            if not isinstance(amount, (int, Decimal)) or isinstance(amount, bool):
                raise ValueError("Invalid YNAB budgeted amount.")
            category.assignments[start] = Assignment(
                budgeted=Decimal(amount),
                carry_overspending=line.get("overspendingHandling") == "Confined",
            )
    return categories
