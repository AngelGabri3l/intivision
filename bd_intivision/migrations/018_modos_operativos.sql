-- 018 · Modos operativos: contexto humano con vencimiento (vivienda: visita y vacaciones; comunidad: evento y mantenimiento).
-- El evento guarda su nivel original y qué lo ajustó. Es idempotente. La reversa es 018_modos_operativos_rollback.sql.

BEGIN;

CREATE TABLE IF NOT EXISTS operating_modes (
    id           bigserial   PRIMARY KEY,
    community_id uuid        NOT NULL REFERENCES communities (id) ON DELETE CASCADE,
    scope        text        NOT NULL CHECK (scope IN ('vivienda', 'comunidad')),
    owner_id     uuid        REFERENCES users (id) ON DELETE CASCADE,
    mode         text        NOT NULL CHECK (mode IN ('visita', 'vacaciones', 'evento', 'mantenimiento')),
    starts_at    timestamptz NOT NULL DEFAULT now(),
    ends_at      timestamptz NOT NULL,
    created_by   uuid        REFERENCES users (id) ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    canceled_at  timestamptz,
    reminded_at  timestamptz,
    CONSTRAINT ck_modes_alcance CHECK ((scope = 'vivienda' AND owner_id IS NOT NULL AND mode IN ('visita', 'vacaciones'))
                                    OR (scope = 'comunidad' AND owner_id IS NULL AND mode IN ('evento', 'mantenimiento'))),
    CONSTRAINT ck_modes_fin CHECK (ends_at > starts_at)
);
CREATE INDEX IF NOT EXISTS ix_modes_activos ON operating_modes (community_id, scope, owner_id) WHERE canceled_at IS NULL;

ALTER TABLE events
    ADD COLUMN IF NOT EXISTS level_original text,      -- el nivel que mandó la mini PC, si algo lo ajustó
    ADD COLUMN IF NOT EXISTS adjusted_by    text;      -- qué lo ajustó: «modo vacaciones», «regla #12»...

COMMIT;
