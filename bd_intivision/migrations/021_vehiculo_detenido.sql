-- 021 · Señal «vehículo detenido» (sin placas). Es idempotente. La reversa es 021_vehiculo_detenido_rollback.sql.

BEGIN;

INSERT INTO signals (code, description) VALUES ('vehicle_stopped', 'Vehículo detenido') ON CONFLICT (code) DO NOTHING;

COMMIT;
