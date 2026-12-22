"""Health check and local network discovery endpoints."""

import socket

from fastapi import APIRouter

from services.db import db_manager
from services.face_recognition import get_active_engine

router = APIRouter(prefix="/api", tags=["health"])


def _get_lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, family=socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and not ip.startswith("169.254.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips


@router.get("/health")
async def health_check() -> dict:
    """Return service health, database backend, and face engine status."""
    return {
        "status": "ok",
        "database_backend": db_manager.backend_type,
        "face_engine": get_active_engine(),
        "lan_ips": _get_lan_ips(),
    }
