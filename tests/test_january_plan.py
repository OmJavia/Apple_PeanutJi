"""The numbers in Om's brief, checked against his real file. If one fails, the file and the brief differ."""
import pytest

import config as c
import loader

pytestmark = pytest.mark.skipif(not c.PLAN_FILE.exists(), reason="data/january_plan.xlsx is not here yet")


@pytest.fixture(scope="module")
def visits():
    return loader.read_plan(c.PLAN_FILE)["visits"]


def salesman(visits, new):
    return visits[(visits["who"] == "Salesman") & (visits["is_new"] == new)]


def test_new_visits_and_follow_ups(visits):
    assert (len(salesman(visits, True)), len(salesman(visits, False))) == (84, 16)


@pytest.mark.parametrize("brand, lead, offered", [(c.APPLE, 62, 84), (c.PEANUTJI, 22, 73)])
def test_lead_and_offered(visits, brand, lead, offered):
    new = salesman(visits, True)
    assert ((new["lead"] == brand).sum(), new["offered"].map(lambda o: brand in o).sum()) == (lead, offered)


def test_weekly_visits(visits):
    s = visits[visits["who"] == "Salesman"]
    assert [int((s["week"] == w).sum()) for w in (1, 2, 3, 4)] == [32, 24, 24, 20]


def test_om_list(visits):
    assert (visits["who"] == "Om").sum() == 24


def test_nothing_else_differs():
    assert loader.read_plan(c.PLAN_FILE)["problems"] == []
