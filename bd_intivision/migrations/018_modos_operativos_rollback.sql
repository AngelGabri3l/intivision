-- Reversa de 018: quita los modos operativos y la marca de ajuste de los eventos (los niveles ya guardados se conservan).

BEGIN;

ALTER TABLE events DROP COLUMN IF EXISTS level_original, DROP COLUMN IF EXISTS adjusted_by;
DROP TABLE IF EXISTS operating_modes;

COMMIT;
