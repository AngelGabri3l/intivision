-- Reversa de 024: quita la verificación en 2 pasos (las cuentas vuelven a entrar solo con contraseña).

BEGIN;

DROP TRIGGER IF EXISTS tr_olvidar_dispositivos ON users;
DROP FUNCTION IF EXISTS fn_olvidar_dispositivos();
DROP TABLE IF EXISTS trusted_devices;
DROP TABLE IF EXISTS mfa_pending;
DROP TABLE IF EXISTS mfa_recovery_codes;
ALTER TABLE users DROP COLUMN IF EXISTS totp_secret_enc, DROP COLUMN IF EXISTS totp_pending_enc, DROP COLUMN IF EXISTS totp_enabled_at,
                  DROP COLUMN IF EXISTS totp_last_step, DROP COLUMN IF EXISTS mfa_deadline;

COMMIT;
