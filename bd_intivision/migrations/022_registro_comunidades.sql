-- 022 · Registro de comunidades por cuenta propia: estado (pendiente de pago, activa, suspendida), tipo (hogar, cuadra, condominio)
-- y límites iniciales. Las comunidades que ya existen quedan ACTIVAS y sin límites. Incluye los distritos de Lima Metropolitana y
-- Callao (ubigeo del INEI) para elegirlos en el formulario. Es idempotente. La reversa es 022_registro_comunidades_rollback.sql.

BEGIN;

ALTER TABLE communities
    ADD COLUMN IF NOT EXISTS status           text        NOT NULL DEFAULT 'activa',
    ADD COLUMN IF NOT EXISTS kind             text        NOT NULL DEFAULT 'cuadra',
    ADD COLUMN IF NOT EXISTS self_registered  boolean     NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS activated_at     timestamptz,
    ADD COLUMN IF NOT EXISTS suspended_at     timestamptz,
    ADD COLUMN IF NOT EXISTS max_edge_devices integer,                 -- NULL = sin límite (las comunidades creadas por soporte)
    ADD COLUMN IF NOT EXISTS max_people       integer;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_communities_status') THEN
        ALTER TABLE communities ADD CONSTRAINT ck_communities_status CHECK (status IN ('pendiente_pago', 'activa', 'suspendida'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_communities_kind') THEN
        ALTER TABLE communities ADD CONSTRAINT ck_communities_kind CHECK (kind IN ('hogar', 'cuadra', 'condominio'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_communities_limits') THEN
        ALTER TABLE communities ADD CONSTRAINT ck_communities_limits
            CHECK ((max_edge_devices IS NULL OR max_edge_devices BETWEEN 1 AND 50) AND (max_people IS NULL OR max_people BETWEEN 1 AND 5000));
    END IF;
END $$;

INSERT INTO districts (ubigeo, department, province, name) VALUES
    ('150101', 'Lima', 'Lima', 'Lima'),
    ('150102', 'Lima', 'Lima', 'Ancón'),
    ('150103', 'Lima', 'Lima', 'Ate'),
    ('150104', 'Lima', 'Lima', 'Barranco'),
    ('150105', 'Lima', 'Lima', 'Breña'),
    ('150106', 'Lima', 'Lima', 'Carabayllo'),
    ('150107', 'Lima', 'Lima', 'Chaclacayo'),
    ('150108', 'Lima', 'Lima', 'Chorrillos'),
    ('150109', 'Lima', 'Lima', 'Cieneguilla'),
    ('150110', 'Lima', 'Lima', 'Comas'),
    ('150111', 'Lima', 'Lima', 'El Agustino'),
    ('150112', 'Lima', 'Lima', 'Independencia'),
    ('150113', 'Lima', 'Lima', 'Jesús María'),
    ('150114', 'Lima', 'Lima', 'La Molina'),
    ('150115', 'Lima', 'Lima', 'La Victoria'),
    ('150116', 'Lima', 'Lima', 'Lince'),
    ('150117', 'Lima', 'Lima', 'Los Olivos'),
    ('150118', 'Lima', 'Lima', 'Lurigancho'),
    ('150119', 'Lima', 'Lima', 'Lurín'),
    ('150120', 'Lima', 'Lima', 'Magdalena del Mar'),
    ('150121', 'Lima', 'Lima', 'Pueblo Libre'),
    ('150122', 'Lima', 'Lima', 'Miraflores'),
    ('150123', 'Lima', 'Lima', 'Pachacámac'),
    ('150124', 'Lima', 'Lima', 'Pucusana'),
    ('150125', 'Lima', 'Lima', 'Puente Piedra'),
    ('150126', 'Lima', 'Lima', 'Punta Hermosa'),
    ('150127', 'Lima', 'Lima', 'Punta Negra'),
    ('150128', 'Lima', 'Lima', 'Rímac'),
    ('150129', 'Lima', 'Lima', 'San Bartolo'),
    ('150130', 'Lima', 'Lima', 'San Borja'),
    ('150131', 'Lima', 'Lima', 'San Isidro'),
    ('150132', 'Lima', 'Lima', 'San Juan de Lurigancho'),
    ('150133', 'Lima', 'Lima', 'San Juan de Miraflores'),
    ('150134', 'Lima', 'Lima', 'San Luis'),
    ('150135', 'Lima', 'Lima', 'San Martín de Porres'),
    ('150136', 'Lima', 'Lima', 'San Miguel'),
    ('150137', 'Lima', 'Lima', 'Santa Anita'),
    ('150138', 'Lima', 'Lima', 'Santa María del Mar'),
    ('150139', 'Lima', 'Lima', 'Santa Rosa'),
    ('150140', 'Lima', 'Lima', 'Santiago de Surco'),
    ('150141', 'Lima', 'Lima', 'Surquillo'),
    ('150142', 'Lima', 'Lima', 'Villa El Salvador'),
    ('150143', 'Lima', 'Lima', 'Villa María del Triunfo'),
    ('070101', 'Callao', 'Callao', 'Callao'),
    ('070102', 'Callao', 'Callao', 'Bellavista'),
    ('070103', 'Callao', 'Callao', 'Carmen de la Legua Reynoso'),
    ('070104', 'Callao', 'Callao', 'La Perla'),
    ('070105', 'Callao', 'Callao', 'La Punta'),
    ('070106', 'Callao', 'Callao', 'Ventanilla'),
    ('070107', 'Callao', 'Callao', 'Mi Perú')
ON CONFLICT (ubigeo) DO NOTHING;

COMMIT;
