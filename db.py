"""db.py: everything that talks to MySQL."""
import os
from dotenv import load_dotenv 
import mysql.connector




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
        cur.execute("SELECT restaurant FROM restaurants WHERE phone_number = %s",
                    (phone_number,))
        row = cur.fetchone()                                   # one row, or None
    finally:
        conn.close()
    if row is None:
        raise ValueError(f"No restaurant for number {phone_number}")
    return row["restaurant"]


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