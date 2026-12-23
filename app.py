from fastapi import FastAPI 
from fastapi import Request
from fastapi.responses import StreamingResponse 
from fastapi.responses import JSONResponse 
import json  
import re 
import os
import mysql.connector



#Connection ================== 

app = FastAPI()


#Funtionas
# ===========
def connect_to_database(database):
        return mysql.connector.connect(
            host=os.environ.get("DB_HOST", "10.0.1.84"),
            user= "daudaws",                                          # e.g. DB_USER_STAFF
            password= "222222",
            database=database,
            charset="utf8mb4",                                     # keeps å ä ö correct
            connection_timeout=5,                                 # a phone call can't wait long
        )

def last_user_message(messages):
    """Go through ElevenLabs' messages from the end and return the newest one from the caller."""
    for message in reversed(messages):
        if message["role"] == "user":
            return message["content"]
    return ""

def find_restaurant(phone_number):
    conn = connect_to_database("users")                     # the database with the restaurants table
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT restaurant FROM restaurants WHERE phone_number = %s",
                    (phone_number,))
        row = cur.fetchone()                               # one row, or None
    finally:
        conn.close()
    if row is None:
        raise ValueError(f"No restaurant for number {phone_number}")
    return row["restaurant"]


def load_menu_and_data(restaurant, role):
    """Read <restaurant>_static, then <restaurant>_dynamic, and build the menu dict."""

    # The name becomes part of a database name, so only allow a-z and 0-9.
    if not re.fullmatch(r"[a-z0-9]{1,20}", restaurant):
        raise ValueError("Restaurant name may only use a-z and 0-9")
    if role not in ("customer", "staff"):
        raise ValueError("role must be 'customer' or 'staff'")

    # ---- 1. Static database: every menu table, as stored -----------------
    conn = connect_to_database(restaurant + "_static", role)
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

    conn = connect_to_database(restaurant + "_dynamic", role)
    try:
        cur = conn.cursor(dictionary=True)
        notes = {}
        for table in note_tables:
            cur.execute(f"SELECT id, topic, note, valid_until FROM {table} "
                        "WHERE valid_until IS NULL OR valid_until > NOW() ORDER BY id")
            notes[table] = cur.fetchall()
    finally:
        conn.close()

    for rows in notes.values():                               # dates can't go into JSON as they are
        for row in rows:
            if row["valid_until"] is not None:
                row["valid_until"] = str(row["valid_until"])

    # ---- 3. Look up items by id, so links can find their names -----------
    shared_by_id = {row["id"]: row for row in static["shared_items"]}
    ingredient_by_id = {row["id"]: row for row in static["ingredients"]}

    # ---- 4. Shared items, each with its ingredients ----------------------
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

    # ---- 5. Dishes, each with its shared items and own ingredients -------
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

    result = {"restaurant": restaurant, "dishes": dishes,
            "shared_items": shared_items, "notes": notes}
    return (json.dumps(result,ensure_ascii=False))










CALLS = {}

@app.post("/v1/chat/completions")
async def turn(request : Request):


    body = await request.json()

    # 1. Conversation id, from the system prompt ElevenLabs filled in
    match = re.search(r"Conversation id: (\S+)", body["messages"][0]["content"])
    conv_id = match.group(1) if match else "no-id"

    # 2. What the caller just said
    user_text = last_user_message(body["messages"])

    if conv_id not in CALLS:
        # ---- NEW conversation: load everything once, answer with a greeting ----
        nummer = "0711"                                        # test number for now
        restaurant = find_restaurant(phone_number=nummer)
        static_n_Dynamic_Data = load_menu_and_data(restaurant=restaurant, role="customer")
        CALLS[conv_id] = {"restaurant": restaurant, "static_n_Dynamic_Data": static_n_Dynamic_Data, "chat": []}

        answer = f"Hej och välkommen till {restaurant}!"
        CALLS[conv_id]["chat"].append({"role": "user", "content": user_text})
        CALLS[conv_id]["chat"].append({"role": "assistant", "content": answer})

    else:
        # ---- EXISTING conversation: add the caller's line, ask the AI ----
        CALLS[conv_id]["chat"].append({"role": "user", "content": user_text})
        static_and_Dynamic_Data = CALLS[conv_id]["static_and_Dynamic_Data"]

        answer = ask_ai(menu_data, CALLS[conv_id]["chat"])
        CALLS[conv_id]["chat"].append({"role": "assistant", "content": answer})

    print(conv_id, CALLS[conv_id]["chat"])                     # see the chat grow

    # 3. Send the answer back to ElevenLabs as SSE
    def stream():
        piece = {"choices": [{"delta": {"content": answer}}]}
        yield "data: " + json.dumps(piece) + "\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")