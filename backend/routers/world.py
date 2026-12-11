"""
FILE GUIDE — world save / load API
==================================

API area: Manage .sim saves and templates under saves/ and templates/.

Example URLs:
  GET  /api/world/status
  GET  /api/world/saves
  GET  /api/world/templates
  POST /api/world/save
  POST /api/world/save-as-template
  POST /api/world/new
  POST /api/world/load
  POST /api/world/continue
  POST /api/world/delete
  POST /api/world/rename
  POST /api/world/import
  GET  /api/world/export
  POST /api/world/repair          (SIM-459 on-demand full save repair)
  GET  /api/world/repair
  POST /api/world/repair/cancel
"""

from __future__ import annotations

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend import world_io
from backend import save_repair

router = APIRouter(prefix="/api/world", tags=["world"])


class SaveWorldBody(BaseModel):
    name: str | None = None


class SaveAsTemplateBody(BaseModel):
    name: str = Field(min_length=1)


class NewWorldBody(BaseModel):
    name: str = Field(min_length=1)
    template_id: str = Field(min_length=1)
    confirm_discard: bool = False
    overwrite: bool = False


class LoadWorldBody(BaseModel):
    path: str = Field(min_length=1)
    new_name: str | None = None
    confirm_discard: bool = False
    overwrite: bool = False


class ContinueBody(BaseModel):
    pass


class WorldSettingsBody(BaseModel):
    """SIM-40 / SIM-298 / SIM-292 / SIM-293 commissioner world toggles."""

    injuries_enabled: bool | None = None
    verbose_pbp: bool | None = None
    bq_spread_mode: str | None = None
    bq_growth_preset: str | None = None
    bq_growth: dict | None = None
    bq_ladder: dict | None = None
    one_nt_per_year: bool | None = None
    nt_switch_mode: str | None = None
    nt_switch_param: int | None = None
    rule_pack: dict | None = None
    rule_pack_preset: str | None = None
    # SIM-318: Big XII opt-in. Off until the commissioner turns the ladder on.
    wbl_enabled: bool | None = None


class SaveRulePresetBody(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    pack: dict


class DeleteWorldBody(BaseModel):
    path: str = Field(min_length=1)


class RenameWorldBody(BaseModel):
    path: str = Field(min_length=1)
    new_name: str = Field(min_length=1)


def _http_for_world_error(exc: Exception) -> HTTPException:
    if isinstance(exc, world_io.DirtyWorldError):
        return HTTPException(
            status_code=409,
            detail={"code": "needs_save", "message": str(exc)},
        )
    if isinstance(exc, world_io.SimFileInUseError):
        return HTTPException(
            status_code=409,
            detail={"code": "in_use", "message": str(exc)},
        )
    if isinstance(exc, FileNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, FileExistsError):
        return HTTPException(status_code=409, detail={"code": "exists", "message": str(exc)})
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, RuntimeError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))


@router.get("/status")
def get_world_status() -> dict:
    """Return whether a world is active, dirty flag, and paths for the gate UI."""
    return world_io.world_status()


@router.get("/rule-pack")
def get_world_rule_pack() -> dict:
    """World default on-field rules and the preset catalog (SIM-293)."""
    return world_io.read_world_rule_pack()


@router.post("/rule-pack/presets")
def post_rule_preset(body: SaveRulePresetBody) -> dict:
    """Save the current pack under a name. It shows up next to the built-in presets."""
    try:
        return world_io.save_rule_preset(body.label, body.pack)
    except Exception as exc:
        raise _http_for_world_error(exc) from exc


@router.delete("/rule-pack/presets/{preset_id}")
def delete_rule_preset(preset_id: str) -> dict:
    """Delete a saved preset. Built-in presets cannot be removed."""
    try:
        return world_io.delete_rule_preset(preset_id)
    except Exception as exc:
        raise _http_for_world_error(exc) from exc


@router.patch("/settings")
def patch_world_settings(body: WorldSettingsBody) -> dict:
    """
    Update commissioner world settings on the active save.

    SIM-40: ``injuries_enabled`` (default off) turns on optional IL / injury rolls.
    SIM-305: ``bq_growth_preset`` fills the BQ growth knobs. ``bq_growth`` edits one knob.
    ``bq_ladder`` sets a rung, turns a milestone on or off, or adds and removes rows.
    Confirm still applies BQ.
    SIM-293: ``rule_pack`` / ``rule_pack_preset`` are the world default on-field rules.
    SIM-297: ``one_nt_per_year`` still maps on to by-year and off to no lock.
    SIM-303: ``nt_switch_mode`` is the switch rule (one mode at a time). ``nt_switch_param``
    is x years, age y, or z lifetime switches, and only applies to that mode.
    SIM-318: ``wbl_enabled`` turns Big XII on for the next eligible season, or stops future editions.
    """
    fields_set = body.model_fields_set
    try:
        return world_io.update_world_settings(
            injuries_enabled=body.injuries_enabled,
            verbose_pbp=body.verbose_pbp,
            bq_spread_mode=body.bq_spread_mode,
            bq_growth_preset=body.bq_growth_preset,
            bq_growth=body.bq_growth,
            bq_ladder=body.bq_ladder,
            one_nt_per_year=body.one_nt_per_year,
            nt_switch_mode=body.nt_switch_mode,
            nt_switch_param=body.nt_switch_param,
            nt_switch_mode_set="nt_switch_mode" in fields_set,
            nt_switch_param_set="nt_switch_param" in fields_set,
            rule_pack=body.rule_pack,
            rule_pack_preset=body.rule_pack_preset,
            rule_pack_set="rule_pack" in fields_set,
            wbl_enabled=body.wbl_enabled,
        )
    except Exception as exc:
        raise _http_for_world_error(exc) from exc


@router.get("/saves")
def get_saves() -> list[dict]:
    """List .sim files in the managed saves folder."""
    return world_io.list_saves()


@router.get("/templates")
def get_templates() -> list[dict]:
    """List built-in and user templates."""
    return world_io.list_templates()


@router.post("/save")
def post_save_world(body: SaveWorldBody) -> dict:
    """Checkpoint the active world; optionally Save As under a new name."""
    try:
        try:
            return world_io.save_world(body.name)
        except HTTPException:
            raise
        except Exception as exc:
            raise _http_for_world_error(exc) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"code": "save_failed", "message": str(exc) or "Save failed."},
        ) from exc


@router.post("/save-as-template")
def post_save_as_template(body: SaveAsTemplateBody) -> dict:
    """Copy the active world into templates/ as a reusable .sim template."""
    try:
        return world_io.save_as_template(body.name)
    except Exception as exc:
        raise _http_for_world_error(exc) from exc


@router.post("/new")
def post_new_world(body: NewWorldBody) -> dict:
    """Create a new save by copying a template, then activate it."""
    try:
        return world_io.new_world(
            body.name,
            body.template_id,
            confirm_discard=body.confirm_discard,
            overwrite=body.overwrite,
        )
    except Exception as exc:
        raise _http_for_world_error(exc) from exc


@router.post("/load")
def post_load_world(body: LoadWorldBody) -> dict:
    """Load a save, or copy a template into a new named save and load it."""
    try:
        return world_io.load_world(
            body.path,
            new_name=body.new_name,
            confirm_discard=body.confirm_discard,
            overwrite=body.overwrite,
        )
    except Exception as exc:
        raise _http_for_world_error(exc) from exc


@router.post("/continue")
def post_continue_world(_body: ContinueBody | None = None) -> dict:
    """Re-activate the last world from saves/.active.json."""
    try:
        return world_io.continue_world()
    except Exception as exc:
        raise _http_for_world_error(exc) from exc


@router.post("/delete")
def post_delete_world(body: DeleteWorldBody) -> dict:
    """Delete a user save or user template (built-ins protected)."""
    try:
        return world_io.delete_world(body.path)
    except Exception as exc:
        raise _http_for_world_error(exc) from exc


@router.post("/rename")
def post_rename_world(body: RenameWorldBody) -> dict:
    """Rename a user save or user template (built-ins protected)."""
    try:
        return world_io.rename_world(body.path, body.new_name)
    except Exception as exc:
        raise _http_for_world_error(exc) from exc


@router.post("/import")
async def post_import_world(
    file: UploadFile = File(...),
    dest: str = Form("saves"),
    name: str | None = Form(None),
    overwrite: str = Form("false"),
    confirm_discard: str = Form("false"),
    load_immediately: str = Form("false"),
) -> dict:
    """Import a .sim (or zip with one .sim) into managed saves/templates; optionally load."""

    def _as_bool(raw: str | bool) -> bool:
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in {"1", "true", "yes", "on"}

    try:
        data = await file.read()
        return world_io.import_world(
            filename=file.filename or "import.sim",
            data=data,
            dest=dest,
            name=name,
            overwrite=_as_bool(overwrite),
            confirm_discard=_as_bool(confirm_discard),
            load_immediately=_as_bool(load_immediately),
        )
    except Exception as exc:
        raise _http_for_world_error(exc) from exc


@router.get("/export")
def get_export_world(path: str = Query(..., min_length=1)) -> FileResponse:
    """Download a managed .sim file (checkpoints first if it is the active world)."""
    try:
        target = world_io.export_world_path(path)
    except Exception as exc:
        raise _http_for_world_error(exc) from exc
    return FileResponse(
        path=str(target),
        filename=target.name,
        media_type="application/octet-stream",
    )


class RepairBody(BaseModel):
    """Optional sync flag for tests; UI always uses async (default)."""

    sync: bool = False


@router.get("/repair")
def get_world_repair() -> dict:
    """Poll on-demand full save repair job status (SIM-459)."""
    return {"job": save_repair.get_repair_job_state()}


@router.post("/repair")
def post_world_repair(body: RepairBody | None = None) -> dict:
    """
    Start full ``repair_database`` on the active save (never on API boot).

    Schema migration still runs automatically via ``init_db`` on load.
    This endpoint is the intentional data-repair path with progress + cancel.
    """
    sync = bool(body.sync) if body is not None else False
    try:
        job = save_repair.start_repair_job(sync=sync)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"job": job, "async": not sync}


@router.post("/repair/cancel")
def post_world_repair_cancel() -> dict:
    """Cancel an in-flight on-demand save repair at the next checkpoint."""
    return {"job": save_repair.request_repair_cancel()}
