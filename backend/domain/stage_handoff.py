"""Witness the actual wearer and atomically replace the cast assignment."""
from pydantic import BaseModel, ConfigDict, Field

from core.errors import DomainError
from domain import candidate_rack, snap_board, wardrobe_register as reg


class WitnessInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    performer: reg.Code
    outfit: reg.Code
    ticket: reg.Code
    movement_passed: bool
    # The notch the try-on is taken at. Defaults to the garment's current
    # fastened notch; an explicit value must equal that current notch.
    snap_position: int | None = Field(default=None, ge=1, le=32, strict=True)
    position: int | None = Field(default=None, ge=1, le=32, strict=True)
    notch: int | None = Field(default=None, ge=1, le=32, strict=True)
    notch_position: int | None = Field(default=None, ge=1, le=32, strict=True)

    def requested_position(self) -> int | None:
        values = [
            value for value in (self.snap_position, self.position, self.notch, self.notch_position)
            if value is not None
        ]
        if len(set(values)) > 1:
            raise DomainError(409, "Conflicting snap position fields on the fitting witness")
        return values[0] if values else None


class HandoffInput(BaseModel):
    handoff_ref: reg.Code


def witness(conn,row,data,actor):
    person=reg.cast_role(conn,row["role"])
    if person["performer"]!=data.performer or not data.movement_passed:
        raise DomainError(409,"The named performer must actually pass movement in the spare outfit")
    # Garment-level lock serializes against a concurrent snap change.
    if conn.execute("SELECT code FROM costume_stock WHERE code=%s FOR UPDATE",(data.outfit,)).fetchone() is None:
        raise DomainError(404,"Backup garment not registered")
    current=snap_board.current_position(conn,data.outfit)
    requested=data.requested_position()
    position=requested if requested is not None else current
    if requested is not None and requested != current:
        raise DomainError(409,"A fitting witness is only accepted at the garment's current snap notch")
    # The chosen notch must carry a passing estimate under the original gate.
    candidate_rack.verify_snap_fit(conn,row["code"],data.outfit,position)
    witness_row=conn.execute(
        "INSERT INTO performer_witnesses(case_code,outfit,ticket,checked_by,snap_position,valid,invalidated_by,updated_at) "
        "VALUES (%s,%s,%s,%s,%s,true,NULL,now()) "
        "ON CONFLICT (case_code) DO UPDATE SET outfit=EXCLUDED.outfit,ticket=EXCLUDED.ticket,"
        "checked_by=EXCLUDED.checked_by,snap_position=EXCLUDED.snap_position,valid=true,"
        "invalidated_by=NULL,updated_at=now() RETURNING *",
        (row["code"],data.outfit,data.ticket,actor,position),
    ).fetchone()
    conn.execute(
        "INSERT INTO performer_witness_history(case_code,outfit,snap_position,ticket,checked_by,"
        "movement_passed,valid) VALUES (%s,%s,%s,%s,%s,%s,true)",
        (row["code"],data.outfit,position,data.ticket,actor,data.movement_passed),
    )
    return witness_row


def issue(conn,row,data,actor):
    code=row["code"]
    hold=conn.execute("SELECT * FROM temporary_custody WHERE case_code=%s",(code,)).fetchone()
    fit_plain=conn.execute("SELECT * FROM performer_witnesses WHERE case_code=%s",(code,)).fetchone()
    if hold is None or fit_plain is None:
        raise DomainError(409,"Attach pending original custody and the performer's actual movement witness")
    outfit=fit_plain["outfit"]
    # Lock order must match the snap-change path (garment row first, then the
    # witness row) so a concurrent re-buttoning serializes instead of deadlocking.
    conn.execute("SELECT code FROM costume_stock WHERE code=%s FOR UPDATE",(outfit,))
    fit=conn.execute("SELECT * FROM performer_witnesses WHERE case_code=%s FOR UPDATE",(code,)).fetchone()
    current=snap_board.current_position(conn,outfit)
    position=fit["snap_position"] if fit.get("snap_position") is not None else current
    if not fit["valid"] or position != current:
        raise DomainError(
            409,
            "The snap notch changed after this witness; record a new fitting at the current notch before signing",
        )
    snap_rank=candidate_rack.snap_rank_row(conn,code,outfit,position)
    if snap_rank is None or not snap_rank["fit_eligible"]:
        raise DomainError(409,"The adopted snap notch no longer passes the original fit threshold")
    reg.cast_role(conn,row["role"],lock=True)
    if reg.attached(conn,row["role"])!=row["original"] or outfit not in {x["code"] for x in candidate_rack.available(conn)}:
        raise DomainError(409,"Another cast assignment changed this outfit inventory")
    conn.execute("UPDATE current_wardrobe SET outfit=%s WHERE role=%s",(outfit,row["role"]))
    card=conn.execute(
        "INSERT INTO substitution_cards(case_code,bag_ref,handoff_ref,approved_by,snap_position,"
        "snap_chest_cm,fit_vote,gower_distance) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (code,hold["bag_ref"],data.handoff_ref,actor,position,snap_rank["chest_cm"],
         snap_rank["fit_vote"],snap_rank["gower_distance"]),
    ).fetchone()
    # Sign-off first commits: the adopted notch is locked for this garment.
    conn.execute(
        "INSERT INTO garment_snap_locks(outfit,case_code,position,handoff_ref,locked_by) "
        "VALUES (%s,%s,%s,%s,%s) ON CONFLICT (outfit) DO UPDATE SET "
        "case_code=EXCLUDED.case_code,position=EXCLUDED.position,handoff_ref=EXCLUDED.handoff_ref,"
        "locked_by=EXCLUDED.locked_by,locked_at=now()",
        (outfit,code,position,data.handoff_ref,actor),
    )
    conn.execute("UPDATE substitution_cases SET state='replaced' WHERE code=%s",(code,))
    return snap_board.handoff_view(conn,card)
