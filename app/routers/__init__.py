"""Aggregator seluruh router yang dipasang di bawah /api/v1 (kontrak API 2026-11-07)."""

from fastapi import APIRouter

from app.routers import (
    analytics,
    auth,
    health,
    medical_records,
    patients,
    predict,
    queue,
    services,
    visits,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(services.router)
api_router.include_router(patients.router)
api_router.include_router(visits.router)
api_router.include_router(queue.router)
api_router.include_router(medical_records.router)
api_router.include_router(predict.router)
api_router.include_router(analytics.router)
