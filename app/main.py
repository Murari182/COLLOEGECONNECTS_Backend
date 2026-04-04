from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.deps import firebase_claims
from app.config import settings
from app.database import close_db, connect_db, get_database
from app.firebase_service import init_firebase_admin
from app.routers import advisors, students, auth, bookings, upload, payments
from app.s3_service import s3_configured
from app.scheduler import start_scheduler, stop_scheduler


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.mongodb_available = False
    try:
        await connect_db()
        app.state.mongodb_available = True
    except Exception as e:
        try:
            await close_db()
        except Exception:
            pass
        print(f"WARNING: MongoDB unavailable: {e!s}")
        print(
            "  Signup, profiles, and bookings need MongoDB. "
            "Run: docker compose up -d (in backend folder) or start mongod, then restart the API.",
        )

    try:
        init_firebase_admin()
    except Exception as e:
        print(f"CRITICAL: Firebase Admin initialization failed: {e!s}")

    if app.state.mongodb_available:
        start_scheduler()
    else:
        print("INFO: Background scheduler not started (MongoDB offline).")

    yield

    stop_scheduler()
    await close_db()


app = FastAPI(title="CollegeConnect API", lifespan=lifespan)

# CORS hardening: Use explicit allowlist from settings (CORS_ALLOWED_ORIGINS)
origins = [o.strip() for o in settings.cors_allowed_origins.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(students.router, prefix="/api")
app.include_router(advisors.router, prefix="/api")
app.include_router(auth.router, prefix="/api")
app.include_router(bookings.router, prefix="/api")
app.include_router(upload.router, prefix="/api")
app.include_router(payments.router, prefix="/api")


@app.api_route("/api/health", methods=["GET", "HEAD"])
async def health(request: Request) -> dict[str, str]:
    db_ok = getattr(request.app.state, "mongodb_available", False)
    return {"status": "ok", "mongodb": "connected" if db_ok else "disconnected"}


@app.get("/api/meta/s3")
async def meta_s3(claims: dict = Depends(firebase_claims)) -> dict[str, str | bool]:
    """Check S3 config status. Restricted to authenticated users."""
    return {
        "configured": s3_configured(),
        "bucket": settings.s3_bucket if s3_configured() else "",
        "region": settings.aws_region if s3_configured() else "",
        "prefix": (settings.s3_college_ids_prefix or "college-ids").strip().strip("/"),
    }


@app.get("/api/meta/db-stats")
async def db_stats(claims: dict = Depends(firebase_claims)) -> dict[str, str | int]:
    """Database stats and collection names. Restricted to authenticated users."""
    db = get_database()
    return {
        "database_name": settings.database_name,
        "students_count": await db.students.estimated_document_count(),
        "advisors_count": await db.advisors.estimated_document_count(),
    }


@app.api_route("/", methods=["GET", "HEAD"])
async def root() -> dict[str, str]:
    return {
        "message": "CollegeConnect API",
        "collections": "MongoDB: students, advisors",
    }
