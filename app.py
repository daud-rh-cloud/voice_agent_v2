"""app.py: phone calls through OpenAI GPT-Live over SIP.

 step by step:
  1. Caller dials the restaurant's AI number -> SIP provider -> OpenAI.
  2. OpenAI POSTs a webhook to /openai/webhook              (incoming_call)
  3. We find the restaurant from the called number, load its menu, and
     POST /accept to OpenAI with the voice, the instructions and the menu.
  4. GPT-Live talks with the caller directly. We attach a sideband WebSocket
     to follow the call, and answer when GPT-Live hands a question to us (sideband)
  5. The caller hangs up -> 'session.closed' -> we clean up.

Run:   fastapi dev app.py      (and ngrok http 8000 for a public URL)
.env:  OPENAI_API_KEY, OPENAI_WEBHOOK_SECRET, AI_API_KEY, DB_HOST, DB_USER, DB_PASS
"""
import asyncio
import json
import os
import re
import uuid

import httpx
import websockets
from dotenv import load_dotenv
from fastapi import FastAPI, Request, Response
from openai import OpenAI

load_dotenv(".env")                              # before the imports below read the environment

from ai import ASK_and_Handle_AI_response        # noqa: E402
from db import find_restaurant, is_staff         # noqa: E402
from menu_and_data import load_menu_and_data     # noqa: E402

app = FastAPI()

openai_client = OpenAI(api_key=os.environ["OPENAI_API_KEY"],
                       webhook_secret=os.environ["OPENAI_WEBHOOK_SECRET"])

LIVE_API = "https://api.openai.com/v1/live/sessions"
AUTH = {"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"}

LIVE_MODEL = "gpt-live-1.2"
LIVE_VOICE = "Yaz"          # check the exact name or id with the </> button in the Live playground

VOICE_PROMPT = open("voicepromt.md", encoding="utf-8").read()     # from the Live playground
INSTRUCTIONS = open("instruction.md", encoding="utf-8").read()     # who the AI is, rules, order flow
db_degine_openai = open("db_degine_openai.md", encoding="utf-8").read() 



CALLS = {}                    # session_id -> restaurant, role, menu, chat
SEEN_WEBHOOKS = set()         # webhook-id values already handled (OpenAI may deliver twice)


def number_from_sip_header(sip_headers, name):
    """Find a header like  To: <sip:+46101234567@...>  and return '+46101234567'."""
    for header in sip_headers:
        if header["name"].lower() == name.lower():
            match = re.search(r"sip:(\+?\d+)@", header["value"])
            return match.group(1) if match else None
    return None


def build_instructions(menu_json, role):
    return (
        INSTRUCTIONS
        + "\n\n# HOW YOU SOUND\n" + VOICE_PROMPT
        + "\n\n# HOW THE DATA WORKS\n" + db_degine_openai
        + "\n\n# THIS CALL\nYou are talking with: " + role
        + "\n\n# MENU AND NOTES (JSON)\n" + menu_json
    )

# ---------------------------------------------------------------------------
# Steps 2 and 3: a call is coming in. Accept it with our settings.
# ---------------------------------------------------------------------------
@app.post("/openai/webhook")
async def incoming_call(request: Request):
    raw = await request.body()                                   # the signature is checked on the RAW body
    try:
        openai_client.webhooks.unwrap(raw, request.headers)      # raises if it isn't really from OpenAI
    except Exception:
        return Response(status_code=400)

    webhook_id = request.headers.get("webhook-id")
    if webhook_id in SEEN_WEBHOOKS:                              # a repeated delivery: already handled
        return {"ok": True}
    SEEN_WEBHOOKS.add(webhook_id)

    event = json.loads(raw)
    if event.get("type") not in ("live.transport.incoming", "live.call.incoming"):
        return {"ok": True}                                      # another kind of event: nothing to do

    session_id = event["data"]["session_id"]
    called = number_from_sip_header(event["data"]["sip_headers"], "P-Called-Party-ID")
    print ("sip headers:", event["data"]["sip_headers"])
    caller = number_from_sip_header(event["data"]["sip_headers"], "From") 

    print("incoming call:", session_id, "to", called)

    async with httpx.AsyncClient(timeout=10) as http:
        try:
            restaurant  = find_restaurant(called)           #ROLE 

            role = "staff" if is_staff(restaurant, caller) else "customer"   # owner's own phone = staff
            
        except ValueError:                                       # unknown number: refuse the call
            await http.post(f"{LIVE_API}/{session_id}/reject", headers=AUTH, json={"status_code": 404})
            return {"ok": True}

        menu = load_menu_and_data(restaurant, role,phone=caller)

        reply = await http.post(f"{LIVE_API}/{session_id}/accept", headers=AUTH, json={
            "session": {
                "type": "live",
                "model": LIVE_MODEL,
                "instructions": build_instructions(menu,role=role),
                "audio": {"output": {"voice": LIVE_VOICE}},
                "delegation": {"type": "client"},                # hard questions come to our backend
            }
        })
        print("accept:", reply.status_code, reply.text)          # 200 with an empty body = success

    if reply.status_code == 200:
         CALLS[session_id] = {"restaurant": restaurant, "role": role,"phone": caller, 
                             "Static_Dynamic_Data": menu, "chat": [], "caller_said": "",
                             "transcript": "", "last_speaker": ""}
         asyncio.create_task(sideband(session_id))                # step 4 runs in the background

    return {"ok": True}                                          # answer the webhook



def add_to_transcript(call, who, text):
    if call["last_speaker"] != who:                  # new speaker: start a new line
        call["transcript"] += "\n" + who + ": "
        call["last_speaker"] = who
    call["transcript"] += text
    
# ---------------------------------------------------------------------------
# Steps 4 and 5: follow the call, answer handed-over questions, clean up at the end.
# ---------------------------------------------------------------------------
async def sideband(session_id):
    call = CALLS[session_id]
    url = f"wss://api.openai.com/v1/live/sessions/{session_id}/attach"

    try:
        async with websockets.connect(url, additional_headers=AUTH) as ws:
            async for raw in ws:
                event = json.loads(raw)
                kind = event.get("type")
                                
                if kind == "session.input_transcript.delta":         # customer
                    call["caller_said"] += event["delta"]
                    add_to_transcript(call, "Caller", event["delta"])     # ← input goes into transcript

                elif kind == "session.output_transcript.delta":      # GPT-Live
                    add_to_transcript(call, "Assistant", event["delta"])  # ← output goes into transcript
                                    
                elif kind == "session.delegation.created":       # GPT-Live asks our backend
                    question = call["caller_said"].strip() or "(the caller is waiting for an answer)"
                    call["caller_said"] = ""
                    call["chat"].append({"role": "user", "content": question})

                    answer = await ASK_and_Handle_AI_response(call, call["role"],endcall="false")  # Claude + database
                    print("backend answer:", answer)


                    await ws.send(json.dumps({
                        "type": "session.commentary.append",     # GPT-Live says this in its own words
                        "event_id": str(uuid.uuid4()),
                        "delegation_id": event["delegation"]["id"],
                        "content": answer,
                    }))
       #=====================================

                elif kind == "session.closed":                   # the call is over
                    print("call ended:", session_id)
                    break

                elif kind == "error":
                    print("live error:", event)
    except Exception as e:                                       # never let one call crash the server
        print("sideband stopped:", session_id, repr(e))
    
    finally:                                                    #End of the call --> claude SUBMIT ORDER
        try:
            call["chat"].append({"role": "user", "content":
                "The call has ended. Here is the whole call:\n" + call["transcript"]
                + "\n\nIf the caller ordered food and said yes, use submit_order. If not, reply NO_ORDER."})
            answer = await ASK_and_Handle_AI_response(call, call["role"], endcall="true")
            print("end of call:", answer)
        except Exception as e:
            print("order check failed:", session_id, repr(e))
        CALLS.pop(session_id, None)                              # forget the call





async def hang_up(session_id):
    """End a call from our side. Normally the caller hangs up."""
    async with httpx.AsyncClient(timeout=10) as http:
        await http.post(f"{LIVE_API}/{session_id}/hangup", headers=AUTH)


@app.get("/health")
def health():
    """Quick check that the server is up:  curl localhost:8000/health"""
    return {"ok": True, "active_calls": len(CALLS)}