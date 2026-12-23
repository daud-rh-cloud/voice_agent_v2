"""Tests for menu_data.py. Needs schema.sql + seed_roma.sql loaded, and the
DB_* environment variables set. Run:  python3 -m pytest -q test_menu_data.py"""
import json
import os

import pytest

from menu_data import MenuDataError, can_order, get_login, load_menu, menu_to_json


def dish(menu, name):
    return next(d for d in menu["dishes"] if d["name"] == name)


def test_structure_uses_table_names():
    menu = load_menu("roma", "staff")
    kp = dish(menu, "Kebabpizza")
    assert {"id", "name", "price", "available", "can_order",
            "dish_n_shared_items", "dish_n_ingredients"} <= kp.keys()
    sauce = next(s for s in kp["dish_n_shared_items"] if s["name"] == "Vitsås")
    assert sauce == {"shared_item_id": 3, "name": "Vitsås", "available": True, "removable": True}
    vits = next(s for s in menu["shared_items"] if s["name"] == "Vitsås")
    assert {i["name"] for i in vits["shared_item_n_ingredients"]} == {"Gräddfil", "Majonnäs", "Vitlök"}


def test_finished_sauce_blocks_only_where_needed():
    menu = load_menu("roma", "customer")
    assert dish(menu, "Hamburgare bearnaise")["can_order"] is False
    assert dish(menu, "Hamburgare bearnaise")["blocked_by"] == ["Bearnaisesås"]
    assert dish(menu, "Hamburgare")["can_order"] is True


def test_rule_with_removable_part():
    d = {"name": "X", "available": True,
         "dish_n_shared_items": [{"name": "Sås", "available": False, "removable": True}],
         "dish_n_ingredients": []}
    assert can_order(d) == (True, [])
    d["dish_n_shared_items"][0]["removable"] = False
    assert can_order(d) == (False, ["Sås"])
    d["available"] = False
    assert can_order(d)[0] is False


def test_roles_and_expired_notes():
    customer = load_menu("roma", "customer")
    staff = load_menu("roma", "staff")
    assert "conversations" not in customer["notes"]
    assert "conversations" in staff["notes"]
    all_notes = json.dumps(customer["notes"], ensure_ascii=False)
    assert "Gammalt erbjudande" not in all_notes
    assert "Bearnaise slut" in all_notes


def test_json_is_valid_and_readable():
    text = menu_to_json(load_menu("roma", "staff"))
    assert json.loads(text)["restaurant"] == "roma"
    assert "Vitsås" in text and "\\u" not in text


@pytest.mark.parametrize("name", ["Roma", "roma; DROP DATABASE x", "", "a" * 21])
def test_bad_restaurant_names(name):
    with pytest.raises(MenuDataError):
        load_menu(name, "customer")


def test_bad_role():
    with pytest.raises(MenuDataError):
        load_menu("roma", "admin")


def test_unknown_restaurant():
    with pytest.raises(MenuDataError, match="Could not connect"):
        load_menu("nosuch", "customer")


def test_wrong_password():
    bad = get_login("customer")
    bad["password"] = "wrong-password"
    with pytest.raises(MenuDataError, match="Access denied"):
        load_menu("roma", "customer", bad)


def test_missing_env(monkeypatch):
    monkeypatch.delenv("DB_USER_STAFF", raising=False)
    with pytest.raises(MenuDataError, match="DB_USER_STAFF"):
        load_menu("roma", "staff")