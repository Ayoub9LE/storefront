"""Santé, métriques et version : le même module dans les 4 services."""
import os
import random
import time

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.routing import Match

VERSION = os.getenv("APP_VERSION", "dev")
PLATFORM = os.getenv("PLATFORM", "local")  # local, ec2 ou eks
FAULT_RATE = float(os.getenv("FAULT_RATE", "0"))  # 0.2 = 20 % d'erreurs volontaires

REQUESTS = Counter("http_requests_total", "Requêtes HTTP", ["service", "route", "method", "code"])
LATENCY = Histogram(
    "http_request_duration_seconds",
    "Durée des requêtes HTTP",
    ["service", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)
TECHNICAL = {"/healthz", "/readyz", "/metrics", "/version"}


def route_of(app: FastAPI, request: Request) -> str:
    """Modèle de route (/products/{id}), pas l'URL réelle : sinon Prometheus
    créerait une série par produit."""
    for route in app.router.routes:
        if route.matches(request.scope)[0] == Match.FULL:
            return getattr(route, "path", "unmatched")
    return "unmatched"


def setup(app: FastAPI, service: str, ready_check) -> None:
    @app.middleware("http")
    async def measure(request: Request, call_next):
        if request.url.path in TECHNICAL or request.url.path.startswith("/static"):
            return await call_next(request)
        route = route_of(app, request)
        start = time.perf_counter()
        code = 500
        try:
            if FAULT_RATE and random.random() < FAULT_RATE:
                response = JSONResponse({"detail": "panne simulée"}, status_code=500)
            else:
                response = await call_next(request)
            code = response.status_code
            return response
        finally:
            REQUESTS.labels(service, route, request.method, str(code)).inc()
            LATENCY.labels(service, route).observe(time.perf_counter() - start)

    @app.get("/healthz")
    def healthz():
        """Liveness : le processus répond. Ne teste pas les dépendances."""
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz():
        """Readiness : le service peut traiter du trafic."""
        try:
            ready_check()
        except Exception as exc:
            return JSONResponse({"status": "not ready", "error": type(exc).__name__}, status_code=503)
        return {"status": "ready"}

    @app.get("/version")
    def version():
        return {"service": service, "version": VERSION, "platform": PLATFORM}

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
