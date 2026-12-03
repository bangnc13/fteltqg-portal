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

router = APIRouter(prefix="/api/v1/inf", tags=["INF"])

SPREADSHEET_ID = os.getenv("INF_SPREADSHEET_ID", "1UpCxfr4MsecT5M4umP-gN7DTAj6yspJsWXOQRSuAqYo")
MAIN_GID = int(os.getenv("INF_MAIN_GID", "0"))
RP_GID = int(os.getenv("INF_RP_GID", "370998037"))
SC_SHEET_NAME = os.getenv("INF_SC_SHEET_NAME", "SC")
GOOGLE_CREDS_FILE = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "credentials/service-account.json")
CACHE_TTL_SECONDS = int(os.getenv("INF_CACHE_TTL", "300"))
_CACHE = {"ts": 0.0, "payload": None}


def _col_idx(letters: str) -> int:
    n = 0
    for ch in str(letters).upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _load_inf_payload(force_refresh: bool = False) -> dict:
    now = time.monotonic()
    if not force_refresh and _CACHE["payload"] is not None and (now - _CACHE["ts"]) < CACHE_TTL_SECONDS:
        cached = dict(_CACHE["payload"])
        cached["fromCache"] = True
        return cached

    creds = Credentials.from_service_account_file(GOOGLE_CREDS_FILE, scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
    ss = gspread.authorize(creds).open_by_key(SPREADSHEET_ID)
    sheets = ss.worksheets()

    main_sh = next((ws for ws in sheets if int(ws.id) == MAIN_GID), sheets[0] if sheets else None)
    matrix = [[str(cell or "") for cell in row[:16]] for row in main_sh.get_all_values()[:250]] if main_sh else []

    rp_sh = next((ws for ws in sheets if int(ws.id) == RP_GID), next((ws for ws in sheets if ws.title.strip().lower() == "rp"), None))
    rp_rows = []
    if rp_sh:
        raw_rp = rp_sh.get_all_values()
        if len(raw_rp) > 1:
            ik, ih, iq = _col_idx("K"), _col_idx("H"), _col_idx("Q")
            rp_rows = [[str(r[ik] if ik < len(r) else ""), str(r[ih] if ih < len(r) else ""), str(r[iq] if iq < len(r) else "")] for r in raw_rp[:6000]]

    sc_sh = next((ws for ws in sheets if ws.title.strip().lower() == SC_SHEET_NAME.strip().lower()), None)
    sc_rows = []
    if sc_sh:
        raw_sc = sc_sh.get_all_values()
        if len(raw_sc) > 1:
            sc_cols = [_col_idx(c) for c in ["AO", "G", "M", "AD", "AX", "AZ", "H", "J", "AT"]]
            sc_rows = [[str(r[idx] if idx < len(r) else "") for idx in sc_cols] for r in raw_sc[:6000]]

    payload = {
        "matrix": matrix,
        "rpRows": rp_rows,
        "scRows": sc_rows,
        "syncedAt": datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%H:%M:%S"),
        "fromCache": False,
    }
    _CACHE["ts"] = now
    _CACHE["payload"] = payload
    return payload


@router.get("")
async def get_inf_bundle(refresh: bool = Query(False)):
    try:
        return _load_inf_payload(force_refresh=refresh)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Lỗi tải dữ liệu INF: {e}")


@router.get("/export")
async def export_inf_excel(_user=Depends(require_auth)):
    payload = _load_inf_payload(force_refresh=False)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        if payload.get("matrix"):
            pd.DataFrame(payload["matrix"]).to_excel(writer, index=False, header=False, sheet_name="TongHop_INF")
        if payload.get("rpRows"):
            pd.DataFrame(payload["rpRows"], columns=["Ngay_K", "POP_H", "Port_Q"]).to_excel(writer, index=False, sheet_name="RP_Data")
        if payload.get("scRows"):
            pd.DataFrame(payload["scRows"], columns=["Ngay_AO", "ChiNhanh_G", "KH_M", "NguyenNhan_AD", "XuLy_AX", "GianDoan_AZ", "Nhom_H", "ThietBi_J", "XuLyBoi_AT"]).to_excel(writer, index=False, sheet_name="SC_Data")
    buf.seek(0)
    filename = f"BaoCao_INF_TQG_{datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).strftime('%Y-%m-%d')}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="{filename}"'})
