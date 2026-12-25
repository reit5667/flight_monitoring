-- Весь бот, мини-приложение и подписки работают в рублях, а routes.currency по умолчанию был USD:
-- мониторинг писал в историю доллары, и подписка в рублях сравнивалась с ними напрямую.
ALTER TABLE routes ALTER COLUMN currency SET DEFAULT 'RUB';

-- max_price был задан в старой валюте и пока нигде не используется — сбрасываем, а не выдумываем курс.
UPDATE routes SET currency = 'RUB', max_price = NULL WHERE currency <> 'RUB';

-- Окно дат, на которое подписался пользователь. NULL = весь маршрут (старые подписки).
ALTER TABLE subscriptions ADD COLUMN IF NOT EXISTS date_from DATE;
ALTER TABLE subscriptions ADD COLUMN IF NOT EXISTS date_to   DATE;

-- Маршруты, созданные через бота, не получали маппинг, и планировщик их пропускал.
-- NHA → CXR — тот же ремап, что _IATA_REMAP в bot/airports.py.
INSERT INTO source_route_mappings (route_id, source, source_origin, source_destination, enabled)
SELECT route_id, 'aviasales',
       CASE origin      WHEN 'NHA' THEN 'CXR' ELSE origin      END,
       CASE destination WHEN 'NHA' THEN 'CXR' ELSE destination END,
       true
FROM routes r
WHERE NOT EXISTS (SELECT 1 FROM source_route_mappings m WHERE m.route_id = r.route_id);
