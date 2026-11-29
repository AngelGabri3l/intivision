-- Reversa de 020: quita las alianzas y sus avisos (los demás comunicados se conservan).

BEGIN;

DELETE FROM announcements WHERE kind = 'aliada' OR audience = 'seguridad';
ALTER TABLE announcements DROP CONSTRAINT IF EXISTS announcements_audience_check;
ALTER TABLE announcements ADD CONSTRAINT announcements_audience_check CHECK (audience IN ('todos', 'vecinos', 'vigilantes', 'administradores'));
ALTER TABLE announcements DROP CONSTRAINT IF EXISTS ck_announcements_kind;
ALTER TABLE announcements ADD CONSTRAINT ck_announcements_kind CHECK (kind IN ('comunicado', 'sos', 'sos_atendido'));
ALTER TABLE announcements DROP COLUMN IF EXISTS origin_community;
DROP TABLE IF EXISTS community_links;
ALTER TABLE communities DROP CONSTRAINT IF EXISTS ck_communities_alliance_radius;
ALTER TABLE communities DROP COLUMN IF EXISTS alliance_visible, DROP COLUMN IF EXISTS alliance_radius_m;

COMMIT;
