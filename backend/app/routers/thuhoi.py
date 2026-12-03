import io
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import gspread
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from google.oauth2.service_account import Credentials
from app.auth import require_auth

router = APIRouter(prefix="/api/v1/thuhoi", tags=["ThuHoi"])

SPREADSHEET_ID = os.getenv("THUHOI_SPREADSHEET_ID", "1lob1PGKIB-pumI0HApwSCGFHgN3tuqrAG1vf1Natlrs")
TARGET_GID = int(os.getenv("THUHOI_GID", "0"))
GOOGLE_CREDS_FILE = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "credentials/service-account.json")
CACHE_TTL_SECONDS = int(os.getenv("THUHOI_CACHE_TTL", "300"))
_CACHE = {"ts": 0.0, "payload": None}


def _norm_header(s: str) -> str:
    nfd = unicodedata.normalize("NFD", str(s or ""))
    no_acc = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", "", no_acc.lower().replace("đ", "d"))


def _format_cell(val) -> str:
    if val is None:
        return ""
    if isinstance(val, datetime):
        return val.strftime("%d/%m/%Y %H:%M") if (val.hour or val.minute or val.second) else val.strftime("%d/%m/%Y")
    if isinstance(val, (int, float)) and 20000 < float(val) < 80000:
        dt = datetime(1899, 12, 30) + timedelta(days=float(val))
        frac = float(val) - int(float(val))
        if frac > 1e-6:
            hh, mm = divmod(int(round(frac * 24 * 60)), 60)
            return f"{dt.strftime('%d/%m/%Y')} {hh:02d}:{mm:02d}"
        return dt.strftime("%d/%m/%Y")
    return str(val).strip()


def _load_thuhoi_payload(force_refresh: bool = False) -> dict:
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
        return {"headers": [], "rows": [], "syncedAt": "", "fromCache": False}

    raw_vals = sh.get_all_values()
    if len(raw_vals) < 2:
        return {"headers": [], "rows": [], "syncedAt": "", "fromCache": False}

    headers = [str(h or "").strip() or f"Cột {i + 1}" for i, h in enumerate(raw_vals[0][:40])]
    hd_idx = next((i for i, h in enumerate(headers) if _norm_header(h) == "sohopdong"), 1)

    rows = []
    for row in raw_vals[1:]:
        r_slice = row[:40]
        if not str(r_slice[hd_idx] if hd_idx < len(r_slice) else "").strip():
            continue
        rows.append([_format_cell(c) for c in r_slice])

    payload = {
        "headers": headers,
        "rows": rows,
        "syncedAt": datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%H:%M:%S"),
        "fromCache": False,
    }
    _CACHE["ts"] = now
    _CACHE["payload"] = payload
    return payload


@router.get("")
async def get_thuhoi_data(refresh: bool = Query(False)):
    try:
        return _load_thuhoi_payload(force_refresh=refresh)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Lỗi tải dữ liệu Thu hồi: {e}")


@router.get("/export")
async def export_thuhoi_excel(_user=Depends(require_auth)):
    payload = _load_thuhoi_payload(force_refresh=False)
    headers = payload.get("headers") or []
    rows = payload.get("rows") or []
    if not rows:
        raise HTTPException(status_code=404, detail="Không có dữ liệu Thu hồi để xuất")
    cols = headers if headers else [f"Col_{i + 1}" for i in range(len(rows[0]))]
    records = [{cols[i]: (r[i] if i < len(r) else "") for i in range(len(cols))} for r in rows]
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(records).to_excel(writer, index=False, sheet_name="ThuHoi_ChiTiet")
    buf.seek(0)
    filename = f"Bao_cao_ti_le_thu_hoi_{datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).strftime('%Y-%m-%d')}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="{filename}"'})
