"""A dress call binds a physical outfit, actor measurements and stage palette."""
from typing import Annotated
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from core.errors import DomainError

Code = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9-]{2,35}$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True,min_length=3,max_length=120)]
Ref = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
SnapPosition = Annotated[int, Field(ge=1, le=32, strict=True)]


class SnapTierInput(BaseModel):
    """One hidden-snap notch with the chest actually measured at that notch."""
    model_config = ConfigDict(extra="ignore")

    position: int | None = Field(default=None, ge=1, le=32, strict=True)
    snap_position: int | None = Field(default=None, ge=1, le=32, strict=True)
    notch: int | None = Field(default=None, ge=1, le=32, strict=True)
    chest_cm: int | None = Field(default=None, ge=45, le=200, strict=True)
    measured_chest_cm: int | None = Field(default=None, ge=45, le=200, strict=True)
    chest: int | None = Field(default=None, ge=45, le=200, strict=True)

    def pair(self) -> tuple[int, int]:
        position = next((v for v in (self.position, self.snap_position, self.notch) if v is not None), None)
        chest = next((v for v in (self.chest_cm, self.measured_chest_cm, self.chest) if v is not None), None)
        if position is None or chest is None:
            raise DomainError(422, "Each snap tier needs its position and actually measured chest_cm")
        return position, chest


class DressCallInput(BaseModel):
    code: Code
    production: Label


class RoleInput(BaseModel):
    code: Code
    performer: Code
    palette: Code
    silhouette: Code
    chest_cm: int = Field(ge=45, le=180, strict=True)
    height_cm: int = Field(ge=90, le=230, strict=True)
    fast_change: bool
    original: Code


def add_call(conn, data):
    return conn.execute(
        "INSERT INTO dress_calls(code,production) VALUES (%s,%s) RETURNING *",
        (data.code, data.production),
    ).fetchone()


def cast(conn, call, data):
    if not conn.execute("SELECT 1 FROM dress_calls WHERE code=%s FOR UPDATE", (call,)).fetchone():
        raise DomainError(404, "Dress call not registered")
    garment = conn.execute(
        "SELECT s.* FROM costume_stock s WHERE s.code=%s AND NOT EXISTS("
        "SELECT 1 FROM temporary_custody h WHERE h.original=s.code)",
        (data.original,),
    ).fetchone()
    if garment is None or (garment["palette"], garment["silhouette"]) != (data.palette, data.silhouette):
        raise DomainError(409, "The original wardrobe piece must be available in the assigned palette and silhouette")
    if data.fast_change and not garment["quick_release"]:
        raise DomainError(409, "A fast-change performer needs a quick-release original")
    row = conn.execute(
        "INSERT INTO cast_roles(code,call,performer,palette,silhouette,chest_cm,height_cm,fast_change) "
        "VALUES (%(code)s,%(call)s,%(performer)s,%(palette)s,%(silhouette)s,%(chest_cm)s,%(height_cm)s,%(fast_change)s) "
        "RETURNING *", {**data.model_dump(), "call": call},
    ).fetchone()
    conn.execute("INSERT INTO current_wardrobe(role,outfit) VALUES (%s,%s)", (data.code, data.original))
    return row


class StockInput(BaseModel):
    code: Code
    palette: Code
    silhouette: Code
    chest_cm: int = Field(ge=45, le=180, strict=True)
    height_cm: int = Field(ge=90, le=230, strict=True)
    stretch: int = Field(ge=0, le=4, strict=True)
    quick_release: bool
    # Optional hidden-snap tiers. The stock chest_cm is the tag value and
    # corresponds to the tightest notch; every tier carries its own real measure.
    snap_positions: list[SnapTierInput] = Field(default_factory=list)
    snaps: list[SnapTierInput] | None = None
    tiers: list[SnapTierInput] | None = None


def outfit(conn,data):
    payload = data.model_dump(exclude={"snap_positions", "snaps", "tiers"})
    row = conn.execute(
        "INSERT INTO costume_stock(code,palette,silhouette,chest_cm,height_cm,stretch,quick_release) "
        "VALUES (%(code)s,%(palette)s,%(silhouette)s,%(chest_cm)s,%(height_cm)s,%(stretch)s,%(quick_release)s) "
        "RETURNING *",payload,
    ).fetchone()
    tiers = list(data.snap_positions) + list(data.snaps or []) + list(data.tiers or [])
    if tiers:
        from domain import snap_board
        row["snap_positions"] = snap_board.register_tiers(conn, data.code, [t.pair() for t in tiers])
    return row


def cast_role(conn,code,*,lock=False):
    record=conn.execute("SELECT * FROM cast_roles WHERE code=%s"+(" FOR UPDATE" if lock else ""),
                        (code,)).fetchone()
    if record is None:
        raise DomainError(404,"Actor role not booked at the dress call")
    return record


def attached(conn,role):
    row=conn.execute("SELECT outfit FROM current_wardrobe WHERE role=%s",(role,)).fetchone()
    if row is None:
        raise DomainError(409,"The actor has no issued original outfit")
    return row["outfit"]
