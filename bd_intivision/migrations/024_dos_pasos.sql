-- 024 · Verificación en 2 pasos con app autenticadora (TOTP, RFC 6238), códigos de recuperación y dispositivos de confianza (30 días).
-- La clave de la app se guarda CIFRADA (MFA_CLAVE en el .env); los códigos de recuperación y los dispositivos, solo como hash.
-- Un disparador borra los dispositivos de confianza al cambiar la contraseña, al dejar la cuenta de estar activa o al cambiar
-- la clave de la app. Los administradores que ya existen tienen 14 días desde hoy para activarla. Es idempotente.
-- La reversa es 024_dos_pasos_rollback.sql.

BEGIN;

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS totp_secret_enc  text,          -- clave de la app, cifrada
    ADD COLUMN IF NOT EXISTS totp_pending_enc text,          -- clave en preparación (aún sin confirmar)
    ADD COLUMN IF NOT EXISTS totp_enabled_at  timestamptz,
    ADD COLUMN IF NOT EXISTS totp_last_step   bigint,        -- último código aceptado: ninguno se acepta dos veces
    ADD COLUMN IF NOT EXISTS mfa_deadline     timestamptz;   -- administradores: hasta cuándo pueden entrar sin activarla

CREATE TABLE IF NOT EXISTS mfa_recovery_codes (
    id         bigserial   PRIMARY KEY,
    user_id    uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    code_hash  text        NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    used_at    timestamptz
);
CREATE INDEX IF NOT EXISTS ix_mfa_codes_user ON mfa_recovery_codes (user_id) WHERE used_at IS NULL;

-- Entre la contraseña y el código: un paso pendiente de 5 minutos y 5 intentos, que NO es una sesión.
CREATE TABLE IF NOT EXISTS mfa_pending (
    token_hash text        PRIMARY KEY,
    user_id    uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    attempts   integer     NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS trusted_devices (
    id           bigserial   PRIMARY KEY,
    user_id      uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    token_hash   text        NOT NULL UNIQUE,
    label        text        NOT NULL DEFAULT 'Dispositivo',
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,                       -- 30 días fijos desde que se verificó: no se renueva con el uso
    last_used_at timestamptz
);
CREATE INDEX IF NOT EXISTS ix_trusted_devices_user ON trusted_devices (user_id);

CREATE OR REPLACE FUNCTION fn_olvidar_dispositivos() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.password_hash IS DISTINCT FROM OLD.password_hash
       OR (NEW.status IS DISTINCT FROM OLD.status AND NEW.status <> 'active')
       OR NEW.totp_secret_enc IS DISTINCT FROM OLD.totp_secret_enc THEN
        DELETE FROM trusted_devices WHERE user_id = NEW.id;
        DELETE FROM mfa_pending WHERE user_id = NEW.id;
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS tr_olvidar_dispositivos ON users;
CREATE TRIGGER tr_olvidar_dispositivos AFTER UPDATE OF password_hash, status, totp_secret_enc ON users
    FOR EACH ROW EXECUTE FUNCTION fn_olvidar_dispositivos();

UPDATE users SET mfa_deadline = now() + interval '14 days'
WHERE role = 'community_admin' AND mfa_deadline IS NULL AND totp_enabled_at IS NULL;

COMMIT;
