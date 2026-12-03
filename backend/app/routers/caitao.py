import io
import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import gspread
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from google.oauth2.service_account import Credentials
from app.auth import require_auth

router = APIRouter(prefix="/api/v1/caitao", tags=["CaiTaoHaTang"])

SPREADSHEET_ID = os.getenv("CAITAO_SPREADSHEET_ID", "1db6u0CLirAfsFHY0orxMKjvuXI5oQ0P8ABA-CDfdyXY")
TARGET_GID = int(os.getenv("CAITAO_GID", "0"))
GOOGLE_CREDS_FILE = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "credentials/service-account.json")
CACHE_TTL_SECONDS = int(os.getenv("CAITAO_CACHE_TTL", "45"))
_CACHE = {"ts": 0.0, "payload": None}


def _load_caitao_payload(force_refresh: bool = False) -> dict:
    now = time.monotonic()
    if not force_refresh and _CACHE["payload"] is not None and (now - _CACHE["ts"]) < CACHE_TTL_SECONDS:
        cached = dict(_CACHE["payload"])
        cached["fromCache"] = True
        return cached

    creds = Credentials.from_service_account_file(GOOGLE_CREDS_FILE, scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
    ss = gspread.authorize(creds).open_by_key(SPREADSHEET_ID)
    worksheets = ss.worksheets()
    sh = next((ws for ws in worksheets if int(ws.id) == TARGET_GID), worksheets[0] if worksheets else None)
    if not sh:
        return {"rows": [], "updatedAt": int(time.time() * 1000), "fromCache": False}

    values = sh.get_all_values()
    payload = {
        "rows": [[str(cell or "") for cell in row] for row in values],
        "updatedAt": int(time.time() * 1000),
        "fromCache": False,
    }
    _CACHE["ts"] = now
    _CACHE["payload"] = payload
    return payload


@router.get("")
async def get_caitao_data(refresh: bool = Query(False)):
    try:
        return _load_caitao_payload(force_refresh=refresh)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Lỗi tải dữ liệu Cải tạo hạ tầng: {e}")


@router.get("/export")
async def export_caitao_excel(_user=Depends(require_auth)):
    payload = _load_caitao_payload(force_refresh=False)
    rows = payload.get("rows") or []
    if len(rows) <= 1:
        raise HTTPException(status_code=404, detail="Không có dữ liệu để xuất")
    headers = [str(h or "").strip() or f"Col_{i+1}" for i, h in enumerate(rows[0])]
    records = [{headers[i]: (r[i] if i < len(r) else "") for i in range(len(headers))} for r in rows[1:] if any(str(c or "").strip() for c in r)]
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(records).to_excel(writer, index=False, sheet_name="Cai_Tao_Ha_Tang")
    buf.seek(0)
    filename = f"BaoCao_CaiTao_HaTang_TQG_{datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).strftime('%Y-%m-%d')}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="{filename}"'})
