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

router = APIRouter(prefix="/api/v1/nsld", tags=["NSLD"])

SPREADSHEET_ID = os.getenv("NSLD_SPREADSHEET_ID", "18C3qIdxpEZ2JonEC_8DORgvkCp-j9zwvR0e3vWFLvAU")
GOOGLE_CREDS_FILE = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "credentials/service-account.json")
CACHE_TTL_SECONDS = int(os.getenv("NSLD_CACHE_TTL", "300"))
_CACHE = {"ts": 0.0, "payload": None}


def _strip_accents(s: str) -> str:
    nfd = unicodedata.normalize("NFD", str(s or ""))
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn").lower().strip()


def _find_sheet(worksheets, names: list, gid):
    if names:
        for nm in names:
            wanted = _strip_accents(nm)
            for ws in worksheets:
                if _strip_accents(ws.title) == wanted:
                    return ws
    if gid is not None:
        for ws in worksheets:
            if int(ws.id) == int(gid):
                return ws
    return None


def _read_cols_fast(worksheets, names: list, gid, keep: list, errs: list, max_rows: int = 4000) -> list:
    sh = _find_sheet(worksheets, names, gid)
    if not sh:
        errs.append(f"Thiếu sheet {names[0] if names else gid}")
        return []
    vals = sh.get_all_values()[:max_rows]
    if len(vals) < 2:
        return []
    head = [str(h or "").strip() for h in vals[0][:30]]
    idx = [head.index(k) if k in head else -1 for k in keep]
    miss = [k for k, i in zip(keep, idx) if i < 0]
    if miss:
        errs.append(f"{sh.title} thiếu cột: {', '.join(miss)}")
        return []
    out = []
    for row in vals[1:]:
        if not str(row[idx[0]] if idx[0] < len(row) else "").strip():
            continue
        out.append({k: str(row[i] if i < len(row) else "").strip() for k, i in zip(keep, idx)})
    return out


def _read_raw_fast(worksheets, gid, errs: list, max_rows: int = 4000, max_cols: int = 11) -> list:
    sh = _find_sheet(worksheets, [], gid) or (worksheets[0] if worksheets else None)
    if not sh:
        errs.append(f"Thiếu tab gid={gid}")
        return []
    vals = sh.get_all_values()
    return [[str(c or "") for c in r[:max_cols]] for r in vals[:max_rows]] if len(vals) >= 2 else []


def _read_lich_fast(worksheets, names: list, errs: list, max_rows: int = 200) -> list:
    sh = _find_sheet(worksheets, names, None)
    if not sh:
        errs.append(f"Thiếu tab {names[0] if names else 'Lịch trực'}")
        return []
    vals = sh.get_all_values()[:max_rows]
    if len(vals) < 2 or len(vals[0]) < 10:
        return []

    def find_c(col_name: str, default_idx: int) -> int:
        wanted = col_name.strip().lower()
        for r in range(min(len(vals), 4)):
            for j, cell in enumerate(vals[r][:45]):
                if str(cell or "").strip().lower() == wanted:
                    return j
        return default_idx

    i_ma, i_ten, i_block, i_thang, i_nam, i_ngay = find_c("Mã nhân viên", 1), find_c("Tên", 2), find_c("Block", 4), find_c("Tháng", 7), find_c("Năm", 8), find_c("Ngày", -1)
    i_day1 = i_ngay if i_ngay >= 0 else i_nam + 1
    out = []
    for row in vals:
        r_slice = row[:45]
        ma = str(r_slice[i_ma] if i_ma < len(r_slice) else "").strip()
        if not re.match(r"^\d+$", ma):
            continue
        item = {
            "ma_nv": ma,
            "ten": str(r_slice[i_ten] if i_ten < len(r_slice) else "").strip(),
            "block": str(r_slice[i_block] if i_block < len(r_slice) else "").strip(),
            "thang": str(r_slice[i_thang] if i_thang < len(r_slice) else "").strip(),
            "nam": str(r_slice[i_nam] if i_nam < len(r_slice) else "").strip(),
        }
        for d in range(1, 32):
            pos = i_day1 + d - 1
            item[f"d{d}"] = str(r_slice[pos] if 0 <= pos < len(r_slice) else "").strip()
        out.append(item)
    return out


def _load_nsld_payload(force_refresh: bool = False) -> dict:
    now = time.monotonic()
    if not force_refresh and _CACHE["payload"] is not None and (now - _CACHE["ts"]) < CACHE_TTL_SECONDS:
        cached = dict(_CACHE["payload"])
        cached["fromCache"] = True
        return cached

    creds = Credentials.from_service_account_file(GOOGLE_CREDS_FILE, scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
    ss = gspread.authorize(creds).open_by_key(SPREADSHEET_ID)
    worksheets = ss.worksheets()
    errs = []
    payload = {
        "ok": True,
        "fromCache": False,
        "syncedAt": datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%H:%M:%S"),
        "errs": errs,
        "data": {
            "tk_xong": _read_cols_fast(worksheets, ["TK"], None, ["Số hợp đồng", "Tổ", "Ngày hoàn tất", "Loại giao dịch"], errs, 4000),
            "bt_xong": _read_cols_fast(worksheets, ["BT"], None, ["Hợp đồng", "Nhân viên", "Ngày hoàn thành", "Block QL", "Gói dịch vụ", "Mã nhân viên"], errs, 5000),
            "tk_moi": _read_raw_fast(worksheets, 0, errs, 4000, 11),
            "lich_truc": _read_lich_fast(worksheets, ["Lịch trực"], errs, 200),
            "ton_bt": _read_cols_fast(worksheets, ["Tồn BT"], 1439063814, ["Số HĐ", "Block", "Nhân sự", "TTCL", "Tồn giờ", "Hạn còn lại"], errs, 3000),
            "ton_tk": _read_cols_fast(worksheets, ["Tồn TK"], 1520012629, ["Số HĐ", "Block nhân sự", "Tình trạng", "Loại triển khai", "Nhân sự"], errs, 3000),
        },
    }
    _CACHE["ts"] = now
    _CACHE["payload"] = payload
    return payload


@router.get("")
async def get_nsld_data(refresh: bool = Query(False)):
    try:
        return _load_nsld_payload(force_refresh=refresh)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Lỗi tải dữ liệu NSLĐ: {e}")


@router.get("/export")
async def export_nsld_excel(_user=Depends(require_auth)):
    payload = _load_nsld_payload(force_refresh=False)
    data = payload.get("data") or {}
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        for key, sheet_name in [("tk_xong", "TK_HoanTat"), ("bt_xong", "BT_HoanTat"), ("ton_tk", "Ton_TK"), ("ton_bt", "Ton_BT"), ("lich_truc", "Lich_Truc")]:
            rows = data.get(key) or []
            if rows:
                pd.DataFrame(rows).to_excel(writer, index=False, sheet_name=sheet_name)
    buf.seek(0)
    filename = f"BaoCao_NSLD_TQG_{datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).strftime('%Y-%m-%d')}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="{filename}"'})
