import io
import os
import re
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

router = APIRouter(prefix="/api/v1/csat", tags=["CSAT"])

SPREADSHEET_ID = os.getenv("CSAT_SPREADSHEET_ID", "11oCQuXRx9LBeoqP1bjPjlpuSzxQCao5D910IQLKoEwI")
GOOGLE_CREDS_FILE = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "credentials/service-account.json")
CACHE_TTL_SECONDS = int(os.getenv("CSAT_CACHE_TTL", "45"))
_CACHE = {"ts": 0.0, "payload": None}


def _normalize_key(s: str) -> str:
    s = unicodedata.normalize("NFD", str(s or ""))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = s.lower().replace("đ", "d")
    return re.sub(r"[^a-z0-9]", "", s)


def _find_sheet(sheets, target: str):
    wanted = _normalize_key(target)
    for sh in sheets:
        if _normalize_key(sh.title) == wanted:
            return sh
    for sh in sheets:
        if wanted and wanted in _normalize_key(sh.title):
            return sh
    return None


def _build_leader_map(data_sheet) -> dict:
    leader_map = {}
    if not data_sheet:
        return leader_map
    values = data_sheet.get_all_values()
    if len(values) < 2:
        return leader_map

    headers = [_normalize_key(h) for h in values[0]]
    staff_col, leader_col = -1, -1
    for c, h in enumerate(headers):
        if staff_col == -1 and any(k in h for k in ("nhanvien", "account", "user", "hoten", "tennv")) or (staff_col == -1 and h.startswith("nv")):
            staff_col = c
        if leader_col == -1 and (any(k in h for k in ("doitruong", "totruong", "tokt", "tokythuat", "team", "leader")) or h.startswith("to")):
            leader_col = c

    if staff_col == -1:
        staff_col = 0
    if leader_col == -1:
        leader_col = 1 if len(values[0]) > 1 else 0

    for row in values[1:]:
        staff_raw = (row[staff_col] if staff_col < len(row) else "").strip()
        leader_raw = (row[leader_col] if leader_col < len(row) else "").strip()
        if not staff_raw:
            continue
        norm_staff = _normalize_key(staff_raw)
        if norm_staff and leader_raw:
            leader_map[norm_staff] = leader_raw
        for part in re.split(r"[-–—•|/()]+", staff_raw):
            k = _normalize_key(part)
            if k and leader_raw and k not in leader_map:
                leader_map[k] = leader_raw
    return leader_map


def _resolve_leader(leader_map: dict, staff_name: str) -> str:
    full_key = _normalize_key(staff_name)
    if full_key and full_key in leader_map:
        return leader_map[full_key]
    for part in re.split(r"[-–—•|/()]+", str(staff_name or "")):
        k = _normalize_key(part)
        if k and k in leader_map:
            return leader_map[k]
    return "Chưa gán ĐT"


def _col_safe(row: list, idx: int) -> str:
    return str(row[idx] or "").strip() if 0 <= idx < len(row) else ""


def _parse_survey_rows(sheet, survey_type: str, spec: dict, leader_map: dict) -> list:
    if not sheet:
        return []
    values = sheet.get_all_values()
    if len(values) < 2:
        return []
    start_row = 1
    for r in range(min(5, len(values))):
        row_text = _normalize_key(" ".join(values[r]))
        if "diem" in row_text or "nhanvien" in row_text:
            start_row = r + 1
            break
    out = []
    for r in range(start_row, len(values)):
        row = values[r]
        if not row or all(not str(c or "").strip() for c in row):
            continue
        staff_name = _col_safe(row, spec["staff_col"])
        raw_date = _col_safe(row, spec["date_col"])
        raw_score = _col_safe(row, spec["score_col"])
        if not staff_name and not raw_date and not raw_score:
            continue
        out.append({
            "surveyType": survey_type,
            "staff": staff_name or "Chưa xác định NV",
            "leader": _resolve_leader(leader_map, staff_name),
            "rawDate": raw_date,
            "rawScore": raw_score,
            "contractId": _col_safe(row, 3) or _col_safe(row, 2) or f"HĐ-{r + 1}",
            "customerName": _col_safe(row, 5) or _col_safe(row, 4) or "Khách hàng",
            "note": _col_safe(row, len(row) - 1) or "—",
        })
    return out


def _load_csat_payload(force_refresh: bool = False) -> dict:
    now = time.monotonic()
    if not force_refresh and _CACHE["payload"] is not None and (now - _CACHE["ts"]) < CACHE_TTL_SECONDS:
        cached = dict(_CACHE["payload"])
        cached["fromCache"] = True
        return cached

    creds = Credentials.from_service_account_file(GOOGLE_CREDS_FILE, scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
    ss = gspread.authorize(creds).open_by_key(SPREADSHEET_ID)
    sheets = ss.worksheets()
    leader_map = _build_leader_map(_find_sheet(sheets, "DATA"))

    sheet_specs = [
        {"type": "CEM TK", "sheet": _find_sheet(sheets, "CEMTK"), "staff_col": 16, "score_col": 24, "date_col": 9},
        {"type": "CEM NC", "sheet": _find_sheet(sheets, "CEMNC"), "staff_col": 16, "score_col": 24, "date_col": 9},
        {"type": "CEM SWAP", "sheet": _find_sheet(sheets, "CEMSWAP"), "staff_col": 16, "score_col": 24, "date_col": 10},
        {"type": "CEM BT", "sheet": _find_sheet(sheets, "CEMBT"), "staff_col": 10, "score_col": 18, "date_col": 8},
    ]
    all_items = []
    for spec in sheet_specs:
        all_items.extend(_parse_survey_rows(spec["sheet"], spec["type"], spec, leader_map))

    payload = {
        "items": all_items,
        "syncedAt": datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%H:%M:%S"),
        "fromCache": False,
    }
    _CACHE["ts"] = now
    _CACHE["payload"] = payload
    return payload


@router.get("")
async def get_csat_report(refresh: bool = Query(False)):
    try:
        return _load_csat_payload(force_refresh=refresh)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Lỗi đọc dữ liệu CSAT: {e}")


@router.get("/export")
async def export_csat_excel(survey_type: str = Query("ALL"), _user=Depends(require_auth)):
    payload = _load_csat_payload(force_refresh=False)
    rows = []
    for it in payload.get("items", []):
        st_type = it.get("surveyType", "CEM BT")
        if survey_type != "ALL" and st_type != survey_type:
            continue
        rows.append({
            "STT": len(rows) + 1,
            "Chi Nhánh": "CHI NHÁNH TQG",
            "Thời Gian": it.get("rawDate", ""),
            "Số HĐ": it.get("contractId", ""),
            "Khách Hàng": it.get("customerName", ""),
            "Loại Khảo Sát": st_type,
            "Đội Trưởng": it.get("leader", ""),
            "Nhân Viên": it.get("staff", ""),
            "Điểm Đánh Giá": it.get("rawScore", ""),
            "Ghi Chú": it.get("note", ""),
        })
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(rows).to_excel(writer, index=False, sheet_name="BaoCao_CSAT")
    buf.seek(0)
    filename = f"BaoCao_CSAT_TQG_{datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).strftime('%Y-%m-%d')}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="{filename}"'})
