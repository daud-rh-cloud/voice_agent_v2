"""menu.py: reads both databases and builds the menu JSON for the AI."""
import json
import re
from db import connect_to_database


def load_menu_and_data(restaurant,role,phone ):
    """Read <restaurant>_static, then <restaurant>_dynamic, and build the menu dict."""

    # The name becomes part of a database name, so only allow a-z and 0-9.
    if not re.fullmatch(r"[a-z0-9]{1,20}", restaurant):
        raise ValueError("Restaurant name may only use a-z and 0-9")
   


    # ---- 1. Static database: every menu table, as stored -----------------
    conn = connect_to_database(restaurant + "_static")
    try:
        cur = conn.cursor(dictionary=True)                    # rows come back as {column: value}
        static = {}
        for table in ["dishes", "shared_items", "ingredients",
                      "dish_n_shared_items", "dish_n_ingredients", "shared_item_n_ingredients"]:
            cur.execute(f"SELECT * FROM {table} ORDER BY id")
            static[table] = cur.fetchall()
    finally:
        conn.close()                                          # always close, even after an error





    # ---- 2. Dynamic database: notes that haven't expired -----------------
    note_tables = ["about", "menu_notes", "faq", "other"]
    if role == "staff":
        note_tables.append("conversations")                   # customers never see other calls
    conn = connect_to_database(restaurant + "_dynamic")
    try:
        cur = conn.cursor(dictionary=True)
        notes = {}
        for table in note_tables:
            cur.execute(f"SELECT id, topic, note, valid_until FROM {table} "
                        "WHERE valid_until IS NULL OR valid_until > NOW() ORDER BY id")
            notes[table] = cur.fetchall()
 
        cur.execute("SELECT id, name, dish, amount, note, time FROM orders "     # this caller's orders, last hour
                    "WHERE phone = %s AND time > NOW() - INTERVAL 1 HOUR ORDER BY id", (phone,))
        orders = cur.fetchall()
    finally:
        conn.close()

    for row in orders:
        row["time"] = str(row["time"])                        # dates can't go into JSON as they are
    
   

    for rows in notes.values():                               # dates can't go into JSON as they are
        for row in rows:
            if row["valid_until"] is not None:
                row["valid_until"] = str(row["valid_until"])

    notes["orders"] = orders



    # ---- 3. Look up items by id, so links can find their names -----------
    shared_by_id = {row["id"]: row for row in static["shared_items"]}
    ingredient_by_id = {row["id"]: row for row in static["ingredients"]}






    # ---- 4. Dishes, each with its shared items and own ingredients -------
    dishes = []
    

    for dish in static["dishes"]:
        sauces = [] 
        for link in static["dish_n_shared_items"]:

            if link["dish_id"] == dish["id"]:
                item = shared_by_id[link["shared_item_id"]]
                sauces.append({
                    "shared_item_id": item["id"],
                    "name": item["name"],
                    "available": bool(item["available"]),     # from the item's own table
                    "removable": bool(link["removable"]),     # from the link table
                })

        own = []
        for link in static["dish_n_ingredients"]:
            if link["dish_id"] == dish["id"]:
                ingredient = ingredient_by_id[link["ingredient_id"]]
                own.append({
                    "ingredient_id": ingredient["id"],
                    "name": ingredient["name"],
                    "available": bool(ingredient["available"]),
                    "removable": bool(link["removable"]),
                })

        # The rule: a dish can't be ordered if it is switched off, or if a part
        # that can't be left out is finished.
        blocked_by = []
        if not dish["available"]:
            blocked_by.append(dish["name"])
        for part in sauces + own:
            if not part["available"] and not part["removable"]:
                blocked_by.append(part["name"])

        dishes.append({
            "id": dish["id"],
            "name": dish["name"],
            "category": dish["category"],
            "price": dish["price"],
            "available": bool(dish["available"]),
            "can_order": len(blocked_by) == 0,
            "blocked_by": blocked_by,
            "dish_n_shared_items": sauces,
            "dish_n_ingredients": own,
        })



    # ---- 5. Shared items, each with its ingredients ----------------------
    shared_items = []

    for item in static["shared_items"]:
        inside = []
        for link in static["shared_item_n_ingredients"]:
            if link["shared_item_id"] == item["id"]:
                ingredient = ingredient_by_id[link["ingredient_id"]]
                inside.append({
                    "ingredient_id": ingredient["id"],
                    "name": ingredient["name"],
                    "available": bool(ingredient["available"]),
                    "removable": bool(link["removable"]),
                })
        shared_items.append({
            "id": item["id"],
            "name": item["name"],
            "available": bool(item["available"]),
            "shared_item_n_ingredients": inside,
        })







    result = {"restaurant": restaurant, "dishes": dishes,
            "shared_items": shared_items, "notes": notes}



    return (json.dumps(result,ensure_ascii=False,separators=(",", ":")))