"""Rank physically available wardrobe alternatives from multiple racks."""
from core.errors import DomainError
from core.jobs import enqueue
from domain import gower_fit, incident_book, snap_board, wardrobe_register as reg


def queue(conn,row):
    conn.execute("UPDATE substitution_cases SET state='queued' WHERE code=%s",(row["code"],))
    return enqueue(conn,"rank_cast_alternative",{"code":row["code"]})


def available(conn):
    return conn.execute(
        "SELECT s.* FROM costume_stock s WHERE NOT EXISTS(SELECT 1 FROM current_wardrobe w WHERE w.outfit=s.code) "
        "AND NOT EXISTS(SELECT 1 FROM temporary_custody c WHERE c.original=s.code) ORDER BY s.code",
    ).fetchall()


def tier_features(role, stock, chest_cm):
    """Same mixed-feature encoding as the original ranking, with the real
    measured chest of the specific snap notch instead of the tag size."""
    return {"chest_gap": abs(role["chest_cm"]-chest_cm),
            "height_gap": abs(role["height_cm"]-stock["height_cm"]),
            "stretch": stock["stretch"],
            "palette_match": role["palette"]==stock["palette"],
            "silhouette_match": role["silhouette"]==stock["silhouette"],
            "quick_fit": not role["fast_change"] or stock["quick_release"]}


def passes_original_threshold(features, vote):
    # The untouched original gate: same camp palette/shape/quick change,
    # historic-scaled size tolerances and the learned 0.60 fit vote.
    return (features["palette_match"] and features["silhouette_match"] and features["quick_fit"]
            and features["chest_gap"]<=10 and features["height_gap"]<=12 and vote>=.60)


def rank(conn,code):
    row=incident_book.find(conn,code,lock=True,state="queued")
    role=reg.cast_role(conn,row["role"])
    history=conn.execute("SELECT * FROM trial_fittings ORDER BY ref LIMIT 300").fetchall()
    voting,digest=gower_fit.fit(history)
    for far in available(conn):
        tiers=snap_board.registered_tiers(conn,far["code"])
        if not tiers:
            # Garment without registered snap tiers behaves as before: the tag
            # chest (the tightest notch label) is its single implicit notch.
            tiers=[(1,far["chest_cm"])]
        tightest=snap_board.tightest_position(tiers)
        tight_score=None
        for position,chest_cm in tiers:
            features=tier_features(role,far,chest_cm)
            vote,distance=voting(features)
            eligible=passes_original_threshold(features,vote)
            conn.execute(
                "INSERT INTO backup_snap_ranks(case_code,outfit,snap_position,chest_cm,chest_gap,height_gap,"
                "fit_vote,gower_distance,palette_match,silhouette_match,quick_fit,fit_eligible,reference_hash) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT(case_code,outfit,snap_position) DO UPDATE SET "
                "chest_cm=EXCLUDED.chest_cm,chest_gap=EXCLUDED.chest_gap,height_gap=EXCLUDED.height_gap,"
                "fit_vote=EXCLUDED.fit_vote,gower_distance=EXCLUDED.gower_distance,"
                "palette_match=EXCLUDED.palette_match,silhouette_match=EXCLUDED.silhouette_match,"
                "quick_fit=EXCLUDED.quick_fit,fit_eligible=EXCLUDED.fit_eligible,reference_hash=EXCLUDED.reference_hash",
                (code,far["code"],position,chest_cm,features["chest_gap"],features["height_gap"],
                 vote,distance,features["palette_match"],features["silhouette_match"],
                 features["quick_fit"],eligible,digest),
            )
            if position==tightest:
                tight_score=(vote,distance,features["palette_match"],eligible)
        vote,distance,palette_match,eligible=tight_score
        conn.execute(
            "INSERT INTO backup_ranks(case_code,outfit,fit_vote,gower_distance,palette_match,fit_eligible,reference_hash) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",(code,far["code"],vote,distance,palette_match,eligible,digest),
        )
    conn.execute("UPDATE substitution_cases SET state='ranked' WHERE code=%s",(code,))
    return {"alternatives":results(conn,code)}


def results(conn,code):
    rows=conn.execute(
        "SELECT * FROM backup_ranks WHERE case_code=%s ORDER BY fit_eligible DESC,fit_vote DESC,gower_distance,outfit",
        (code,),
    ).fetchall()
    for row in rows:
        row["snap_positions"]=conn.execute(
            "SELECT snap_position AS position, snap_position, chest_cm, chest_gap, height_gap, "
            "fit_vote, gower_distance, fit_eligible FROM backup_snap_ranks "
            "WHERE case_code=%s AND outfit=%s ORDER BY snap_position",
            (code,row["outfit"]),
        ).fetchall()
    return rows


def verify_fit(conn,code,outfit):
    row=conn.execute("SELECT * FROM backup_ranks WHERE case_code=%s AND outfit=%s",(code,outfit)).fetchone()
    if row is None or not row["fit_eligible"]:
        raise DomainError(409,"Spare requires the same cast palette, shape and accepted fit evidence")
    return row


def snap_rank_row(conn,code,outfit,position):
    return conn.execute(
        "SELECT * FROM backup_snap_ranks WHERE case_code=%s AND outfit=%s AND snap_position=%s",
        (code,outfit,position),
    ).fetchone()


def verify_snap_fit(conn,code,outfit,position):
    row=snap_rank_row(conn,code,outfit,position)
    if row is None or not row["fit_eligible"]:
        raise DomainError(
            409,
            f"Snap position {position} of {outfit} does not pass the original fit threshold",
        )
    return row
