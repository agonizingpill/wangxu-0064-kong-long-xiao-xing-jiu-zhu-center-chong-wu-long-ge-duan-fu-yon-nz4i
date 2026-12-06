-- Append-only patrol readings of clip tightness for signed reuse tags.
CREATE TABLE clip_patrol_records (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tag text NOT NULL REFERENCES divider_reuse_tags(candidate),
    patrol_seq integer NOT NULL CHECK(patrol_seq BETWEEN 1 AND 40),
    observed_on date NOT NULL,
    clip_loose boolean NOT NULL,
    recorded_by text NOT NULL REFERENCES users(username),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(tag, patrol_seq)
);
-- observed_on must not precede the tag signing date; enforced in the service layer
-- because PostgreSQL CHECK constraints cannot run subqueries.
CREATE INDEX clip_patrol_tag ON clip_patrol_records(tag, patrol_seq);

-- One idempotent day-7/day-14 teardown appointment per tag; retries never change the date.
CREATE TABLE clip_service_appointments (
    tag text PRIMARY KEY REFERENCES divider_reuse_tags(candidate),
    service_day integer NOT NULL CHECK(service_day IN (7, 14)),
    service_on date NOT NULL,
    rail_family text NOT NULL CHECK(rail_family IN ('hook', 'slide')),
    sample_tags integer NOT NULL CHECK(sample_tags >= 0),
    loosened_tags integer NOT NULL CHECK(loosened_tags >= 0),
    ratio_point numeric(6, 4),
    ratio_low numeric(6, 4),
    ratio_high numeric(6, 4),
    decision_basis text NOT NULL CHECK(
        decision_basis IN ('majority_loose_early', 'majority_tight_early', 'uncertain', 'no_history')
    ),
    decision_reason text NOT NULL,
    decided_by text NOT NULL REFERENCES users(username),
    decided_at timestamptz NOT NULL DEFAULT now()
);
