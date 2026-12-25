from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class Route(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    route_id: int | None = None
    origin: str
    destination: str
    date_from: date
    date_to: date
    max_price: Decimal | None = None
    currency: str = "RUB"
    priority: int = 100
    search_interval: int = 60
    enabled: bool = True
    notes: str | None = None

    def search_months(self, today: date) -> list[date]:
        """First days of every month in the date window that has not passed yet."""
        month = max(self.date_from, today).replace(day=1)
        months = []
        while month <= self.date_to and self.date_to >= today:
            months.append(month)
            month = date(month.year + month.month // 12, month.month % 12 + 1, 1)
        return months


class SourceMapping(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    route_id: int
    source: str
    source_origin: str
    source_destination: str
    enabled: bool = True
