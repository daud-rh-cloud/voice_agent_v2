"""db.py: everything that talks to MySQL."""
import os
from dotenv import load_dotenv 
import mysql.connector
import re



load_dotenv(".env")

def connect_to_database(database):
    # TODO before real use: move user and password to environment variables
    return mysql.connector.connect(
        host=os.environ.get("DB_HOST", "10.0.1.84"),
        user=os.environ.get("DB_USER"), 
        password=os.environ.get("DB_PASS"), 
        database=database,
        charset="utf8mb4",                                     # keeps å ä ö correct
        connection_timeout=5,
    )


def find_restaurant(phone_number):
    conn = connect_to_database("users")                        # the database with the restaurants table
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT restaurant,role FROM restaurants WHERE phone_number = %s",
                    (phone_number,))
        row = cur.fetchone()                                   # one row, or None
    finally:
        conn.close()
    if row is None:
        raise ValueError(f"No restaurant for number {phone_number}")
    return row["restaurant"], row["role"]



def normalize_phone(number):
    """'+46729347956' or '0729347956' -> '46729347956'. Same as in the portal."""
    digits = re.sub(r"\D", "", number or "")
    if digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("0"):
        digits = "46" + digits[1:]
    return digits


def is_staff(restaurant, caller):
    """True if the caller's number is the restaurant owner's main phone."""
    if not caller:
        return False                                           # hidden number: never staff
    conn = connect_to_database("users")
    try:
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM admins WHERE restaurant = %s AND mainphone = %s",
                    (restaurant, normalize_phone(caller)))
        return cur.fetchone() is not None
    finally:
        conn.close()


# Run one SQL statement. Returns what MySQL answered.
def send_sql(database, sql):
    words = sql.split()
    if not words or words[0].upper() not in ("SELECT", "INSERT", "UPDATE", "DELETE"):
        return "Refused: only SELECT, INSERT, UPDATE or DELETE are allowed"

    conn = connect_to_database(database)                       # e.g. "roma_static"
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(sql)
        if cur.with_rows:                                      # a SELECT: return the rows
            return cur.fetchall()
        conn.commit()                                          # a change: save it
        return f"OK, {cur.rowcount} rows changed"
    except mysql.connector.Error as e:
        conn.rollback()
        return f"Error: {e.msg}"
    finally:
        conn.close()




def save_order(restaurant, order,phone):
    conn = connect_to_database(restaurant + "_static")       # e.g. roma_static
    try:
        cur = conn.cursor(dictionary=True)
        lines = []
        total = 0
        for item in order["items"]:
            cur.execute("SELECT price, can_order FROM dish_status WHERE dish = %s", (item["dish"],))
            row = cur.fetchone()

            if row is None:
                return f"Error: no dish called {item['dish']}"
            
            if not row["can_order"]:
                return f"Error: {item['dish']} can't be ordered right now"
            
            quantity = item.get("quantity", 1)
            total += row["price"] * quantity
            line = f"{quantity}x {item['dish']}"

            if item.get("without"):
                line += " (utan " + ", ".join(item["without"]) + ")"

            lines.append(line)
            if item.get("note"):
                line += " - " + item["note"]

    finally:
        conn.close()

    conn = connect_to_database(restaurant + "_dynamic")      # e.g. roma_dynamic
    try:
        cur = conn.cursor()
        cur.execute("INSERT INTO orders (name, dish, amount, note, phone) VALUES (%s, %s, %s, %s, %s)",
                  (order.get("customer_name"), ", ".join(lines), total, order.get("note"), phone))
        conn.commit()
        return f"Saved: order {cur.lastrowid}, total {total} kr"
    finally:
        conn.close()