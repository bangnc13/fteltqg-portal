import io
import os
import time
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

import gspread
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from google.oauth2.service_account import Credentials
from app.auth import require_auth

router = APIRouter(prefix="/api/v1/baotri", tags=["BaoTri"])

SPREADSHEET_ID = os.getenv("BAOTRI_SPREADSHEET_ID", "18C3qIdxpEZ2JonEC_8DORgvkCp-j9zwvR0e3vWFLvAU")
TARGET_GID = int(os.getenv("BAOTRI_GID", "1439063814"))
GOOGLE_CREDS_FILE = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "credentials/service-account.json")
CACHE_TTL_SECONDS = int(os.getenv("BAOTRI_CACHE_TTL", "300"))
_CACHE = {"ts": 0.0, "payload": None}


def _strip_accents(s: str) -> str:
    nfd = unicodedata.normalize("NFD", str(s or ""))
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn").lower().strip()


def _pick_worksheet(worksheets):
    for ws in worksheets:
        if int(ws.id) == TARGET_GID:
            return ws
    for ws in worksheets:
        if "ton bt" in _strip_accents(ws.title):
            return ws
    return worksheets[0] if worksheets else None


def _load_baotri_payload(force_refresh: bool = False) -> dict:
    now = time.monotonic()
    if not force_refresh and _CACHE["payload"] is not None and (now - _CACHE["ts"]) < CACHE_TTL_SECONDS:
        cached = dict(_CACHE["payload"])
        cached["fromCache"] = True
        return cached

    creds = Credentials.from_service_account_file(GOOGLE_CREDS_FILE, scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
    ss = gspread.authorize(creds).open_by_key(SPREADSHEET_ID)
    sh = _pick_worksheet(ss.worksheets())
    if not sh:
        return {"matrix": [], "syncedAt": "", "fromCache": False}

    values = sh.get_all_values()
    if len(values) < 2:
        return {"matrix": [], "syncedAt": "", "fromCache": False}

    matrix = [[str(cell or "") for cell in row[:42]] for row in values[:5000]]
    payload = {
        "matrix": matrix,
        "syncedAt": datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%H:%M:%S"),
        "fromCache": False,
    }
    _CACHE["ts"] = now
    _CACHE["payload"] = payload
    return payload


@router.get("")
async def get_baotri_data(refresh: bool = Query(False)):
    try:
        return _load_baotri_payload(force_refresh=refresh)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Lỗi tải dữ liệu Bảo trì: {e}")


@router.get("/export")
async def export_baotri_excel(_user=Depends(require_auth)):
    payload = _load_baotri_payload(force_refresh=False)
    matrix = payload.get("matrix") or []
    if len(matrix) <= 1:
        raise HTTPException(status_code=404, detail="Không có dữ liệu để xuất")
    headers = [str(c or "").strip() or f"Col_{i+1}" for i, c in enumerate(matrix[0])]
    rows = [{headers[i]: (r[i] if i < len(r) else "") for i in range(len(headers))} for r in matrix[1:]]
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(rows).to_excel(writer, index=False, sheet_name="Kiem_Soat_Ca_Ton")
    buf.seek(0)
    filename = f"Bao_Cao_Kiem_Soat_Ca_Ton_{datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).strftime('%Y-%m-%d')}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="{filename}"'})
