-- 020 · Cuadras aliadas: cada comunidad decide si es visible para alianzas y su radio de búsqueda; las alianzas se piden y se
-- aceptan por ambas partes; los avisos entre aliadas son manuales y solo de texto. Es idempotente. Reversa: 020_cuadras_aliadas_rollback.sql.

BEGIN;

ALTER TABLE communities
    ADD COLUMN IF NOT EXISTS alliance_visible  boolean NOT NULL DEFAULT false,    -- apagado: nadie la encuentra
    ADD COLUMN IF NOT EXISTS alliance_radius_m integer NOT NULL DEFAULT 1000;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_communities_alliance_radius') THEN
        ALTER TABLE communities ADD CONSTRAINT ck_communities_alliance_radius CHECK (alliance_radius_m BETWEEN 300 AND 2000);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS community_links (
    id             bigserial   PRIMARY KEY,
    from_community uuid        NOT NULL REFERENCES communities (id) ON DELETE CASCADE,
    to_community   uuid        NOT NULL REFERENCES communities (id) ON DELETE CASCADE,
    status         text        NOT NULL DEFAULT 'pendiente'
                               CHECK (status IN ('pendiente', 'aceptada', 'rechazada', 'revocada', 'bloqueada', 'vencida')),
    requested_by   uuid        REFERENCES users (id) ON DELETE SET NULL,
    responded_by   uuid        REFERENCES users (id) ON DELETE SET NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    responded_at   timestamptz,
    expires_at     timestamptz NOT NULL,
    CONSTRAINT ck_links_distintas CHECK (from_community <> to_community)
);
-- un solo vínculo vivo por par de comunidades, en cualquier sentido
CREATE UNIQUE INDEX IF NOT EXISTS ux_links_par ON community_links (LEAST(from_community, to_community), GREATEST(from_community, to_community))
    WHERE status IN ('pendiente', 'aceptada', 'bloqueada');

-- los avisos de una aliada viajan como comunicados de tipo «aliada» para la administración y los vigilantes
ALTER TABLE announcements ADD COLUMN IF NOT EXISTS origin_community uuid REFERENCES communities (id) ON DELETE SET NULL;
ALTER TABLE announcements DROP CONSTRAINT IF EXISTS ck_announcements_kind;
ALTER TABLE announcements ADD CONSTRAINT ck_announcements_kind CHECK (kind IN ('comunicado', 'sos', 'sos_atendido', 'aliada'));
ALTER TABLE announcements DROP CONSTRAINT IF EXISTS announcements_audience_check;
ALTER TABLE announcements ADD CONSTRAINT announcements_audience_check
    CHECK (audience IN ('todos', 'vecinos', 'vigilantes', 'administradores', 'seguridad'));

COMMIT;
