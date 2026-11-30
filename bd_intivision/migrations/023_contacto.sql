-- 023 · Solicitudes de contacto que llegan desde la landing. Se guardan 180 días y luego se borran solas.
-- No se guarda la IP aquí (los frenos contra el abuso usan el registro de auditoría). Es idempotente. Reversa: 023_contacto_rollback.sql.

BEGIN;

CREATE TABLE IF NOT EXISTS contact_requests (
    id            bigserial   PRIMARY KEY,
    created_at    timestamptz NOT NULL DEFAULT now(),
    nombre        text        NOT NULL CHECK (length(nombre) BETWEEN 2 AND 80),
    distrito      text        CHECK (distrito IS NULL OR length(distrito) <= 60),
    casas         integer     CHECK (casas IS NULL OR casas BETWEEN 1 AND 5000),
    telefono      text        CHECK (telefono IS NULL OR length(telefono) <= 20),
    correo        text        CHECK (correo IS NULL OR length(correo) <= 254),
    tipo          text        CHECK (tipo IS NULL OR length(tipo) <= 40),
    tiene_camaras boolean,
    CONSTRAINT ck_contacto_medio CHECK (telefono IS NOT NULL OR correo IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS ix_contact_requests_fecha ON contact_requests (created_at);

COMMIT;
