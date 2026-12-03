import logging, uvicorn, time, uuid
from fastapi import FastAPI, Request
from logging_config import setup_logging, client_ip_ctx, request_id_ctx

setup_logging()
logger = logging.getLogger(__name__)

from routers import clients, system, couriers
from database import engine, Base

# Inicjalizacja bazy
Base.metadata.create_all(bind=engine)
logger.info("Zainicjalizowano polaczenie z baza danych oraz tabele")

app = FastAPI(
    title="Iot Locker Backend",
    description="Backend do zarzadzania skrytkami pocztowymi"
)

@app.middleware("http")
async def log_requests_middleware(request: Request, call_next):
    start_time = time.perf_counter()
    req_id = uuid.uuid4().hex[:8]
    real_ip = request.client.host if request.client else "unknown"

    ip_token = client_ip_ctx.set(real_ip)
    req_token = request_id_ctx.set(req_id)

    try: 
        response = await call_next(request)
        duration_ms = (time.perf_counter() - start_time) * 1000
        logger.info(
            f"{request.method} {request.url.path} -> {response.status_code} ({duration_ms:.1f}ms)"
        )
        response.headers["X-Request-ID"] = req_id
        return response
    except Exception:
        logger.exception(f"Nieobsluzony blad podczas {request.method} {request.url.path}")
        raise
    finally:
        client_ip_ctx.reset(ip_token)
        request_id_ctx.reset(req_token)

#
# ENDPOINTY
#
@app.get("/", tags=["System"])
def read_root():
    logger.info("Sprawdzanie statusu serwera (healthcheck /)")
    return{"message":"Witaj! Serwer FastAPI dziala poprawnie"}

app.include_router(system.router)
app.include_router(clients.router)
app.include_router(couriers.router)

if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host="127.0.0.1",
        port=8000,
        proxy_headers=True,
        forwarded_allow_ips=["127.0.0.1", "::1"],
        reload=False # na czas testow True 
    )