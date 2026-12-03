import os
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

load_dotenv()

from app.routers import baotri, bill, caitao, csat, hub, inf, nsld, thuhoi

app = FastAPI(
    title="FTEL-TQG Operational Portal API",
    version="1.0.0",
    description="Backend API cho hệ thống báo cáo vận hành FTEL-TQG",
)

raw_origins = os.getenv(
    "ALLOWED_ORIGINS",
    "https://www.fteltqg.com,https://fteltqg.com,http://localhost:3000,http://localhost:5173,http://127.0.0.1:5500",
)
allowed_origins = [origin.strip() for origin in raw_origins.split(",") if origin.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
)


@app.get("/health", tags=["System"])
async def health_check():
    return {"status": "ok", "service": "fteltqg-portal-api"}


app.include_router(hub.router)
app.include_router(csat.router)
app.include_router(nsld.router)
app.include_router(thuhoi.router)
app.include_router(baotri.router)
app.include_router(bill.router)
app.include_router(inf.router)
app.include_router(caitao.router)
