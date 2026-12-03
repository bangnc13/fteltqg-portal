import os
import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.auth import create_access_token

router = APIRouter(prefix="/api/v1", tags=["Hub & Auth"])

ZALO_PHU_WEBHOOK_URL = os.getenv("ZALO_PHU_WEBHOOK_URL", "")
ZALO_PHU_TOKEN = os.getenv("ZALO_PHU_TOKEN", "")


class LoginPayload(BaseModel):
    username: str
    password: str


class ChatPayload(BaseModel):
    message: str
    tab: str = "csat"


@router.post("/auth/login")
async def login(payload: LoginPayload):
    valid_user = os.getenv("EXPORT_USER", "admin")
    valid_pass = os.getenv("EXPORT_PASS", "")
    if valid_pass and payload.username == valid_user and payload.password == valid_pass:
        token = create_access_token(username=payload.username, role="exporter")
        return {"status": "success", "access_token": token, "username": payload.username}
    raise HTTPException(status_code=401, detail="Sai tài khoản hoặc mật khẩu")


@router.post("/hub/chat")
async def hub_chat(payload: ChatPayload):
    text = payload.message.strip()
    if not text:
        return {"reply": "Vui lòng nhập nội dung cần gửi."}
    if not ZALO_PHU_WEBHOOK_URL:
        return {"reply": f"Đã nhận lệnh tại tab [{payload.tab}]: \"{text}\"."}

    headers = {"Content-Type": "application/json"}
    if ZALO_PHU_TOKEN:
        headers["Authorization"] = f"Bearer {ZALO_PHU_TOKEN}"
        headers["x-bot-token"] = ZALO_PHU_TOKEN

    async with httpx.AsyncClient(timeout=15.0) as client:
        res = await client.post(
            ZALO_PHU_WEBHOOK_URL,
            headers=headers,
            json={
                "source": "fteltqg-portal-hub",
                "channel": "zalo-phu",
                "tab": payload.tab,
                "message": text,
            },
        )
    if res.status_code < 200 or res.status_code >= 300:
        return {"reply": f"[ZALO BOT HTTP {res.status_code}] {res.text}"}

    try:
        data = res.json()
        reply = data.get("reply") or data.get("message") or data.get("text") or data.get("data") or res.text
    except Exception:
        reply = res.text or "Đã gửi tới Zalo phú."
    return {"reply": reply}
