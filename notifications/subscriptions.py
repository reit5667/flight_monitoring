"""
Проверка подписок пользователей и отправка алёртов при изменении цены.

Сравнивается лучшая цена в окне дат подписки: до запуска (previous) и после (current).
Отдельные рейсы не сравниваются: рейс, который всегда стоил дороже лучшего, — не подорожание.

Правила:
  - Подешевело: лучшая цена снизилась и стала ниже цены подписки
  - Подорожало: лучшая цена превысила цену подписки более чем на SPIKE_PCT (по умолчанию 25%)
"""
import logging
import os
from datetime import tzinfo
from decimal import Decimal

from db import get_conn
from models.flight import Flight
from notifications.telegram import send_notification

logger = logging.getLogger(__name__)

# subscriptions.alert_price всегда в рублях
SUBSCRIPTION_CURRENCY = "RUB"

_SPIKE_PCT = Decimal(os.getenv("SUBSCRIPTION_SPIKE_PCT", "0.25"))
_AVIASALES_BASE = "https://www.aviasales.ru/search"


def _aviasales_url(origin: str, dest: str, flight: Flight, tz: tzinfo | None) -> str:
    return f"{_AVIASALES_BASE}/{origin}{flight.departure_time.astimezone(tz):%d%m}{dest}1"


def _load_active_subscriptions(route_id: int) -> list[dict]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, chat_id, origin, dest, alert_price, date_from, date_to
                FROM subscriptions
                WHERE route_id = %s AND is_active = TRUE
                """,
                (route_id,),
            )
            rows = cur.fetchall()
    return [
        {"id": r[0], "chat_id": r[1], "origin": r[2], "dest": r[3],
         "alert_price": Decimal(str(r[4])), "date_from": r[5], "date_to": r[6]}
        for r in rows
    ]


def _best_flight(flights: list[Flight], sub: dict, tz: tzinfo | None) -> Flight | None:
    """Самый дешёвый рейс в валюте подписки, вылетающий в её окне дат."""
    date_from, date_to = sub["date_from"], sub["date_to"]
    candidates = []
    for flight in flights:
        if flight.currency != SUBSCRIPTION_CURRENCY:
            continue
        # Из БД время приходит в поясе сессии, а не вылета, поэтому приводим всё к одному поясу
        departure = flight.departure_time.astimezone(tz).date()
        if date_from and departure < date_from:
            continue
        if date_to and departure > date_to:
            continue
        candidates.append(flight)
    return min(candidates, key=lambda f: f.price, default=None)


async def check_subscriptions(previous: list[Flight], current: list[Flight], route_id: int) -> None:
    """Send alerts to subscribers if the best price dropped or spiked significantly."""
    if not previous or not current:
        return

    subs = _load_active_subscriptions(route_id)
    # Свежие рейсы несут местное время аэропорта вылета
    tz = current[0].departure_time.tzinfo

    for sub in subs:
        old_best = _best_flight(previous, sub, tz)
        new_best = _best_flight(current, sub, tz)
        if old_best is None or new_best is None:
            continue

        old_price, new_price, alert_price = old_best.price, new_best.price, sub["alert_price"]
        spike_limit = alert_price * (1 + _SPIKE_PCT)
        diff_pct = float(abs(new_price - alert_price) / alert_price * 100)
        label = f"{sub['origin']} → {sub['dest']}"

        if new_price < alert_price and new_price < old_price:
            kind = "drop"
            title = f"🔔 <b>{label} подешевело!</b>"
            detail = f"Ниже цены подписки на <b>{diff_pct:.0f}%</b>"
        elif new_price > spike_limit and old_price <= spike_limit:
            kind = "spike"
            title = f"⚠️ <b>{label} резко подорожало</b>"
            detail = f"Выше цены подписки на <b>{diff_pct:.0f}%</b>"
        else:
            continue

        change_pct = float((new_price - old_price) / old_price * 100)
        url = _aviasales_url(sub["origin"], sub["dest"], new_best, tz)
        msg = (
            f"{title}\n\n"
            f"Было: <b>{old_price:,.0f}₽</b> → Стало: <b>{new_price:,.0f}₽</b>  "
            f"({change_pct:+.0f}%)\n"
            f"{detail} (подписка: {alert_price:,.0f}₽)\n\n"
            f'<a href="{url}">Смотреть на Aviasales</a>'
        )
        if await send_notification(msg, chat_id=str(sub["chat_id"])):
            logger.info("subscription alert sent sub_id=%s route_id=%d (%s)", sub["id"], route_id, kind)
