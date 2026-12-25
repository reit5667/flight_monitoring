from datetime import date

import pytest

from models.route import Route


@pytest.mark.parametrize("date_from, date_to, today, expected", [
    # window ahead, crossing the new year
    (date(2026, 11, 20), date(2027, 1, 5), date(2026, 6, 1), [(2026, 11), (2026, 12), (2027, 1)]),
    # past months are skipped
    (date(2026, 7, 1), date(2026, 9, 30), date(2026, 8, 15), [(2026, 8), (2026, 9)]),
    # last day still counts, the day after does not
    (date(2026, 7, 1), date(2026, 8, 15), date(2026, 8, 15), [(2026, 8)]),
    (date(2026, 7, 1), date(2026, 8, 15), date(2026, 8, 16), []),
])
def test_search_months(date_from, date_to, today, expected):
    route = Route(origin="HAN", destination="KUL", date_from=date_from, date_to=date_to)
    assert [(m.year, m.month) for m in route.search_months(today)] == expected
