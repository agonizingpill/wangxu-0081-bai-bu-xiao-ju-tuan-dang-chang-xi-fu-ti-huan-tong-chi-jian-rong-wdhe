-- Hidden snap notches of backup garments.
-- The hang tag only marks the tightest notch; every notch keeps its own
-- actually-measured chest circumference used for per-tier fit estimation.

CREATE TABLE IF NOT EXISTS garment_snap_positions (
    outfit text NOT NULL REFERENCES costume_stock(code),
    position integer NOT NULL CHECK (position BETWEEN 1 AND 32),
    chest_cm integer NOT NULL CHECK (chest_cm BETWEEN 45 AND 200),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (outfit, position)
);

-- Currently fastened notch of a garment that declares snap tiers.
CREATE TABLE IF NOT EXISTS garment_snap_state (
    outfit text PRIMARY KEY REFERENCES costume_stock(code),
    current_position integer NOT NULL CHECK (current_position BETWEEN 1 AND 32),
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- Registry of snap changes. A client-supplied change_ref makes a retried
-- same change register exactly once.
CREATE TABLE IF NOT EXISTS snap_changes (
    change_ref text PRIMARY KEY,
    outfit text NOT NULL REFERENCES costume_stock(code),
    case_code text REFERENCES substitution_cases(code),
    from_position integer,
    to_position integer NOT NULL CHECK (to_position BETWEEN 1 AND 32),
    actor text NOT NULL REFERENCES users(username),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS snap_changes_outfit_at ON snap_changes(outfit, created_at);

-- One fit estimate per (case, spare, notch), scored with the original
-- trial-fitting samples and the original eligibility threshold.
CREATE TABLE IF NOT EXISTS backup_snap_ranks (
    case_code text NOT NULL REFERENCES substitution_cases(code),
    outfit text NOT NULL REFERENCES costume_stock(code),
    snap_position integer NOT NULL CHECK (snap_position BETWEEN 1 AND 32),
    chest_cm integer NOT NULL CHECK (chest_cm > 0),
    chest_gap integer NOT NULL CHECK (chest_gap >= 0),
    height_gap integer NOT NULL CHECK (height_gap >= 0),
    fit_vote double precision NOT NULL CHECK (fit_vote BETWEEN 0 AND 1),
    gower_distance double precision NOT NULL CHECK (gower_distance BETWEEN 0 AND 1),
    palette_match boolean NOT NULL,
    silhouette_match boolean NOT NULL,
    quick_fit boolean NOT NULL,
    fit_eligible boolean NOT NULL,
    reference_hash text NOT NULL CHECK (length(reference_hash) = 64),
    PRIMARY KEY (case_code, outfit, snap_position)
);

-- A signed stage handoff locks the adopted notch of the backup garment.
CREATE TABLE IF NOT EXISTS garment_snap_locks (
    outfit text PRIMARY KEY REFERENCES costume_stock(code),
    case_code text NOT NULL REFERENCES substitution_cases(code),
    position integer NOT NULL CHECK (position BETWEEN 1 AND 32),
    handoff_ref text NOT NULL,
    locked_by text NOT NULL REFERENCES users(username),
    locked_at timestamptz NOT NULL DEFAULT now()
);

-- Witnesses are taken at a specific notch and are voided by any later
-- re-buttoning of the same garment (even snapping back to the old notch).
ALTER TABLE performer_witnesses ADD COLUMN IF NOT EXISTS snap_position integer;
ALTER TABLE performer_witnesses ADD COLUMN IF NOT EXISTS valid boolean NOT NULL DEFAULT true;
ALTER TABLE performer_witnesses ADD COLUMN IF NOT EXISTS invalidated_by text;
ALTER TABLE performer_witnesses ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

-- The signed card remembers exactly which notch and estimate it adopted.
ALTER TABLE substitution_cards ADD COLUMN IF NOT EXISTS snap_position integer;
ALTER TABLE substitution_cards ADD COLUMN IF NOT EXISTS snap_chest_cm integer;
ALTER TABLE substitution_cards ADD COLUMN IF NOT EXISTS fit_vote double precision;
ALTER TABLE substitution_cards ADD COLUMN IF NOT EXISTS gower_distance double precision;

-- Append-only witness history so every invalidated try-on stays reconcilable.
CREATE TABLE IF NOT EXISTS performer_witness_history (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_code text NOT NULL REFERENCES substitution_cases(code),
    outfit text NOT NULL REFERENCES costume_stock(code),
    snap_position integer,
    ticket text NOT NULL,
    checked_by text NOT NULL REFERENCES users(username),
    movement_passed boolean NOT NULL,
    valid boolean NOT NULL DEFAULT true,
    invalidated_by text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS witness_history_outfit ON performer_witness_history(outfit);
CREATE INDEX IF NOT EXISTS witness_history_case ON performer_witness_history(case_code);
