from fastapi import FastAPI, Request
from elevenlabs import get_conversation_id, last_user_message, stream_answer
from db import find_restaurant
from menu_and_data import load_menu_and_data
from ai import ASK_and_Handle_AI_response
import json


app = FastAPI()
CALLS = {}  #Conv_id : [resturent : 
#                      role :                                   # conversation id -> restaurant, menu, chat
#                      staic_dyynamic_data :
#                      chat = [ ]
#                     ]


@app.post("/v1/chat/completions")
async def turn(request: Request):
    body = await request.json()

    conv_id = get_conversation_id(body["messages"])          # 1. which conversation
    user_text = last_user_message(body["messages"])          # 2. what the caller just said

    if conv_id not in CALLS:
        # ---- NEW conversation: load everything once, answer with a greeting ----
        nummer = "0711"    
        role = "staff"                                        # test number for now
        restaurant = find_restaurant(phone_number=nummer)
        Static_Dynamic_Data = load_menu_and_data(restaurant=restaurant, role=role )
        CALLS[conv_id] = {"restaurant": restaurant, "role" : role, "Static_Dynamic_Data": Static_Dynamic_Data, "chat": []}

        answer = f"Hejsan välkommen till {restaurant}!...hur kan jag hjälpa dig?"
        CALLS[conv_id]["chat"].append({"role": "user", "content": user_text})
        CALLS[conv_id]["chat"].append({"role": "assistant", "content": answer})

    else:
        # ---- EXISTING conversation: add the caller's line, ask the AI ----
        CALLS[conv_id]["chat"].append({"role": "user", "content": user_text})
        answer = await ASK_and_Handle_AI_response(CALLS[conv_id],role= CALLS[conv_id]["role"])   # adds its reply to the chat itself

        print (json.dumps(CALLS[conv_id],indent=2))
    return stream_answer(answer)                              # 3. back to ElevenLabs