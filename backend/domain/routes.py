"""Wardrobe substitution from damage and Gower ranking to stage custody."""
from fastapi import APIRouter, Depends, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from core.access import allow
from core.db import transaction
from domain import candidate_rack, incident_book, snap_board, stage_handoff, wardrobe_register as reg

router = APIRouter(tags=["Stage costume substitutions"])


@router.post("/outfits",status_code=201)
def outfit(data:reg.StockInput,_user=Depends(allow("admin"))):
    with transaction() as conn:
        return reg.outfit(conn,data)


@router.post("/calls", status_code=201)
def add_call(data: reg.DressCallInput, _user=Depends(allow("admin"))):
    with transaction() as conn:
        return reg.add_call(conn, data)


@router.post("/calls/{code}/roles", status_code=201)
def cast(code: reg.Code, data: reg.RoleInput, _user=Depends(allow("admin"))):
    with transaction() as conn:
        return reg.cast(conn, code, data)


@router.get("/roles/{code}")
def role(code:reg.Code,_user=Depends(allow())):
    with transaction() as conn:
        return {"role":reg.cast_role(conn,code),"current_outfit":reg.attached(conn,code)}


# ---------------------------------------------------------------------------
# Hidden snap notches (暗扣档位): measured tiers and current notch
# ---------------------------------------------------------------------------

@router.post("/outfits/{code}/snaps", status_code=201, operation_id="register_outfit_snap_tiers")
@router.post("/outfits/{code}/snap-positions", status_code=201, operation_id="register_outfit_snap_positions")
@router.post("/outfits/{code}/snap_positions", status_code=201, operation_id="register_outfit_snap_positions_underscore")
@router.post("/outfits/{code}/notches", status_code=201, operation_id="register_outfit_snap_notches")
def register_snaps(code: reg.Code, data: snap_board.SnapTiersInput,
                   _user=Depends(allow("admin"))):
    with transaction() as conn:
        tiers = snap_board.register_tiers(conn, code, data.pairs())
        view = snap_board.outfit_snap_view(conn, code)
        return {"outfit": code, "positions": tiers, "snap_positions": tiers,
                "current_position": view["current_position"],
                "snap_position": view["current_position"],
                "tightest_position": view["tightest_position"]}


@router.get("/outfits/{code}/snaps", operation_id="get_outfit_snaps")
@router.get("/outfits/{code}/snap-positions", operation_id="get_outfit_snap_positions")
@router.get("/outfits/{code}/notches", operation_id="get_outfit_snap_notches")
def get_snaps(code: reg.Code, _user=Depends(allow())):
    with transaction() as conn:
        return snap_board.outfit_snap_view(conn, code)


@router.post("/outfits/{code}/snap", status_code=201, operation_id="change_garment_snap")
@router.post("/outfits/{code}/snap-change", status_code=201, operation_id="change_garment_snap_change")
@router.post("/outfits/{code}/snap-changes", status_code=201, operation_id="register_garment_snap_change")
def change_garment_snap(code: reg.Code, data: snap_board.SnapChangeInput,
                        request: Request, user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        result = snap_board.change_snap(
            conn, data, user["username"], outfit_override=code,
            header_ref=request.headers.get("idempotency-key"),
        )
        return _snap_response(result)


@router.post("/damage",status_code=201)
def damage(data:incident_book.CaseInput,_user=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return incident_book.open_case(conn,data)


@router.get("/damage/{code}")
def detail(code:reg.Code,_user=Depends(allow())):
    with transaction() as conn:
        row=incident_book.find(conn,code)
        pending=conn.execute("SELECT * FROM temporary_custody WHERE case_code=%s",(code,)).fetchone()
        card=conn.execute("SELECT * FROM substitution_cards WHERE case_code=%s",(code,)).fetchone()
        witness=conn.execute("SELECT * FROM performer_witnesses WHERE case_code=%s",(code,)).fetchone()
        return {
            "case":row,
            "original_custody":pending,
            "alternatives":candidate_rack.results(conn,code),
            "handoff":snap_board.handoff_view(conn,card) if card is not None else None,
            "witness":witness,
            "snap_adoption":snap_board.adoption(conn,code),
            "snap":snap_board.case_snap_view(conn,code),
        }


@router.get("/damage/{code}/snaps")
def damage_snaps(code:reg.Code,_user=Depends(allow())):
    with transaction() as conn:
        incident_book.find(conn,code)
        return snap_board.case_snap_view(conn,code)


@router.post("/damage/{code}/custody",status_code=201)
def custody(code:reg.Code,data:incident_book.CustodyInput,user=Depends(allow("operator"))):
    with transaction() as conn:
        return incident_book.custody(conn,incident_book.find(conn,code,lock=True),data,user["username"])


@router.post("/damage/{code}/rank",status_code=202)
def rank(code:reg.Code,_user=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return candidate_rack.queue(conn,incident_book.find(conn,code,lock=True,state="review"))


@router.post("/damage/{code}/fitting",status_code=201)
def fit(code:reg.Code,data:stage_handoff.WitnessInput,user=Depends(allow("operator"))):
    with transaction() as conn:
        return stage_handoff.witness(conn,incident_book.find(conn,code,lock=True,state="ranked"),data,user["username"])


@router.post("/damage/{code}/snap", status_code=201, operation_id="change_case_snap")
@router.post("/damage/{code}/snap-change", status_code=201, operation_id="change_case_snap_change")
@router.post("/damage/{code}/snap-changes", status_code=201, operation_id="register_case_snap_change")
@router.post("/damage/{code}/snap-position", status_code=201, operation_id="change_case_snap_position")
def change_case_snap(code:reg.Code,data:snap_board.SnapChangeInput,
                     request:Request,user=Depends(allow("operator","admin"))):
    with transaction() as conn:
        case=incident_book.find(conn,code,lock=True)
        result=snap_board.change_snap(
            conn,data,user["username"],case_row=case,
            header_ref=request.headers.get("idempotency-key"),
        )
        return _snap_response(result)


@router.post("/damage/{code}/handoff",status_code=201)
def handoff(code:reg.Code,data:stage_handoff.HandoffInput,user=Depends(allow("admin"))):
    with transaction() as conn:
        return stage_handoff.issue(conn,incident_book.find(conn,code,lock=True,state="ranked"),data,user["username"])


def _snap_response(result: dict):
    # A retried same change is an idempotent replay: 200 with the stored record.
    if result.get("replayed", False):
        return JSONResponse(status_code=200, content=jsonable_encoder(result))
    return result
