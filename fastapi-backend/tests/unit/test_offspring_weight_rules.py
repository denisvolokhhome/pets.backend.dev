"""Pure rules of the litter weight log: units and change since the previous weighing."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.services import offspring_weight_rules as rules

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def _p(id, offspring, weight, unit="g", day=0, created=None):
    return rules.WeightPoint(id=id, offspring_id=offspring, weight=Decimal(str(weight)), unit=unit,
                             measured_at=T0 + timedelta(days=day), created_at=created)


def test_unit_conversion():
    assert rules.to_grams(Decimal("1.2"), "kg") == Decimal("1200.0")
    assert round(float(rules.to_grams(Decimal("1"), "lb")), 3) == 453.592
    assert round(float(rules.to_grams(Decimal("16"), "oz")), 3) == 453.592


def test_first_entry_has_no_delta():
    c = rules.change(_p(1, "a", 350), None)
    assert c.weight_grams == 350.0
    assert c.delta is None and c.delta_grams is None and c.delta_percent is None and c.previous_entry_id is None


def test_gain_and_loss_against_previous_of_same_offspring():
    points = [_p(1, "a", 400, day=0), _p(2, "b", 380, day=0), _p(3, "a", 450, day=1), _p(4, "b", 361, day=1)]
    ch = rules.changes(points)
    assert ch[3].delta_grams == 50.0 and ch[3].delta_percent == 12.5 and ch[3].previous_entry_id == 1
    assert ch[4].delta_grams == -19.0 and ch[4].delta_percent == -5.0
    assert ch[1].delta is None and ch[2].delta is None


def test_previous_found_by_time_not_by_input_order():
    ch = rules.changes([_p(3, "a", 500, day=2), _p(1, "a", 400, day=0), _p(2, "a", 450, day=1)])
    assert ch[2].previous_entry_id == 1 and ch[3].previous_entry_id == 2


def test_mixed_units_compare_in_grams_delta_in_entry_unit():
    ch = rules.changes([_p(1, "a", 900, "g", day=0), _p(2, "a", "1.08", "kg", day=1)])
    assert ch[2].delta_grams == 180.0
    assert ch[2].delta == 0.18
    assert ch[2].delta_percent == 20.0


def test_same_instant_uses_created_at():
    early, late = T0, T0 + timedelta(seconds=5)
    ch = rules.changes([_p(2, "a", 410, created=late), _p(1, "a", 400, created=early)])
    assert ch[2].previous_entry_id == 1 and ch[2].delta_grams == 10.0


def test_full_tie_is_ordered_by_id():
    same = T0
    a = rules.changes([_p("b", "x", 420, created=same), _p("a", "x", 400, created=same)])
    assert a["b"].previous_entry_id == "a" and a["a"].previous_entry_id is None
