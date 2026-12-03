# FTEL-TQG Operational Portal

Hệ thống cổng thông tin vận hành **FTEL-TQG** chuyển đổi từ Google Apps Script sang kiến trúc **Modern Web + FastAPI**:
- **Frontend (`frontend/`)**: Giao diện hiện đại (Sidebar menu bên trái, nền sáng sạch sẽ), deploy tĩnh trên **Cloudflare Pages**.
- **Backend (`backend/`)**: REST API **FastAPI** kết nối Google Sheets qua Service Account, có cache TTL, xem báo cáo công khai không cần đăng nhập và khóa tính năng **Xuất Excel** bằng xác thực JWT.

## Cấu trúc thư mục
```text
fteltqg-portal/
├── .gitignore
├── README.md
├── frontend/
│   ├── index.html                 # Khung Portal chính (Sidebar + Topbar + Login Modal + Zalo Bot)
│   ├── assets/
│   │   └── theme-modern.css       # Stylesheet chuyển giao diện các tab sang Modern Light SaaS
│   └── tabs/
│       └── README_TABS.md         # Hướng dẫn đặt 7 file HTML của từng phân hệ
└── backend/
    ├── .env.example
    ├── requirements.txt
    ├── credentials/
    │   └── .gitkeep
    └── app/
        ├── __init__.py
        ├── main.py
        ├── auth.py
        └── routers/
            ├── __init__.py
            ├── hub.py
            ├── csat.py
            ├── nsld.py
            ├── thuhoi.py
            ├── baotri.py
            ├── bill.py
            ├── inf.py
            └── caitao.py
```

## Hướng dẫn nhanh
1. Copy 7 file HTML của từng tab (`csat.html`, `nsld.html`, `thuhoi.html`, `baotri.html`, `bill.html`, `inf.html`, `caitao.html`) vào `frontend/tabs/` và nhúng `<link rel="stylesheet" href="/assets/theme-modern.css">`.
2. Đẩy toàn bộ repository lên GitHub và kết nối `frontend/` với **Cloudflare Pages**.
3. Trên server chạy Backend: copy `backend/.env.example` thành `backend/.env`, đặt file `service-account.json` vào `backend/credentials/`, cài đặt `pip install -r requirements.txt` và chạy `uvicorn app.main:app --host 127.0.0.1 --port 8780`.
