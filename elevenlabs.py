"""elevenlabs.py: reading ElevenLabs' requests and answering in their (OpenAI) format."""
import json
import re

from fastapi.responses import StreamingResponse


def get_conversation_id(messages):
    """ElevenLabs fills {{system__conversation_id}} in the system prompt (the first message)."""
    match = re.search(r"Conversation id: (\S+)", messages[0]["content"])
    return match.group(1) if match else "no-id"


def last_user_message(messages):
    """Go through ElevenLabs' messages from the end and return the newest one from the caller."""
    for message in reversed(messages):
        if message["role"] == "user":
            return message["content"]
    return ""


def stream_answer(answer):
    """Send the answer back to ElevenLabs as SSE, in OpenAI's chunk format."""
    def stream():
        piece = {"choices": [{"delta": {"content": answer}}]}
        yield "data: " + json.dumps(piece) + "\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")