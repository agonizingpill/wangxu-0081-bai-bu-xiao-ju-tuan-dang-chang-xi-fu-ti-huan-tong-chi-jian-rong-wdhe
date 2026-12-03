"""Hidden snap notches for backup garments.

A backup garment may have several snap notches (档). Its hang tag only records
the tightest notch; each notch has its own actually-measured chest circumference
and is scored independently against the original trial-fitting samples.

Changing the current notch registers an idempotent change and voids every
existing fitting witness for that garment -- snapping back to the original
notch still requires a fresh try-on. A signed stage handoff locks the notch it
adopted, after which further changes on that garment are rejected.
"""
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from core.errors import DomainError
from domain import wardrobe_register as reg


# ---------------------------------------------------------------------------
# Input models (tolerant of the several field names used across the API)
# ---------------------------------------------------------------------------

class SnapTiersInput(BaseModel):
    """Batch registration of every measured notch of one garment."""
    model_config = ConfigDict(extra="ignore")

    positions: list[reg.SnapTierInput] | None = None
    snap_positions: list[reg.SnapTierInput] | None = None
    snaps: list[reg.SnapTierInput] | None = None
    tiers: list[reg.SnapTierInput] | None = None
    # Single-tier flat form: {"position": 2, "chest_cm": 94}
    position: int | None = Field(default=None, ge=1, le=32, strict=True)
    snap_position: int | None = Field(default=None, ge=1, le=32, strict=True)
    chest_cm: int | None = Field(default=None, ge=45, le=200, strict=True)
    measured_chest_cm: int | None = Field(default=None, ge=45, le=200, strict=True)

    def pairs(self) -> list[tuple[int, int]]:
        collected: list[reg.SnapTierInput] = []
        for field_name in ("positions", "snap_positions", "snaps", "tiers"):
            collected.extend(getattr(self, field_name) or [])
        if collected:
            seen: dict[int, int] = {}
            for tier in collected:
                position, chest = tier.pair()
                if position in seen and seen[position] != chest:
                    raise DomainError(409, f"Conflicting measured chest for snap position {position}")
                seen[position] = chest
            return list(seen.items())
        if self.position is not None or self.snap_position is not None:
            tier = reg.SnapTierInput(
                position=self.position, snap_position=self.snap_position,
                chest_cm=self.chest_cm, measured_chest_cm=self.measured_chest_cm,
            )
            return [tier.pair()]
        raise DomainError(422, "Provide snap tiers as a positions list or a single position/chest_cm pair")


class SnapChangeInput(BaseModel):
    """A request to fasten a garment at another notch."""
    model_config = ConfigDict(extra="ignore")

    outfit: reg.Code | None = None
    position: int | None = Field(default=None, ge=1, le=32, strict=True)
    snap_position: int | None = Field(default=None, ge=1, le=32, strict=True)
    target_position: int | None = Field(default=None, ge=1, le=32, strict=True)
    to_position: int | None = Field(default=None, ge=1, le=32, strict=True)
    notch: int | None = Field(default=None, ge=1, le=32, strict=True)
    notch_position: int | None = Field(default=None, ge=1, le=32, strict=True)
    change_ref: reg.Ref | None = None
    snap_change_ref: reg.Ref | None = None
    snap_ref: reg.Ref | None = None
    change_id: reg.Ref | None = None
    ref: reg.Ref | None = None
    request_ref: reg.Ref | None = None
    idempotency_key: reg.Ref | None = None
    snap: dict | None = None
    change: dict | None = None

    def resolve_target(self) -> int:
        candidates = [
            self.position, self.snap_position, self.target_position,
            self.to_position, self.notch, self.notch_position,
        ]
        for container in (self.snap, self.change):
            if isinstance(container, dict):
                for key in ("position", "snap_position", "target_position", "to_position", "notch", "notch_position"):
                    value = container.get(key)
                    if isinstance(value, int) and not isinstance(value, bool):
                        candidates.append(value)
        values = [value for value in candidates if value is not None]
        if not values:
            raise DomainError(422, "A snap change must name the target notch position")
        if len(set(values)) > 1:
            raise DomainError(409, "Conflicting snap position values in the change request")
        return values[0]

    def resolve_ref(self, header_key: str | None = None) -> str | None:
        for value in (
            self.change_ref, self.snap_change_ref, self.snap_ref, self.change_id,
            self.ref, self.request_ref, self.idempotency_key, header_key,
        ):
            if value:
                return value
        if isinstance(self.change, dict):
            for key in ("change_ref", "snap_change_ref", "ref", "change_id", "idempotency_key"):
                value = self.change.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        return None


# ---------------------------------------------------------------------------
# Reads and locks
# ---------------------------------------------------------------------------

def require_outfit(conn, outfit: str, *, lock: bool = False):
    row = conn.execute(
        "SELECT * FROM costume_stock WHERE code=%s" + (" FOR UPDATE" if lock else ""),
        (outfit,),
    ).fetchone()
    if row is None:
        raise DomainError(404, "Backup garment not registered")
    return row


def registered_tiers(conn, outfit: str) -> list[tuple[int, int]]:
    return [
        (row["position"], row["chest_cm"])
        for row in conn.execute(
            "SELECT position, chest_cm FROM garment_snap_positions WHERE outfit=%s ORDER BY position",
            (outfit,),
        ).fetchall()
    ]


def tier_rows(conn, outfit: str):
    return conn.execute(
        "SELECT position, chest_cm, created_at FROM garment_snap_positions "
        "WHERE outfit=%s ORDER BY position",
        (outfit,),
    ).fetchall()


def tightest_position(tiers: list[tuple[int, int]]) -> int:
    """The tag-marked notch is the one with the smallest measured chest."""
    return min(tiers, key=lambda tier: (tier[1], tier[0]))[0] if tiers else 1


def current_position(conn, outfit: str) -> int:
    state = conn.execute(
        "SELECT current_position FROM garment_snap_state WHERE outfit=%s", (outfit,)
    ).fetchone()
    if state is not None:
        return state["current_position"]
    tiers = registered_tiers(conn, outfit)
    return tightest_position(tiers) if tiers else 1


def get_lock(conn, outfit: str, *, lock: bool = False):
    return conn.execute(
        "SELECT * FROM garment_snap_locks WHERE outfit=%s" + (" FOR UPDATE" if lock else ""),
        (outfit,),
    ).fetchone()


def _tier_payload(row) -> dict:
    return {
        "position": row["position"],
        "snap_position": row["position"],
        "chest_cm": row["chest_cm"],
        "measured_chest_cm": row["chest_cm"],
    }


# ---------------------------------------------------------------------------
# Tier registration
# ---------------------------------------------------------------------------

def register_tiers(conn, outfit: str, pairs: list[tuple[int, int]]) -> list[dict]:
    require_outfit(conn, outfit)
    if not pairs:
        raise DomainError(422, "At least one snap tier with a measured chest is required")
    for position, chest in pairs:
        conn.execute(
            "INSERT INTO garment_snap_positions(outfit, position, chest_cm) "
            "VALUES (%s, %s, %s) "
            "ON CONFLICT (outfit, position) DO UPDATE SET chest_cm = EXCLUDED.chest_cm",
            (outfit, position, chest),
        )
    # A garment's current notch defaults to the tightest (tagged) one and is
    # never moved by re-registering measurements.
    existing = conn.execute(
        "SELECT 1 FROM garment_snap_state WHERE outfit=%s", (outfit,)
    ).fetchone()
    if existing is None:
        tiers = registered_tiers(conn, outfit)
        conn.execute(
            "INSERT INTO garment_snap_state(outfit, current_position) VALUES (%s, %s)",
            (outfit, tightest_position(tiers)),
        )
    return [_tier_payload(row) for row in tier_rows(conn, outfit)]


def outfit_snap_view(conn, outfit: str) -> dict:
    stock = require_outfit(conn, outfit)
    tiers = tier_rows(conn, outfit)
    current = current_position(conn, outfit)
    lock = get_lock(conn, outfit)
    changes = conn.execute(
        "SELECT change_ref, outfit, case_code, from_position, to_position, actor, created_at "
        "FROM snap_changes WHERE outfit=%s ORDER BY created_at, change_ref",
        (outfit,),
    ).fetchall()
    return {
        "outfit": outfit,
        "outfit_row": stock,
        "tag_chest_cm": stock["chest_cm"],
        "tag_only_marks": "tightest",
        "tightest_position": tightest_position([(r["position"], r["chest_cm"]) for r in tiers]) if tiers else 1,
        "current_position": current,
        "snap_position": current,
        "positions": [_tier_payload(row) for row in tiers],
        "snap_positions": [_tier_payload(row) for row in tiers],
        "locked": lock is not None,
        "lock": dict(lock) if lock is not None else None,
        "changes": [dict(row) for row in changes],
    }


# ---------------------------------------------------------------------------
# Snap change with idempotent registration and witness invalidation
# ---------------------------------------------------------------------------

def _change_payload(row) -> dict:
    return {
        "change_ref": row["change_ref"],
        "ref": row["change_ref"],
        "snap_change_ref": row["change_ref"],
        "outfit": row["outfit"],
        "case_code": row["case_code"],
        "from_position": row["from_position"],
        "to_position": row["to_position"],
        "position": row["to_position"],
        "snap_position": row["to_position"],
        "actor": row["actor"],
        "created_at": row["created_at"],
    }


def change_snap(conn, data: SnapChangeInput, actor: str, *, case_row=None,
                outfit_override: str | None = None, header_ref: str | None = None) -> dict:
    outfit = outfit_override or data.outfit
    if outfit is None:
        raise DomainError(422, "The snap change must name the backup outfit")
    target = data.resolve_target()
    ref = data.resolve_ref(header_ref)

    if case_row is not None:
        ranked = conn.execute(
            "SELECT 1 FROM backup_ranks WHERE case_code=%s AND outfit=%s",
            (case_row["code"], outfit),
        ).fetchone()
        if ranked is None:
            raise DomainError(409, f"{outfit} is not a ranked alternative of case {case_row['code']}")

    # 1) Idempotent replay of the very same change registration.
    if ref is not None:
        prior = conn.execute("SELECT * FROM snap_changes WHERE change_ref=%s", (ref,)).fetchone()
        if prior is not None:
            if prior["outfit"] != outfit or prior["to_position"] != target:
                raise DomainError(409, "Change reference was already used for a different snap change")
            return {
                "replayed": True,
                "change": _change_payload(prior),
                **_state_snapshot(conn, outfit, prior["to_position"], 0, prior["from_position"]),
            }

    # 2) Serialize against handoff/witness paths on the garment row.
    require_outfit(conn, outfit, lock=True)

    # 3) A signed handoff first locks the adopted notch; no further re-buttoning.
    lock = get_lock(conn, outfit, lock=True)
    if lock is not None:
        raise DomainError(
            409,
            f"Snap position of {outfit} is locked by signed handoff {lock['handoff_ref']}",
        )

    # 4) The target notch must be a registered measured tier.
    tier = conn.execute(
        "SELECT position, chest_cm FROM garment_snap_positions WHERE outfit=%s AND position=%s",
        (outfit, target),
    ).fetchone()
    if tier is None:
        raise DomainError(409, f"Snap position {target} is not a registered notch of {outfit}")

    from_position = current_position(conn, outfit)
    if ref is None:
        ref = f"CHG-{uuid4().hex[:16].upper()}"

    # 5) Move the current notch and register the change (unique ref => no duplicates).
    change = conn.execute(
        "INSERT INTO snap_changes(change_ref, outfit, case_code, from_position, to_position, actor) "
        "VALUES (%s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (change_ref) DO NOTHING RETURNING *",
        (ref, outfit, case_row["code"] if case_row is not None else None,
         from_position, target, actor),
    ).fetchone()
    if change is None:  # concurrent retry with the same generated/supplied ref
        prior = conn.execute("SELECT * FROM snap_changes WHERE change_ref=%s", (ref,)).fetchone()
        if prior is not None:
            if prior["outfit"] != outfit or prior["to_position"] != target:
                raise DomainError(409, "Change reference was already used for a different snap change")
            return {
                "replayed": True,
                "change": _change_payload(prior),
                **_state_snapshot(conn, outfit, prior["to_position"], 0, prior["from_position"]),
            }
        raise DomainError(409, "Snap change could not be registered")

    conn.execute(
        "INSERT INTO garment_snap_state(outfit, current_position, updated_at) VALUES (%s, %s, now()) "
        "ON CONFLICT (outfit) DO UPDATE SET current_position = EXCLUDED.current_position, updated_at = now()",
        (outfit, target),
    )

    # 6) Every witness of this garment is void, in every case -- including a
    #    witness taken at the notch we just moved away from, and a future move
    #    back to the original notch invalidates the new witness as well.
    witness_cur = conn.execute(
        "UPDATE performer_witnesses SET valid = false, invalidated_by = %s, updated_at = now() "
        "WHERE outfit = %s AND valid = true",
        (ref, outfit),
    )
    history_cur = conn.execute(
        "UPDATE performer_witness_history SET valid = false, invalidated_by = %s "
        "WHERE outfit = %s AND valid = true",
        (ref, outfit),
    )
    invalidated = (witness_cur.rowcount or 0) + (history_cur.rowcount or 0)

    return {
        "replayed": False,
        "change": _change_payload(change),
        **_state_snapshot(conn, outfit, target, invalidated, from_position),
    }


def _state_snapshot(conn, outfit: str, current: int, invalidated: int, from_position=None) -> dict:
    return {
        "outfit": outfit,
        "from_position": from_position,
        "to_position": current,
        "current_position": current,
        "snap_position": current,
        "invalidated_witnesses": invalidated,
        "locked": get_lock(conn, outfit) is not None,
    }


# ---------------------------------------------------------------------------
# Reconciliation view for the damage query interface
# ---------------------------------------------------------------------------

def case_snap_view(conn, code: str) -> dict:
    score_rows = conn.execute(
        "SELECT * FROM backup_snap_ranks WHERE case_code=%s ORDER BY outfit, snap_position",
        (code,),
    ).fetchall()
    by_outfit: dict[str, list[dict]] = {}
    for row in score_rows:
        by_outfit.setdefault(row["outfit"], []).append(dict(row))
    outfits = []
    for outfit, scores in by_outfit.items():
        lock = get_lock(conn, outfit)
        changes = conn.execute(
            "SELECT change_ref, from_position, to_position, actor, created_at FROM snap_changes "
            "WHERE outfit=%s ORDER BY created_at, change_ref", (outfit,),
        ).fetchall()
        outfits.append({
            "outfit": outfit,
            "current_position": current_position(conn, outfit),
            "snap_position": current_position(conn, outfit),
            "registered_positions": [_tier_payload(r) for r in tier_rows(conn, outfit)],
            "scores": scores,
            "snap_positions": [
                {
                    "position": s["snap_position"],
                    "snap_position": s["snap_position"],
                    "chest_cm": s["chest_cm"],
                    "fit_vote": s["fit_vote"],
                    "fit_score": s["fit_vote"],
                    "estimate_score": s["fit_vote"],
                    "gower_distance": s["gower_distance"],
                    "fit_eligible": s["fit_eligible"],
                }
                for s in scores
            ],
            "locked": lock is not None,
            "lock": dict(lock) if lock is not None else None,
            "changes": [dict(c) for c in changes],
        })
    return {"case_code": code, "outfits": outfits}


def adoption(conn, code: str) -> dict | None:
    """The signed handoff's adopted notch, its estimate and its witness."""
    card = conn.execute(
        "SELECT * FROM substitution_cards WHERE case_code=%s", (code,),
    ).fetchone()
    if card is None:
        return None
    witness = conn.execute(
        "SELECT * FROM performer_witnesses WHERE case_code=%s", (code,),
    ).fetchone()
    outfit = witness["outfit"] if witness is not None else None
    position = card["snap_position"]
    if position is None and witness is not None:
        position = witness["snap_position"]
    score = None
    if outfit is not None and position is not None:
        score = conn.execute(
            "SELECT * FROM backup_snap_ranks WHERE case_code=%s AND outfit=%s AND snap_position=%s",
            (code, outfit, position),
        ).fetchone()
    lock = get_lock(conn, outfit) if outfit is not None else None
    fit_vote = card["fit_vote"] if card["fit_vote"] is not None else (score["fit_vote"] if score else None)
    distance = card["gower_distance"] if card["gower_distance"] is not None else (score["gower_distance"] if score else None)
    chest = card["snap_chest_cm"] if card["snap_chest_cm"] is not None else (score["chest_cm"] if score else None)
    return {
        "case_code": code,
        "outfit": outfit,
        "snap_position": position,
        "position": position,
        "snap_chest_cm": chest,
        "chest_cm": chest,
        "fit_vote": fit_vote,
        "fit_score": fit_vote,
        "estimate_score": fit_vote,
        "gower_distance": distance,
        "fit_eligible": score["fit_eligible"] if score is not None else True,
        "witness_ticket": witness["ticket"] if witness is not None else None,
        "ticket": witness["ticket"] if witness is not None else None,
        "witness_checked_by": witness["checked_by"] if witness is not None else None,
        "witness_valid": bool(witness["valid"]) if witness is not None else None,
        "witness": dict(witness) if witness is not None else None,
        "handoff_ref": card["handoff_ref"],
        "approved_by": card["approved_by"],
        "locked": lock is not None,
        "lock": dict(lock) if lock is not None else None,
    }


def handoff_view(conn, card) -> dict:
    """Enrich the raw substitution card with the adopted notch score/witness."""
    view = dict(card)
    adoption_row = adoption(conn, card["case_code"])
    if adoption_row is not None:
        for key in ("snap_position", "position", "snap_chest_cm", "chest_cm",
                    "fit_vote", "fit_score", "estimate_score", "gower_distance",
                    "fit_eligible", "outfit", "witness_ticket", "ticket",
                    "witness_checked_by", "witness_valid", "locked"):
            view.setdefault(key, adoption_row[key])
        # Explicit canonical keys always reflect the reconciled adoption.
        view["snap_position"] = adoption_row["snap_position"]
        view["position"] = adoption_row["snap_position"]
        view["fit_vote"] = adoption_row["fit_vote"]
        view["fit_score"] = adoption_row["fit_vote"]
        view["estimate_score"] = adoption_row["fit_vote"]
        view["witness_ticket"] = adoption_row["witness_ticket"]
        view["outfit"] = adoption_row["outfit"]
        view["locked"] = adoption_row["locked"]
    return view
