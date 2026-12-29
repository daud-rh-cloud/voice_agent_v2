"""ai.py: everything that talks to Claude."""
import json
import anthropic
from db import send_sql, save_order
import os 
from dotenv import load_dotenv

load_dotenv(".env")

claude = anthropic.AsyncAnthropic(api_key=os.environ.get("AI_API_KEY"))            # reads ANTHROPIC_API_KEY from the environment

INSTRUCTIONS = open("instruction.md", encoding="utf-8").read()
DB_DESIGN = open("databaseDegine.md", encoding="utf-8").read()
VOICE_PROMT= open("voicepromt.md", encoding="utf-8").read()

# What Claude may ask Python to do. Only sent on staff calls.
CHANGE_TOOL = {
    "name": "change_database",
    "description": (
        "Run ONE SQL statement on this restaurant's database. "
        "Use it only when staff ask you to change something, or when you need to check data "
        "that is not in the menu JSON. "
        "Allowed: SELECT, INSERT, UPDATE, DELETE. Never change tables, only rows. "
        "database = 'static' for menu tables (dishes, shared_items, ingredients and their link tables), "
        "'dynamic' for note tables (about, menu_notes, faq, other). "
        "Find names in the menu JSON first, and use names in WHERE, e.g. WHERE name = 'Vitsås'. "
        "Before a change that affects more than one row, or deletes anything, tell staff what will "
        "change and wait for their yes. "
        "The result is the rows (for SELECT) or 'OK, N rows changed', or an error you can fix and retry."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "database": {"type": "string", "enum": ["static", "dynamic"],
                         "description": "static = menu tables, dynamic = note tables"},
            "sql": {"type": "string", "description": "One SQL statement, without a semicolon at the end"},
        },
        "required": ["database", "sql"],
    },
}
SUBMIT_ORDER_TOOL = {
    "name": "submit_order",
    "description": (
          "Only available after the call has ended. Use it only if the caller ordered food "
        "and said yes to it."
        "Use the exact dish names from the menu JSON. "
        "Don't send prices: the system takes them from the database."
         "If there is no order, don't use this tool. "
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "customer_name": {"type": "string"},
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "dish": {"type": "string"},
                        "quantity": {"type": "integer", "minimum": 1},
                        "without": {"type": "array", "items": {"type": "string"}},
                        "note": {"type": "string", "description": "Anything special for this dish  e.g. extra stark or allergi related notes"},
                    },
                    "required": ["dish", "quantity"],
                },
            },
        },
        "required": ["items"],
    },
}
WEB_SEARCH_TOOL = {
    "type": "web_search_20250305",
    "name": "web_search",
    "max_uses": 2,                      # limit searches per answer: each one costs time and money
}

# Send everything to Claude. Returns Claude's response.
async def ASK_AI_funtion(call, role,endcall,caller):
    request = {
        "model":"claude-sonnet-5-5",
        "max_tokens": 400,
        "system": [
        {"type": "text",
        "text": INSTRUCTIONS + VOICE_PROMT + DB_DESIGN,                 # same for every call,Cashed 1 Hour
        "cache_control": {"type": "ephemeral", "ttl": "1h"}},                          

        {"type": "text",
        "text": "MENU AND NOTES:\n" + call["Static_Dynamic_Data"],      # same per restaurant, 5min cashed 
        "cache_control": {"type": "ephemeral"}},                  
        ],
        "messages": call["chat"]                                        #conversations 
    }
    
    request["tools"] = [SUBMIT_ORDER_TOOL, WEB_SEARCH_TOOL]
    if role == "staff":
        request["tools"] = [CHANGE_TOOL, SUBMIT_ORDER_TOOL, WEB_SEARCH_TOOL]

    return await claude.messages.create(**request)

async def ASK_and_Handle_AI_response(call, role, endcall):
    for _ in range(5):                          # safety limit on tool rounds
        response = await ASK_AI_funtion(call, role, endcall=endcall)

        # Claude's reply -> ADD TO CALLS[chat] (as plain dicts)
        blocks = []
        for block in response.content:
            if block.type == "text":
                blocks.append({"type": "text", "text": block.text})
            elif block.type == "tool_use":
                blocks.append({"type": "tool_use", "id": block.id, "name": block.name, "input": block.input})
        call["chat"].append({"role": "assistant", "content": blocks})

        if response.stop_reason != "tool_use":  # text: done -> send to ElevenLabs
            return "".join(b["text"] for b in blocks if b["type"] == "text")

        results = []                            # tool use: run each SQL
        for b in blocks:
            if b["type"] == "tool_use":
                if b["name"] == "submit_order":
                    if endcall == "true":
                        outcome = save_order(call["restaurant"], b["input"],phone=caller)
                    else:
                        outcome = "Refused: orders are saved after the call ends"
                elif b["input"].get("database") not in ("static", "dynamic"):     # ← new, line 124
                                    outcome = "Refused: database must be static or dynamic"

                else:
                    database = call["restaurant"] + "_" + b["input"]["database"]   # e.g. roma_static
                    outcome = send_sql(database, b["input"].get("sql", ""))
                results.append({"type": "tool_result", "tool_use_id": b["id"],
                                "content": json.dumps(outcome, ensure_ascii=False, default=str)})
        call["chat"].append({"role": "user", "content": results})
        # loop: ask Claude again, now with the results

    return "Förlåt, vad sa du?"