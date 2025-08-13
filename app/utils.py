import os
from twilio.rest import Client

def send_sms(to: str, message: str):
    sid = os.getenv("TWILIO_ACCOUNT_SID")
    token = os.getenv("TWILIO_AUTH_TOKEN")
    from_phone = os.getenv("TWILIO_FROM_NUMBER")
    if not (sid and token and from_phone):
        print(f"[SMS mock] to={to} msg={message}")
        return
    Client(sid, token).messages.create(to=to, from_=from_phone, body=message)

def safe_phone(s: str | None) -> str | None:
    if not s: 
        return None
    return "".join(ch for ch in s if ch.isdigit() or ch == "+")
