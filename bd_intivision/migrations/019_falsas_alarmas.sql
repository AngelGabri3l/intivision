-- 019 · Aprendizaje por falsas alarmas: el motivo de cada descarte y las reglas de atenuación que propone el sistema y aprueba una
-- persona. Es idempotente. La reversa es 019_falsas_alarmas_rollback.sql.

BEGIN;

ALTER TABLE events ADD COLUMN IF NOT EXISTS discard_reason text;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_events_discard_reason') THEN
        ALTER TABLE events ADD CONSTRAINT ck_events_discard_reason
            CHECK (discard_reason IS NULL OR discard_reason IN ('mascota', 'actividad_vecinal', 'clima', 'otro'));
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS attenuation_rules (
    id           bigserial   PRIMARY KEY,
    community_id uuid        NOT NULL REFERENCES communities (id) ON DELETE CASCADE,
    camera_id    uuid        NOT NULL REFERENCES cameras (id) ON DELETE CASCADE,
    hour_from    smallint    NOT NULL CHECK (hour_from BETWEEN 0 AND 23),
    hour_to      smallint    NOT NULL CHECK (hour_to BETWEEN 1 AND 24),
    signals      text[]      NOT NULL,                        -- solo señales de contexto; nunca posturas ni armas
    evidence     integer     NOT NULL,                        -- cuántas falsas alarmas la respaldan
    main_reason  text,
    status       text        NOT NULL DEFAULT 'sugerida' CHECK (status IN ('sugerida', 'activa', 'rechazada', 'revertida', 'vencida')),
    created_at   timestamptz NOT NULL DEFAULT now(),
    decided_by   uuid        REFERENCES users (id) ON DELETE SET NULL,
    decided_at   timestamptz,
    expires_at   timestamptz,
    CONSTRAINT ck_rules_franja CHECK (hour_to > hour_from),
    CONSTRAINT ck_rules_senales CHECK (NOT signals && ARRAY['climbing', 'fallen', 'hands_up', 'weapon']::text[])
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_rules_vigentes ON attenuation_rules (camera_id, hour_from) WHERE status IN ('sugerida', 'activa');

-- Una corrida del proceso nocturno por día
CREATE TABLE IF NOT EXISTS learning_runs (day date PRIMARY KEY, ran_at timestamptz NOT NULL DEFAULT now(), suggestions integer NOT NULL DEFAULT 0);

COMMIT;
