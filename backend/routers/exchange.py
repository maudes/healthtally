# Export and import of a user's own data (JSON). Both need a fresh
# step-up check (email OTP) and use it up.
from datetime import date
from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from backend.db import get_db
from backend.models.user import User
from backend.routers.stepup import require_stepup
from backend.schemas.exchange import ExportFile
from backend.services import exchange, fhir

router = APIRouter()

MAX_UPLOAD_BYTES = 20 * 1024 * 1024


@router.get("/export/json")
def export_json(
    user: User = Depends(require_stepup("export")),
    db: Session = Depends(get_db),
):
    data = exchange.export_data(db, user)
    filename = f"healthtally-{date.today().isoformat()}.json"
    return JSONResponse(
        content=data.model_dump(mode="json"),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _limit_size(request: Request) -> None:
    length = request.headers.get("content-length")
    if length and int(length) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="The file is too large.")


@router.post("/import/json", dependencies=[Depends(_limit_size)])
def import_json(
    payload: ExportFile,
    on_conflict: Literal["skip", "overwrite"] = "skip",
    apply_profile: bool = False,
    user: User = Depends(require_stepup("import")),
    db: Session = Depends(get_db),
):
    return exchange.import_data(db, user, payload, on_conflict, apply_profile)


@router.get("/export/fhir")
def export_fhir(
    user: User = Depends(require_stepup("export")),
    db: Session = Depends(get_db),
):
    """Vital signs as a FHIR R4 Bundle (Observation resources)."""
    filename = f"healthtally-fhir-{date.today().isoformat()}.json"
    return JSONResponse(
        content=fhir.export_bundle(db, user),
        media_type="application/fhir+json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/import/fhir", dependencies=[Depends(_limit_size)])
def import_fhir(
    bundle: dict = Body(...),
    on_conflict: Literal["skip", "overwrite"] = "skip",
    user: User = Depends(require_stepup("import")),
    db: Session = Depends(get_db),
):
    return fhir.import_bundle(db, user, bundle, on_conflict)
