"""Search flow of the bot with stubbed Telegram and Google Flights. No DB, no network."""
import asyncio
from datetime import date, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from telegram import Update
from telegram.error import BadRequest

from bot import bot

DAY = date.today() + timedelta(days=20)
COUNTRY = {"origins": ["SGN", "HAN"], "destinations": ["SVO", "DME"]}


def _offer(price: int) -> dict:
    return {
        "price": price,
        "total_duration": 600,
        "flights": [{
            "airline": "VN",
            "departure_airport": {"id": "HAN", "time": f"{DAY} 10:00"},
            "arrival_airport": {"id": "SVO", "time": f"{DAY} 20:00"},
        }],
    }


def _query(data: str) -> MagicMock:
    return MagicMock(data=data, answer=AsyncMock(), edit_message_text=AsyncMock())


async def _pick_last_day(user_data: dict, fetch) -> str:
    """Choose the closing date in the calendar and return the final message."""
    query = _query(f"cd:1:SGN:SVO:1:t:{DAY}:{DAY.year}:{DAY.month}:{DAY.day}")
    with patch("bot.bot.fetch_serpapi_flights", new=fetch):
        with patch("bot.bot._fetch_flights", new=AsyncMock(return_value=[])):
            await bot.cb_cal_day(MagicMock(callback_query=query), MagicMock(user_data=user_data))
    return query.edit_message_text.call_args.args[0]


async def test_country_search_shows_the_cheapest_pair():
    async def fetch(origin, destination, *args, **kwargs):
        return [_offer(7000 if (origin, destination) == ("HAN", "DME") else 9000)]

    text = await _pick_last_day({"country_search": dict(COUNTRY)}, fetch)
    assert "HAN → DME" in text
    assert "7,000" in text


async def test_single_route_falls_back_to_google_flights():
    assert "9,000" in await _pick_last_day({}, AsyncMock(return_value=[_offer(9000)]))


async def test_slow_or_broken_pairs_do_not_block_the_result(monkeypatch):
    monkeypatch.setattr(bot, "_COUNTRY_SEARCH_TIMEOUT_SEC", 0.05)

    async def fetch(origin, destination, *args, **kwargs):
        if origin == "SGN":
            await asyncio.sleep(5)
        if destination == "DME":
            raise RuntimeError("boom")
        return [_offer(8000)]

    assert "HAN → SVO" in await _pick_last_day({"country_search": dict(COUNTRY)}, fetch)


async def test_all_pairs_timing_out_still_answers(monkeypatch):
    monkeypatch.setattr(bot, "_COUNTRY_SEARCH_TIMEOUT_SEC", 0.05)

    async def fetch(*args, **kwargs):
        await asyncio.sleep(5)

    assert "ничего не найдено" in await _pick_last_day({"country_search": dict(COUNTRY)}, fetch)


async def test_choosing_another_route_drops_unfinished_country_search():
    user_data = {"country_search": dict(COUNTRY)}
    query = _query(f"route:1:HAN:KUL:{DAY}:{DAY}:1")
    await bot.cb_route(MagicMock(callback_query=query), MagicMock(user_data=user_data))
    assert "country_search" not in user_data


def test_both_calendars_have_the_same_header_and_day_labels():
    year, month = DAY.year + 1, 7
    start = str(date(year, month, 1))
    departure = bot._build_calendar(year, month, "f", "1", "HAN", "KUL", "1").inline_keyboard
    arrival = bot._build_calendar(year, month, "t", "1", "HAN", "KUL", "1", start).inline_keyboard
    assert [[b.text for b in row] for row in departure[:-1]] == [[b.text for b in row] for row in arrival[:-1]]


@pytest.mark.parametrize("error, replies", [
    (RuntimeError("boom"), 1),
    (BadRequest("Message is not modified"), 0),
])
async def test_user_is_told_about_unexpected_errors(error, replies):
    context = MagicMock(error=error)
    context.bot.send_message = AsyncMock()
    await bot.on_error(MagicMock(spec=Update), context)
    assert context.bot.send_message.await_count == replies
