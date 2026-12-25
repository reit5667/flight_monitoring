"""Subscription alerts: best price inside the subscribed dates, before vs after a run. No DB, no network."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest

from models.flight import Flight
from notifications.subscriptions import check_subscriptions

HANOI = timezone(timedelta(hours=7))


def _flight(price: int, day: int = 25, hour: int = 10, currency: str = "RUB", tz=HANOI) -> Flight:
    dep = datetime(2027, 7, day, hour, tzinfo=HANOI).astimezone(tz)
    return Flight(
        provider="aviasales", airline="AK", flight_number=f"AK{day}{hour}", origin="HAN", destination="KUL",
        departure_time=dep, arrival_time=dep, duration=200, stops=0, price=Decimal(price),
        currency=currency, scraped_at=dep, route_id=1,
    )


async def _alerts(previous, current, alert_price=10_000, date_from=None, date_to=None) -> list[str]:
    sub = {"id": 1, "chat_id": 42, "origin": "HAN", "dest": "KUL",
           "alert_price": Decimal(alert_price), "date_from": date_from, "date_to": date_to}
    with patch("notifications.subscriptions._load_active_subscriptions", return_value=[sub]):
        with patch("notifications.subscriptions.send_notification", new=AsyncMock(return_value=True)) as send:
            await check_subscriptions(previous, current, route_id=1)
    return [call.args[0] for call in send.call_args_list]


async def test_drop_below_subscription_price():
    [message] = await _alerts([_flight(10_000)], [_flight(8_000)])
    assert "подешевело" in message
    assert "HAN2507KUL1" in message


async def test_new_cheaper_flight_counts_as_drop():
    assert len(await _alerts([_flight(10_000)], [_flight(10_000), _flight(7_000, day=26)])) == 1


async def test_no_repeat_while_price_stays_low():
    assert await _alerts([_flight(8_000)], [_flight(8_000)]) == []


async def test_expensive_flight_change_is_not_a_spike():
    before = [_flight(10_000), _flight(30_000, day=26)]
    after = [_flight(10_000), _flight(31_000, day=26)]
    assert await _alerts(before, after) == []


async def test_spike_is_sent_once():
    [message] = await _alerts([_flight(10_000)], [_flight(13_000)])
    assert "подорожало" in message
    assert await _alerts([_flight(13_000)], [_flight(14_000)]) == []


async def test_dollar_prices_are_never_compared_with_rubles():
    assert await _alerts([_flight(120, currency="USD")], [_flight(92, currency="USD")]) == []
    assert await _alerts([_flight(120, currency="USD")], [_flight(9_000)]) == []


async def test_only_subscribed_dates_matter():
    window = dict(date_from=date(2027, 7, 24), date_to=date(2027, 7, 25))
    before = [_flight(10_000), _flight(9_000, day=28)]
    assert await _alerts(before, [_flight(10_000), _flight(5_000, day=28)], **window) == []


async def test_early_departure_uses_local_date():
    """02:00 on the 25th in Hanoi is still the 24th in UTC, which is how the DB returns it."""
    window = dict(date_from=date(2027, 7, 25), date_to=date(2027, 7, 25))
    before = [_flight(10_000, hour=2, tz=timezone.utc)]
    assert len(await _alerts(before, [_flight(8_000, hour=2)], **window)) == 1
