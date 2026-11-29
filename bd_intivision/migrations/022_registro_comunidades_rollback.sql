-- Reversa de 022: quita el estado, el tipo y los límites de las comunidades. Los distritos se conservan (pueden estar en uso).
-- OJO: las comunidades pendientes de pago o suspendidas quedan como cualquier otra (activas) al quitar la columna.

BEGIN;

ALTER TABLE communities DROP CONSTRAINT IF EXISTS ck_communities_status;
ALTER TABLE communities DROP CONSTRAINT IF EXISTS ck_communities_kind;
ALTER TABLE communities DROP CONSTRAINT IF EXISTS ck_communities_limits;
ALTER TABLE communities DROP COLUMN IF EXISTS status, DROP COLUMN IF EXISTS kind, DROP COLUMN IF EXISTS self_registered,
                        DROP COLUMN IF EXISTS activated_at, DROP COLUMN IF EXISTS suspended_at,
                        DROP COLUMN IF EXISTS max_edge_devices, DROP COLUMN IF EXISTS max_people;

COMMIT;
