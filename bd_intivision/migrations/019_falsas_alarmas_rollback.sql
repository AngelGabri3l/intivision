-- Reversa de 019: quita las reglas de atenuación y el motivo de los descartes (los descartes en sí se conservan).

BEGIN;

DROP TABLE IF EXISTS learning_runs;
DROP TABLE IF EXISTS attenuation_rules;
ALTER TABLE events DROP CONSTRAINT IF EXISTS ck_events_discard_reason;
ALTER TABLE events DROP COLUMN IF EXISTS discard_reason;

COMMIT;
