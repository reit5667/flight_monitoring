"""Bot route/subscription helpers against a real PostgreSQL (docker compose up, all migrations applied)."""
from datetime import date, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bot import bot
from db import get_conn
from planner.search_planner import _load_enabled_mappings, _load_route

ORIGIN, DEST = "NHA", "ZZZ"  # NHA is remapped to CXR for the sources; ZZZ is not a real airport
CHAT_ID = -1


def _query(sql: str, params=()):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else None


def _cleanup():
    route_ids = "(SELECT route_id FROM routes WHERE origin = %s AND destination = %s)"
    _query(f"DELETE FROM flights_history WHERE route_id IN {route_ids}", (ORIGIN, DEST))
    _query("DELETE FROM routes WHERE origin = %s AND destination = %s", (ORIGIN, DEST))


@pytest.fixture(autouse=True)
def clean_route():
    _cleanup()
    yield
    _cleanup()


def test_new_route_is_monitored_in_rubles():
    route_id = bot._ensure_route(ORIGIN, DEST)
    with get_conn() as conn:
        route = _load_route(conn, route_id)
        mappings = _load_enabled_mappings(conn, route_id)
    assert route.currency == "RUB"
    assert route.search_months(date.today())
    assert [(m.source, m.source_origin, m.source_destination) for m in mappings] == [("aviasales", "CXR", DEST)]


def test_expired_route_becomes_active_again():
    route_id = bot._ensure_route(ORIGIN, DEST)
    _query("UPDATE routes SET date_from = '2020-01-01', date_to = '2020-02-01' WHERE route_id = %s", (route_id,))
    assert bot._ensure_route(ORIGIN, DEST) == route_id
    assert _query("SELECT date_to FROM routes WHERE route_id = %s", (route_id,))[0][0] > date.today()


def test_subscription_keeps_dates_and_widens_route():
    start = date.today() + timedelta(days=400)
    end = start + timedelta(days=4)
    bot._save_subscription(CHAT_ID, ORIGIN, DEST, 12000, start, end)
    [row] = _query(
        "SELECT s.date_from, s.date_to, r.date_to FROM subscriptions s JOIN routes r USING (route_id) "
        "WHERE s.chat_id = %s AND s.is_active", (CHAT_ID,))
    assert row == (start, end, end)


@pytest.mark.parametrize("window", [None, (date(2027, 7, 24), date(2027, 7, 28))])
async def test_watch_button_round_trip(window):
    button = bot._result_keyboard("123456", ORIGIN, DEST, 123456.0, window=window).inline_keyboard[0][0]
    assert len(button.callback_data.encode()) <= 64  # Telegram limit

    query = MagicMock(data=button.callback_data, answer=AsyncMock(), edit_message_reply_markup=AsyncMock())
    query.from_user.id = CHAT_ID
    with patch("bot.bot._save_subscription") as save:
        await bot.cb_watch(MagicMock(callback_query=query), MagicMock())
    save.assert_called_once_with(CHAT_ID, ORIGIN, DEST, 123456.0, *(window or (None, None)))


async def test_route_with_collected_prices_can_be_deleted():
    route_id = bot._ensure_route(ORIGIN, DEST)
    _query(
        "INSERT INTO flights_history (route_id, provider, airline, origin, destination, departure_time, "
        "arrival_time, duration_minutes, price, currency, scraped_at) "
        "VALUES (%s, 'aviasales', 'AK', 'CXR', 'ZZZ', NOW(), NOW(), 60, 9000, 'RUB', NOW())", (route_id,))
    query = MagicMock(data=f"drc:{route_id}", answer=AsyncMock(), edit_message_text=AsyncMock())
    await bot.cb_del_route_confirm(MagicMock(callback_query=query), MagicMock(user_data={}))
    assert _query("SELECT 1 FROM routes WHERE route_id = %s", (route_id,)) == []


def test_price_history_ignores_dollar_rows():
    route_id = bot._ensure_route(ORIGIN, DEST)
    for price, currency in ((92, "USD"), (9000, "RUB")):
        _query(
            "INSERT INTO flights_history (route_id, provider, airline, origin, destination, departure_time, "
            "arrival_time, duration_minutes, price, currency, scraped_at) "
            "VALUES (%s, 'aviasales', 'AK', 'CXR', 'ZZZ', NOW(), NOW(), 60, %s, %s, NOW())",
            (route_id, price, currency))
    assert bot._load_price_history(route_id)["all_time_min"] == 9000
