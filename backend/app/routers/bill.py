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

router = APIRouter(prefix="/api/v1/bill", tags=["Bill"])

SPREADSHEET_ID = os.getenv("BILL_SPREADSHEET_ID", "1qldvdQQTjCMQhBUd6JGtMRVYT_fDu-v-rDxRhdzND2U")
TARGET_GID = int(os.getenv("BILL_GID", "1286532864"))
GOOGLE_CREDS_FILE = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "credentials/service-account.json")
CACHE_TTL_SECONDS = int(os.getenv("BILL_CACHE_TTL", "300"))
_CACHE = {"ts": 0.0, "payload": None}


def _load_bill_payload(force_refresh: bool = False) -> dict:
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
        return {"rows": [], "syncedAt": "", "fromCache": False}

    values = sh.get_all_values()
    if len(values) < 2:
        return {"rows": [], "syncedAt": "", "fromCache": False}

    rows = [[str(cell or "") for cell in row[:24]] for row in values[:500]]
    payload = {
        "rows": rows,
        "syncedAt": datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%H:%M"),
        "fromCache": False,
    }
    _CACHE["ts"] = now
    _CACHE["payload"] = payload
    return payload


@router.get("")
async def get_bill_data(refresh: bool = Query(False)):
    try:
        return _load_bill_payload(force_refresh=refresh)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Lỗi tải dữ liệu Bill: {e}")


@router.get("/export")
async def export_bill_excel(dept: str = Query("ALL"), _user=Depends(require_auth)):
    payload = _load_bill_payload(force_refresh=False)
    raw_rows = payload.get("rows") or []
    if len(raw_rows) < 2:
        raise HTTPException(status_code=404, detail="Không có dữ liệu Bill để xuất")

    headers = [
        "Phòng / Bộ phận", "Nhân sự / Phòng", "CN30", "Tập tại nhà", "RECARE",
        "Tổng", "CN30 ĐÃ THU", "Tỷ lệ trả sau", "Số TTOL", "Tỷ lệ TTOL",
        "TỒN CN 30", "Đã TT tại nhà", "Dịch chuyển (Nhà)", "Tỷ lệ DC (Nhà)",
        "TTOL T8 chuyển về", "Tập chia mới", "Đã TT (Chia mới)",
        "Dịch chuyển (Mới)", "Tỷ lệ DC (Mới)", "Trả trước đã thu",
        "Tỷ lệ trả trước", "Số bill cần thu"
    ]
    records = []
    current_dept = "Khác"
    in_summary = False
    for idx, row in enumerate(raw_rows, start=1):
        if len(row) < 22:
            continue
        col_a = str(row[0] or "").replace("\r", " ").replace("\n", " ").strip()
        col_b = str(row[1] or "").replace("\r", " ").replace("\n", " ").strip()
        if not col_a and not col_b or "tổng phòng kt" in col_b.lower():
            continue
        text_a = "".join(col_a.lower().split())
        if "bảngtổnghợp" in text_a or (idx >= 135 and "kd1 thành phố" in col_b.lower()):
            in_summary = True
        if not in_summary:
            if 115 <= idx <= 118:
                current_dept = "BO"
            elif 124 <= idx <= 133:
                current_dept = "DVKH"
            elif col_a:
                current_dept = col_a
        if any(k in col_a.lower() for k in ("phòng kd", "bảng tổng hợp")) or any(k in col_b.lower() for k in ("nhân sự", "tổ đa nhiệm")) or not col_b:
            continue
        if not in_summary:
            if current_dept == "BO" and not (115 <= idx <= 118):
                continue
            if current_dept == "DVKH" and not (124 <= idx <= 133):
                continue
        phong = "Bảng tổng hợp" if in_summary else current_dept
        if dept != "ALL" and phong != dept:
            continue
        vals = [phong, col_b] + [str(row[c] or "") for c in range(2, 22)]
        records.append(dict(zip(headers, vals)))

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(records, columns=headers).to_excel(writer, index=False, sheet_name="BaoCao_Bill_TQG")
    buf.seek(0)
    filename = f"BaoCao_Bill_TQG_{datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).strftime('%Y-%m-%d')}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="{filename}"'})
