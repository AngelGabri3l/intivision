

CREATE TABLE plans (
    code            text     PRIMARY KEY,
    name            text     NOT NULL,
    price_pen_cents integer  NOT NULL CHECK (price_pen_cents >= 0),
    billing_period  text     NOT NULL DEFAULT 'month' CHECK (billing_period IN ('month', 'year')),
    live_view       boolean  NOT NULL DEFAULT true,
    ai_detection    boolean  NOT NULL DEFAULT false,
    realtime_alerts boolean  NOT NULL DEFAULT false,
    highlight_clips boolean  NOT NULL DEFAULT false,
    event_history   boolean  NOT NULL DEFAULT false,
    storage_gb      smallint NOT NULL DEFAULT 0,
    max_cameras     smallint,                 -- NULL = sin definir
    is_active       boolean  NOT NULL DEFAULT true,
    weapon_detection boolean NOT NULL DEFAULT false,   -- detección de posibles armas
    high_precision   boolean NOT NULL DEFAULT false,   -- modelo de detección más preciso
    clip_seconds    smallint NOT NULL DEFAULT 0 CONSTRAINT ck_plans_clip_seconds CHECK (clip_seconds BETWEEN 0 AND 60),        -- 0 = sin clip
    retention_days  smallint NOT NULL DEFAULT 7 CONSTRAINT ck_plans_retention_days CHECK (retention_days BETWEEN 1 AND 3650), -- días de fotos y clips
    weekly_report   boolean  NOT NULL DEFAULT false,  -- resumen semanal por Telegram
    evidence_export boolean  NOT NULL DEFAULT false   -- descarga de evidencia con huella SHA-256
);
INSERT INTO plans (code, name, price_pen_cents, live_view, ai_detection, realtime_alerts, highlight_clips, event_history, storage_gb,
                   weapon_detection, high_precision, clip_seconds, retention_days, weekly_report, evidence_export)
VALUES ('base',    'Plan Base',    1490,  true, true, true, false, true, 0,  false, false, 0,  7,  false, false),
       ('premium', 'Plan Premium', 10990, true, true, true, true,  true, 50, true,  true,  20, 90, true,  true);

CREATE TABLE districts (
    ubigeo     char(6) PRIMARY KEY,
    department text    NOT NULL,
    province   text    NOT NULL,
    name       text    NOT NULL
);


CREATE TABLE communities (
    id              uuid         PRIMARY KEY DEFAULT gen_random_uuid(),
    name            text         NOT NULL,
    slug            text         NOT NULL UNIQUE,
    district_ubigeo char(6)      NOT NULL REFERENCES districts (ubigeo),
    address_ref     text,
    center_lat      numeric(9,6) CHECK (center_lat BETWEEN -90  AND 90),
    center_lng      numeric(9,6) CHECK (center_lng BETWEEN -180 AND 180),
    settings        jsonb        NOT NULL DEFAULT '{}'::jsonb,
    media_key_ref   text,                      
    is_active       boolean      NOT NULL DEFAULT true,
    created_at      timestamptz  NOT NULL DEFAULT now(),
    plan_code       text         NOT NULL DEFAULT 'base' REFERENCES plans (code)   -- plan de la comunidad (cobro agrupado)
);
CREATE INDEX ix_communities_district ON communities (district_ubigeo);

CREATE TABLE users (
    id              uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    community_id    uuid        NOT NULL REFERENCES communities (id),
    role            text        NOT NULL DEFAULT 'resident'
                                CHECK (role IN ('resident', 'community_admin')),
    full_name       text        NOT NULL,
    email           text,
    phone           text,
    password_hash   text        NOT NULL,       -- argon2 o bcrypt, nunca texto plano
    status          text        NOT NULL DEFAULT 'active'
                                CHECK (status IN ('active', 'suspended', 'canceled')),
    failed_attempts smallint    NOT NULL DEFAULT 0,
    locked_until    timestamptz,
    last_login_at   timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    CHECK (email IS NOT NULL OR phone IS NOT NULL),
    CONSTRAINT ux_users_id_community UNIQUE (id, community_id)   -- habilita las FK compuestas
);
CREATE UNIQUE INDEX ux_users_email ON users (lower(email)) WHERE email IS NOT NULL;
CREATE UNIQUE INDEX ux_users_phone ON users (phone)        WHERE phone IS NOT NULL;
CREATE INDEX ix_users_community_role ON users (community_id, role);


CREATE TABLE subscriptions (
    id                   uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id              uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    plan_code            text        NOT NULL REFERENCES plans (code),
    status               text        NOT NULL DEFAULT 'active'
                                     CHECK (status IN ('trialing', 'active', 'past_due', 'canceled')),
    current_period_start timestamptz,
    current_period_end   timestamptz,
    cancel_at_period_end boolean     NOT NULL DEFAULT false,
    provider             text,
    provider_ref         text,
    created_at           timestamptz NOT NULL DEFAULT now(),
    canceled_at          timestamptz
);
CREATE UNIQUE INDEX ux_one_live_subscription
    ON subscriptions (user_id) WHERE status IN ('trialing', 'active', 'past_due');

-- Celulares donde el usuario tiene la app (token de notificaciones push).
CREATE TABLE devices (
    id           uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id      uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    platform     text        NOT NULL CHECK (platform IN ('ios', 'android')),
    push_token   text        UNIQUE,
    app_version  text,
    last_seen_at timestamptz,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_devices_user ON devices (user_id);

-- Sesiones de la app. Se guarda el hash del token de refresco, nunca el token.
CREATE TABLE sessions (
    id         uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    device_id  uuid        REFERENCES devices (id) ON DELETE SET NULL,
    token_hash text        NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    ip         inet,
    user_agent text
);
CREATE INDEX ix_sessions_user ON sessions (user_id);


CREATE TABLE edge_devices (
    id           uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    community_id uuid        NOT NULL REFERENCES communities (id) ON DELETE CASCADE,
    name         text        NOT NULL,
    token_hash   text        NOT NULL UNIQUE,    -- hash del token; nunca el token
    status       text        NOT NULL DEFAULT 'pending'
                             CHECK (status IN ('pending', 'active', 'revoked')),
    version      text,
    last_seen_at timestamptz,
    host_stats       jsonb,          -- H13: lo último que reportó de CPU y memoria
    host_reported_at timestamptz,    -- H13: cuándo lo reportó
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (community_id, name),
    CONSTRAINT ux_edge_id_community UNIQUE (id, community_id)
);

-- Las cámaras tal como las ve cada mini PC (USB, IP, ONVIF). El administrador las asigna a un vecino o a una
-- zona común: al asignar se crea la fila de cameras que apunta aquí con source_id. (Migración 001, H4.)
CREATE TABLE camera_sources (
    id             uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    community_id   uuid        NOT NULL,
    edge_device_id uuid        NOT NULL,
    device_key     text        NOT NULL CHECK (char_length(device_key) BETWEEN 1 AND 300),
    kind           text        NOT NULL CHECK (kind IN ('usb', 'rtsp', 'onvif')),
    label          text        NOT NULL CHECK (char_length(label) BETWEEN 1 AND 200),
    state          text        NOT NULL CHECK (state IN ('available', 'disconnected', 'error')),
    caps           jsonb       NOT NULL DEFAULT '{}'::jsonb,   -- solo formatos y resolución máxima
    address        text,                                       -- IP o nombre del equipo (nunca una URL)
    detail         text,
    first_seen_at  timestamptz NOT NULL DEFAULT now(),
    last_seen_at   timestamptz,                                -- la última vez que la mini PC la vio disponible
    reported_at    timestamptz NOT NULL DEFAULT now(),         -- el último inventario que la mencionó
    UNIQUE (edge_device_id, device_key),
    CONSTRAINT ux_sources_id_community UNIQUE (id, community_id),
    FOREIGN KEY (edge_device_id, community_id)
        REFERENCES edge_devices (id, community_id) ON DELETE CASCADE
);
CREATE INDEX ix_sources_edge ON camera_sources (edge_device_id);

CREATE TABLE cameras (
    id                uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    community_id      uuid        NOT NULL REFERENCES communities (id) ON DELETE CASCADE,
    edge_device_id    uuid,
    user_id           uuid,
    kind              text        NOT NULL DEFAULT 'private' CHECK (kind IN ('private', 'common')),
    name              text        NOT NULL,
    place             text,                     -- ej. "Puerta principal"
    source_type       text        NOT NULL DEFAULT 'rtsp'
                                  CHECK (source_type IN ('rtsp', 'browser', 'file')),
    stream_secret_enc bytea,
    restricted_zone   jsonb,                    -- polígono en píxeles a 640 px de ancho
    admin_can_view    boolean     NOT NULL DEFAULT true,
    is_active         boolean     NOT NULL DEFAULT true,
    last_seen_at      timestamptz,
    created_at        timestamptz NOT NULL DEFAULT now(),
    source_id           uuid,                   -- la fuente de la mini PC de la que viene (H4)
    offline_notified_at timestamptz,            -- cuándo se avisó de que dejó de dar señal (H4)
    lat                 double precision,       -- ubicación exacta de la cámara (H8, migración 005); la fija su dueño o el administrador
    lng                 double precision,
    location_accuracy_m integer,
    location_set_at     timestamptz,
    location_set_by     uuid REFERENCES users (id) ON DELETE SET NULL,
    map_visible         boolean     NOT NULL DEFAULT false,   -- consentimiento del dueño para verla en el mapa del administrador
    map_visible_at      timestamptz,
    UNIQUE (community_id, name),
    CONSTRAINT ux_cameras_id_community UNIQUE (id, community_id),
    CONSTRAINT ux_cameras_source UNIQUE (source_id),
    CHECK ((kind = 'private' AND user_id IS NOT NULL) OR (kind = 'common' AND user_id IS NULL)),
    CONSTRAINT ck_cameras_ubicacion CHECK (
        (lat IS NULL) = (lng IS NULL)
        AND (lat IS NULL OR (lat BETWEEN -90 AND 90 AND lng BETWEEN -180 AND 180))
        AND (location_accuracy_m IS NULL OR location_accuracy_m BETWEEN 0 AND 100000)
        AND (map_visible = false OR lat IS NOT NULL)),
    FOREIGN KEY (user_id, community_id)
        REFERENCES users (id, community_id) ON DELETE CASCADE,
    FOREIGN KEY (edge_device_id, community_id)
        REFERENCES edge_devices (id, community_id) ON DELETE SET NULL (edge_device_id),
    CONSTRAINT fk_cameras_source FOREIGN KEY (source_id, community_id)
        REFERENCES camera_sources (id, community_id) ON DELETE SET NULL (source_id)
);
CREATE INDEX ix_cameras_user ON cameras (user_id);
CREATE INDEX ix_cameras_watch ON cameras (last_seen_at) WHERE is_active AND edge_device_id IS NOT NULL;


CREATE TABLE events (
    id           bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    community_id uuid        NOT NULL REFERENCES communities (id) ON DELETE CASCADE,
    user_id      uuid,
    camera_id    uuid,
    source       text        NOT NULL DEFAULT 'edge'
                             CHECK (source IN ('edge', 'browser', 'video')),
    level        text        NOT NULL CHECK (level IN ('BAJO', 'MEDIO', 'ALTO')),
    score        smallint    NOT NULL,
    people_count smallint    NOT NULL DEFAULT 0,
    status       text        NOT NULL DEFAULT 'sin verificar'
                             CHECK (status IN ('sin verificar', 'verificado', 'falsa alarma')),
    video_time_s numeric(10,2),
    occurred_at  timestamptz NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    reviewed_by  uuid,                          -- quién revisó el evento (H6)
    reviewed_at  timestamptz,
    edge_event_id uuid,                         -- el id que le pone la mini PC: evita duplicados al reenviar (H2)
    escalate_at  timestamptz,                   -- cuándo se escala una alerta que nadie revisó; no nulo = está (o estuvo) en revisión (H6)
    escalated_at timestamptz,                   -- cuándo se escaló (una sola vez) (H6)
    CONSTRAINT ux_events_id_community UNIQUE (id, community_id),
    FOREIGN KEY (user_id, community_id)
        REFERENCES users (id, community_id) ON DELETE CASCADE,
    FOREIGN KEY (camera_id, community_id)
        REFERENCES cameras (id, community_id) ON DELETE SET NULL (camera_id),
    CONSTRAINT fk_events_reviewed_by FOREIGN KEY (reviewed_by, community_id)
        REFERENCES users (id, community_id) ON DELETE SET NULL (reviewed_by)
);
CREATE INDEX ix_events_community_time ON events (community_id, occurred_at DESC);
CREATE INDEX ix_events_user_time      ON events (user_id, occurred_at DESC);
CREATE INDEX ix_events_camera_time    ON events (camera_id, occurred_at DESC);
CREATE UNIQUE INDEX ux_events_edge_event ON events (community_id, edge_event_id) WHERE edge_event_id IS NOT NULL;
CREATE INDEX ix_events_pending_review ON events (community_id, escalate_at)
    WHERE escalate_at IS NOT NULL AND status = 'sin verificar';

CREATE TABLE media_files (
    id           uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    community_id uuid        NOT NULL REFERENCES communities (id) ON DELETE CASCADE,
    user_id      uuid,
    camera_id    uuid,
    event_id     bigint,
    kind         text        NOT NULL CHECK (kind IN ('image', 'clip')),
    is_highlight boolean     NOT NULL DEFAULT false,   -- "clip destacado"
    storage_key  text        NOT NULL UNIQUE,
    size_bytes   bigint      NOT NULL CHECK (size_bytes >= 0),
    duration_s   numeric(8,2),
    sha256       text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz,
    FOREIGN KEY (user_id, community_id)
        REFERENCES users (id, community_id) ON DELETE CASCADE,
    FOREIGN KEY (camera_id, community_id)
        REFERENCES cameras (id, community_id) ON DELETE SET NULL (camera_id),
    FOREIGN KEY (event_id, community_id)
        REFERENCES events (id, community_id) ON DELETE CASCADE
);
CREATE INDEX ix_media_user_time      ON media_files (user_id, created_at DESC);
CREATE INDEX ix_media_community_time ON media_files (community_id, created_at DESC);
CREATE INDEX ix_media_event          ON media_files (event_id);
CREATE UNIQUE INDEX ux_media_clip_event  ON media_files (event_id) WHERE kind = 'clip';   -- un solo clip por evento


CREATE TABLE signals (
    code        text PRIMARY KEY,
    description text NOT NULL
);
INSERT INTO signals (code, description) VALUES
    ('person_present',     'Persona detectada'),
    ('in_restricted_zone', 'En zona restringida'),
    ('sensitive_hour',     'Horario sensible'),
    ('loitering',          'Merodeo'),
    ('group',              'Grupo de personas'),
    ('proximity',          'Cercanía entre personas'),
    ('climbing',           'Trepando'),
    ('fallen',             'Persona en el suelo'),
    ('hands_up',           'Posible asalto (manos arriba)'),
    ('weapon',             'Posible arma');

CREATE TABLE event_signals (
    event_id    bigint NOT NULL REFERENCES events (id)    ON DELETE CASCADE,
    signal_code text   NOT NULL REFERENCES signals (code),
    detail      text,
    PRIMARY KEY (event_id, signal_code)
);
CREATE INDEX ix_event_signals_code ON event_signals (signal_code);


CREATE TABLE notification_channels (
    id              uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         uuid        REFERENCES users (id)       ON DELETE CASCADE,
    community_id    uuid        REFERENCES communities (id) ON DELETE CASCADE,
    kind            text        NOT NULL CHECK (kind IN ('push', 'telegram')),
    device_id       uuid        REFERENCES devices (id) ON DELETE CASCADE,
    chat_id         text,                      -- Telegram: ID del chat (persona o grupo)
    token_encrypted bytea,                     -- opcional: bot propio del cliente, cifrado
    link_code_hash  text,                      -- hash del código de vinculación
    link_expires_at timestamptz,               -- vencimiento del código
    min_level       text        NOT NULL DEFAULT 'MEDIO' CHECK (min_level IN ('MEDIO', 'ALTO')),
    is_active       boolean     NOT NULL DEFAULT true,
    verified_at     timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    CHECK ((user_id IS NOT NULL)::int + (community_id IS NOT NULL)::int = 1),
    CHECK (
        (kind = 'push'     AND user_id IS NOT NULL AND device_id IS NOT NULL) OR
        (kind = 'telegram' AND (chat_id IS NOT NULL OR link_code_hash IS NOT NULL))
    )
);
CREATE INDEX ix_channels_user      ON notification_channels (user_id);
CREATE INDEX ix_channels_community ON notification_channels (community_id);
CREATE UNIQUE INDEX ux_channels_telegram_chat
    ON notification_channels (chat_id) WHERE kind = 'telegram' AND chat_id IS NOT NULL;
CREATE UNIQUE INDEX ux_channels_link_code
    ON notification_channels (link_code_hash) WHERE link_code_hash IS NOT NULL;

-- Cada intento de envío. Si falla, el evento ya está guardado.
CREATE TABLE alert_deliveries (
    id         bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id   bigint      NOT NULL REFERENCES events (id) ON DELETE CASCADE,
    channel_id uuid        NOT NULL REFERENCES notification_channels (id) ON DELETE CASCADE,
    status     text        NOT NULL DEFAULT 'pending'
                           CHECK (status IN ('pending', 'sent', 'failed')),
    attempts   smallint    NOT NULL DEFAULT 0,
    last_error text,
    sent_at    timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    audience   text        NOT NULL DEFAULT 'normal',   -- a quién iba: normal, review (administradores, con botones), broadcast, escalated (H6)
    telegram_message_id bigint,                         -- el mensaje enviado, para actualizarlo al revisar la alerta (H6)
    has_photo  boolean     NOT NULL DEFAULT false,
    clip_status   text,                                 -- el clip del evento como respuesta al aviso (Premium)
    clip_attempts smallint NOT NULL DEFAULT 0,
    CONSTRAINT ck_alert_deliveries_audience CHECK (audience IN ('normal', 'review', 'broadcast', 'escalated')),
    CONSTRAINT ck_alert_deliveries_clip CHECK (clip_status IS NULL OR clip_status IN ('pendiente', 'enviado', 'error', 'omitido'))
);
CREATE INDEX ix_alert_deliveries_event ON alert_deliveries (event_id);
CREATE INDEX ix_deliveries_clip ON alert_deliveries (id) WHERE clip_status = 'pendiente';
CREATE INDEX ix_deliveries_open
    ON alert_deliveries (status, created_at) WHERE status <> 'sent';

CREATE TABLE staff_users (
    id            uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    email         text        NOT NULL,
    full_name     text        NOT NULL,
    password_hash text        NOT NULL,
    role          text        NOT NULL CHECK (role IN ('support', 'billing', 'admin')),
    is_active     boolean     NOT NULL DEFAULT true,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX ux_staff_email ON staff_users (lower(email));

CREATE TABLE support_access_grants (
    id         uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    uuid        NOT NULL REFERENCES users (id)       ON DELETE CASCADE,
    staff_id   uuid        NOT NULL REFERENCES staff_users (id) ON DELETE CASCADE,
    scope      text        NOT NULL DEFAULT 'metadata' CHECK (scope IN ('metadata', 'media')),
    reason     text        NOT NULL,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_support_grants_user ON support_access_grants (user_id, expires_at DESC);

CREATE TABLE audit_log (
    id              bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor_type      text        NOT NULL CHECK (actor_type IN ('user', 'staff', 'edge', 'system')),
    actor_id        uuid,
    community_id    uuid        REFERENCES communities (id) ON DELETE SET NULL,
    subject_user_id uuid        REFERENCES users (id)       ON DELETE SET NULL,
    action          text        NOT NULL,
    entity          text,
    entity_id       text,
    ip              inet,
    meta            jsonb       NOT NULL DEFAULT '{}'::jsonb,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_audit_community_time ON audit_log (community_id, created_at DESC);
CREATE INDEX ix_audit_subject_time   ON audit_log (subject_user_id, created_at DESC);
CREATE INDEX ix_audit_actor_time     ON audit_log (actor_type, actor_id, created_at DESC);



CREATE VIEW v_user_storage AS
SELECT u.id AS user_id,
       p.code AS plan_code,
       coalesce(sum(m.size_bytes), 0)             AS used_bytes,
       p.storage_gb::bigint * 1024 * 1024 * 1024  AS quota_bytes
FROM users u
JOIN subscriptions s ON s.user_id = u.id
                    AND s.status IN ('trialing', 'active', 'past_due')
JOIN plans p ON p.code = s.plan_code
LEFT JOIN media_files m ON m.user_id = u.id
GROUP BY u.id, p.code, p.storage_gb;


CREATE VIEW v_community_day_stats AS
SELECT e.community_id,
       (e.occurred_at AT TIME ZONE 'America/Lima')::date AS day,
       e.level,
       count(*) AS events
FROM events e
GROUP BY e.community_id, 2, e.level;

CREATE VIEW v_district_hour_stats AS
SELECT c.district_ubigeo,
       extract(isodow FROM e.occurred_at AT TIME ZONE 'America/Lima')::int AS weekday,
       extract(hour   FROM e.occurred_at AT TIME ZONE 'America/Lima')::int AS hour,
       e.level,
       count(*)                      AS events,
       count(DISTINCT e.community_id) AS communities
FROM events e
JOIN communities c ON c.id = e.community_id
GROUP BY c.district_ubigeo, 2, 3, e.level
HAVING count(DISTINCT e.community_id) >= 3;

CREATE VIEW v_district_signal_stats AS
SELECT c.district_ubigeo,
       es.signal_code,
       count(*)                      AS occurrences,
       count(DISTINCT e.community_id) AS communities
FROM event_signals es
JOIN events e      ON e.id = es.event_id
JOIN communities c ON c.id = e.community_id
GROUP BY c.district_ubigeo, es.signal_code
HAVING count(DISTINCT e.community_id) >= 3;

CREATE VIEW v_community_map AS
SELECT c.id AS community_id,
       c.name,
       c.district_ubigeo,
       c.center_lat,
       c.center_lng,
       count(e.id) FILTER (WHERE e.level = 'ALTO')  AS high_30d,
       count(e.id) FILTER (WHERE e.level = 'MEDIO') AS medium_30d
FROM communities c
LEFT JOIN events e ON e.community_id = c.id
                  AND e.occurred_at >= now() - interval '30 days'
GROUP BY c.id;

-- ------------------------------------------------------------------ 011 · pagos y suscripciones (igual que la migración 011)
-- Precios de equilibrio de mercado (soles con IGV, mensual)
ALTER TABLE plans ADD COLUMN IF NOT EXISTS community_price_pen_cents integer NOT NULL DEFAULT 0;   -- Premium de toda la comunidad
UPDATE plans SET price_pen_cents = 1990, community_price_pen_cents = 0     WHERE code = 'base';
UPDATE plans SET price_pen_cents = 3990, community_price_pen_cents = 29900 WHERE code = 'premium';

-- Tarjetas guardadas (solo marca y últimos 4 dígitos: el número nunca se guarda)
CREATE TABLE IF NOT EXISTS payment_methods (
    id           text        PRIMARY KEY,                       -- pm_test_...
    user_id      uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    brand        text        NOT NULL,
    last4        char(4)     NOT NULL,
    exp_month    smallint    NOT NULL CHECK (exp_month BETWEEN 1 AND 12),
    exp_year     smallint    NOT NULL CHECK (exp_year BETWEEN 2000 AND 2100),
    test_behavior text       NOT NULL DEFAULT 'ok',             -- tarjetas de prueba: 'ok' o 'falla_renovacion'
    created_at   timestamptz NOT NULL DEFAULT now()
);

-- Sesiones de pago (como Checkout Session de Stripe)
CREATE TABLE IF NOT EXISTS checkout_sessions (
    id           text        PRIMARY KEY,                       -- cs_test_...
    user_id      uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    community_id uuid        NOT NULL REFERENCES communities (id) ON DELETE CASCADE,
    scope        text        NOT NULL CHECK (scope IN ('vivienda', 'comunidad')),
    plan_code    text        NOT NULL REFERENCES plans (code),
    amount_cents integer     NOT NULL CHECK (amount_cents > 0),
    currency     char(3)     NOT NULL DEFAULT 'PEN',
    status       text        NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'complete', 'expired')),
    payment_id   text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL DEFAULT now() + interval '30 minutes',
    completed_at timestamptz
);

-- Cobros (como Payment Intent de Stripe)
CREATE TABLE IF NOT EXISTS payments (
    id             text        PRIMARY KEY,                     -- pi_test_...
    user_id        uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    community_id   uuid        NOT NULL REFERENCES communities (id) ON DELETE CASCADE,
    scope          text        NOT NULL CHECK (scope IN ('vivienda', 'comunidad')),
    plan_code      text        NOT NULL REFERENCES plans (code),
    kind           text        NOT NULL CHECK (kind IN ('alta', 'renovacion')),
    amount_cents   integer     NOT NULL CHECK (amount_cents > 0),
    currency       char(3)     NOT NULL DEFAULT 'PEN',
    status         text        NOT NULL CHECK (status IN ('requires_action', 'succeeded', 'failed', 'canceled')),
    failure_code   text,
    failure_message text,
    payment_method_id text,
    card_brand     text,
    card_last4     char(4),
    receipt_number text        UNIQUE,                          -- B001-00000001 (boleta simulada)
    created_at     timestamptz NOT NULL DEFAULT now(),
    paid_at        timestamptz
);
CREATE INDEX IF NOT EXISTS ix_payments_user ON payments (user_id, created_at DESC);
CREATE SEQUENCE IF NOT EXISTS receipt_seq;

-- Eventos de la pasarela (como los webhooks de Stripe), firmados y registrados una sola vez
CREATE TABLE IF NOT EXISTS payment_events (
    id           text        PRIMARY KEY,                       -- evt_test_...
    type         text        NOT NULL,
    data         jsonb       NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    processed_at timestamptz
);

-- Suscripción de la vivienda: qué pasa al final del período y la renovación
ALTER TABLE subscriptions
    ADD COLUMN IF NOT EXISTS scheduled_action  text,
    ADD COLUMN IF NOT EXISTS payment_method_id text,
    ADD COLUMN IF NOT EXISTS renewal_attempts  smallint NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS next_retry_at     timestamptz;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_subscriptions_scheduled') THEN
        ALTER TABLE subscriptions ADD CONSTRAINT ck_subscriptions_scheduled
            CHECK (scheduled_action IS NULL OR scheduled_action IN ('bajar_a_base', 'dar_de_baja'));
    END IF;
END $$;

-- Suscripción Premium de toda la comunidad (la paga el administrador)
CREATE TABLE IF NOT EXISTS community_subscriptions (
    id                   uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    community_id         uuid        NOT NULL REFERENCES communities (id) ON DELETE CASCADE,
    paid_by              uuid        REFERENCES users (id) ON DELETE SET NULL,
    plan_code            text        NOT NULL REFERENCES plans (code),
    status               text        NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'past_due', 'canceled')),
    current_period_start timestamptz NOT NULL DEFAULT now(),
    current_period_end   timestamptz NOT NULL,
    cancel_at_period_end boolean     NOT NULL DEFAULT false,
    payment_method_id    text,
    renewal_attempts     smallint    NOT NULL DEFAULT 0,
    next_retry_at        timestamptz,
    created_at           timestamptz NOT NULL DEFAULT now(),
    canceled_at          timestamptz
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_one_live_community_subscription
    ON community_subscriptions (community_id) WHERE status IN ('active', 'past_due');

-- ------------------------------------------------------------------ 012 · Mercado Pago (igual que la migración 012)
ALTER TABLE checkout_sessions
    ADD COLUMN IF NOT EXISTS provider     text NOT NULL DEFAULT 'simulada',
    ADD COLUMN IF NOT EXISTS provider_ref text;                    -- id de la suscripción (preapproval) en Mercado Pago
ALTER TABLE payments
    ADD COLUMN IF NOT EXISTS provider     text NOT NULL DEFAULT 'simulada',
    ADD COLUMN IF NOT EXISTS provider_ref text;                    -- la suscripción de Mercado Pago a la que pertenece el cobro
ALTER TABLE community_subscriptions
    ADD COLUMN IF NOT EXISTS provider     text NOT NULL DEFAULT 'pasarela_simulada',
    ADD COLUMN IF NOT EXISTS provider_ref text;
CREATE INDEX IF NOT EXISTS ix_checkout_provider_ref ON checkout_sessions (provider_ref) WHERE provider_ref IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_payments_provider_ref ON payments (provider_ref) WHERE provider_ref IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_subscriptions_provider_ref ON subscriptions (provider_ref) WHERE provider_ref IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_community_subs_provider_ref ON community_subscriptions (provider_ref) WHERE provider_ref IS NOT NULL;

-- ------------------------------------------------------------------ 013 · recuperar la contraseña (igual que la migración 013)
CREATE TABLE IF NOT EXISTS password_resets (
    id           uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id      uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    token_hash   text        NOT NULL UNIQUE,                       -- sha256 del enlace
    channel      text        NOT NULL DEFAULT 'telegram' CHECK (channel IN ('telegram', 'soporte')),
    requested_ip inet,
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    used_at      timestamptz
);
CREATE INDEX IF NOT EXISTS ix_password_resets_user ON password_resets (user_id, created_at DESC);

-- ------------------------------------------------------------------ 014 · gestión de personas (igual que la migración 014)
-- Roles nuevos: guard (vigilante: zonas comunes) y family (familiar: lo que su vecino le comparte)
ALTER TABLE users DROP CONSTRAINT IF EXISTS users_role_check;
ALTER TABLE users ADD CONSTRAINT users_role_check CHECK (role IN ('resident', 'community_admin', 'guard', 'family'));
ALTER TABLE users ADD COLUMN IF NOT EXISTS sponsor_id uuid REFERENCES users (id) ON DELETE SET NULL;   -- el vecino de un familiar
ALTER TABLE users ADD COLUMN IF NOT EXISTS invited_by uuid REFERENCES users (id) ON DELETE SET NULL;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_users_family_sponsor') THEN
        ALTER TABLE users ADD CONSTRAINT ck_users_family_sponsor CHECK (role <> 'family' OR sponsor_id IS NOT NULL OR status <> 'active');
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS ix_users_sponsor ON users (sponsor_id) WHERE sponsor_id IS NOT NULL;

-- Cámaras que un vecino comparte con un familiar
CREATE TABLE IF NOT EXISTS camera_shares (
    camera_id  uuid        NOT NULL REFERENCES cameras (id) ON DELETE CASCADE,
    user_id    uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    granted_by uuid        REFERENCES users (id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (camera_id, user_id)
);
CREATE INDEX IF NOT EXISTS ix_camera_shares_user ON camera_shares (user_id);

-- Invitaciones: el enlace se guarda como huella SHA-256, vale 72 horas y se usa una vez
CREATE TABLE IF NOT EXISTS invitations (
    id               uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    community_id     uuid        NOT NULL REFERENCES communities (id) ON DELETE CASCADE,
    invited_by       uuid        REFERENCES users (id) ON DELETE SET NULL,
    role             text        NOT NULL CHECK (role IN ('resident', 'community_admin', 'guard', 'family')),
    full_name        text        NOT NULL CHECK (length(full_name) BETWEEN 1 AND 120),
    email            text,
    phone            text,
    sponsor_id       uuid        REFERENCES users (id) ON DELETE CASCADE,
    camera_ids       uuid[]      NOT NULL DEFAULT '{}',
    token_hash       text        NOT NULL UNIQUE,
    created_at       timestamptz NOT NULL DEFAULT now(),
    expires_at       timestamptz NOT NULL,
    accepted_at      timestamptz,
    accepted_user_id uuid        REFERENCES users (id) ON DELETE SET NULL,
    revoked_at       timestamptz,
    CONSTRAINT ck_invitations_contacto CHECK (email IS NOT NULL OR phone IS NOT NULL),
    CONSTRAINT ck_invitations_familia CHECK ((role = 'family') = (sponsor_id IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS ix_invitations_community ON invitations (community_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_invitations_sponsor ON invitations (sponsor_id) WHERE sponsor_id IS NOT NULL;

-- ------------------------------------------------------------------ 015 · descripción con IA (igual que la migración 015)
ALTER TABLE plans
    ADD COLUMN IF NOT EXISTS ai_description text    NOT NULL DEFAULT 'none',   -- none | short | detailed
    ADD COLUMN IF NOT EXISTS ai_daily_cap   integer NOT NULL DEFAULT 0;        -- descripciones por día y comunidad
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_plans_ai_description') THEN
        ALTER TABLE plans ADD CONSTRAINT ck_plans_ai_description CHECK (ai_description IN ('none', 'short', 'detailed'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_plans_ai_daily_cap') THEN
        ALTER TABLE plans ADD CONSTRAINT ck_plans_ai_daily_cap CHECK (ai_daily_cap BETWEEN 0 AND 100000);
    END IF;
END $$;
UPDATE plans SET ai_description = 'short',    ai_daily_cap = 20  WHERE code = 'base';
UPDATE plans SET ai_description = 'detailed', ai_daily_cap = 500 WHERE code = 'premium';

-- La descripción de cada evento
ALTER TABLE events
    ADD COLUMN IF NOT EXISTS ai_status       text,          -- pendiente | hecha | omitida | error
    ADD COLUMN IF NOT EXISTS ai_detail       text,          -- short | detailed
    ADD COLUMN IF NOT EXISTS ai_description  text,
    ADD COLUMN IF NOT EXISTS ai_sees_people  boolean,       -- false: la IA no ve personas (posible falsa alarma)
    ADD COLUMN IF NOT EXISTS ai_attempts     smallint NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS ai_described_at timestamptz;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_events_ai_status') THEN
        ALTER TABLE events ADD CONSTRAINT ck_events_ai_status CHECK (ai_status IS NULL OR ai_status IN ('pendiente', 'hecha', 'omitida', 'error'));
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS ix_events_ai_pendiente ON events (id) WHERE ai_status = 'pendiente';
CREATE INDEX IF NOT EXISTS ix_events_ai_busqueda ON events USING gin (to_tsvector('spanish', coalesce(ai_description, '')));

-- Envío por Telegram, como respuesta al aviso con foto
ALTER TABLE alert_deliveries
    ADD COLUMN IF NOT EXISTS desc_status   text,
    ADD COLUMN IF NOT EXISTS desc_attempts smallint NOT NULL DEFAULT 0;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_alert_deliveries_desc') THEN
        ALTER TABLE alert_deliveries ADD CONSTRAINT ck_alert_deliveries_desc
            CHECK (desc_status IS NULL OR desc_status IN ('pendiente', 'enviado', 'omitido', 'error'));
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS ix_deliveries_desc ON alert_deliveries (id) WHERE desc_status = 'pendiente';

-- El dueño (o el administrador, en zonas comunes) puede apagarla en una cámara
ALTER TABLE cameras ADD COLUMN IF NOT EXISTS ai_enabled boolean NOT NULL DEFAULT true;

-- ------------------------------------------------------------------ 016 · asistente y comunicados (igual que la migración 016)
-- Preguntas al asistente por persona y por día, según el plan (0 = sin asistente)
ALTER TABLE plans ADD COLUMN IF NOT EXISTS ai_assistant_daily integer NOT NULL DEFAULT 0;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_plans_ai_assistant_daily') THEN
        ALTER TABLE plans ADD CONSTRAINT ck_plans_ai_assistant_daily CHECK (ai_assistant_daily BETWEEN 0 AND 10000);
    END IF;
END $$;
UPDATE plans SET ai_assistant_daily = 0  WHERE code = 'base';
UPDATE plans SET ai_assistant_daily = 30 WHERE code = 'premium';

-- Registro de preguntas y respuestas (para auditoría y para contar el tope diario)
CREATE TABLE IF NOT EXISTS assistant_queries (
    id           bigserial   PRIMARY KEY,
    user_id      uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    community_id uuid        NOT NULL REFERENCES communities (id) ON DELETE CASCADE,
    channel      text        NOT NULL CHECK (channel IN ('web', 'telegram')),
    question     text        NOT NULL,
    answer       text,
    tools_used   jsonb       NOT NULL DEFAULT '[]',
    status       text        NOT NULL CHECK (status IN ('ok', 'error', 'limite')),
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_assistant_queries_user ON assistant_queries (user_id, created_at DESC);

-- Comunicados de la administración
CREATE TABLE IF NOT EXISTS announcements (
    id           bigserial   PRIMARY KEY,
    community_id uuid        NOT NULL REFERENCES communities (id) ON DELETE CASCADE,
    author_id    uuid        REFERENCES users (id) ON DELETE SET NULL,
    audience     text        NOT NULL CHECK (audience IN ('todos', 'vecinos', 'vigilantes', 'administradores')),
    title        text        NOT NULL CHECK (length(title) BETWEEN 1 AND 120),
    body         text        NOT NULL CHECK (length(body) BETWEEN 1 AND 1500),
    ai_assisted  boolean     NOT NULL DEFAULT false,
    recipients   integer     NOT NULL DEFAULT 0,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_announcements_community ON announcements (community_id, created_at DESC);

-- Un envío por Telegram por persona y comunicado
CREATE TABLE IF NOT EXISTS announcement_deliveries (
    id                  bigserial   PRIMARY KEY,
    announcement_id     bigint      NOT NULL REFERENCES announcements (id) ON DELETE CASCADE,
    user_id             uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    channel_id          uuid        NOT NULL REFERENCES notification_channels (id) ON DELETE CASCADE,
    status              text        NOT NULL DEFAULT 'pendiente' CHECK (status IN ('pendiente', 'enviado', 'omitido', 'error')),
    attempts            smallint    NOT NULL DEFAULT 0,
    telegram_message_id bigint,
    sent_at             timestamptz,
    UNIQUE (announcement_id, user_id)
);
CREATE INDEX IF NOT EXISTS ix_announcement_deliveries_pendiente ON announcement_deliveries (id) WHERE status = 'pendiente';

-- ------------------------------------------------------------------ 017 · SOS vecinal (igual que la migración 017)
ALTER TABLE announcements
    ADD COLUMN IF NOT EXISTS kind        text   NOT NULL DEFAULT 'comunicado',   -- comunicado | sos | sos_atendido
    ADD COLUMN IF NOT EXISTS event_id    bigint REFERENCES events (id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS parent_id   bigint REFERENCES announcements (id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS resolved_at timestamptz,
    ADD COLUMN IF NOT EXISTS resolved_by uuid   REFERENCES users (id) ON DELETE SET NULL;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_announcements_kind') THEN
        ALTER TABLE announcements ADD CONSTRAINT ck_announcements_kind CHECK (kind IN ('comunicado', 'sos', 'sos_atendido'));
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS ix_announcements_sos ON announcements (community_id, created_at DESC) WHERE kind = 'sos';

-- ------------------------------------------------------------------ 018 · modos operativos (igual que la migración 018)
CREATE TABLE IF NOT EXISTS operating_modes (
    id           bigserial   PRIMARY KEY,
    community_id uuid        NOT NULL REFERENCES communities (id) ON DELETE CASCADE,
    scope        text        NOT NULL CHECK (scope IN ('vivienda', 'comunidad')),
    owner_id     uuid        REFERENCES users (id) ON DELETE CASCADE,
    mode         text        NOT NULL CHECK (mode IN ('visita', 'vacaciones', 'evento', 'mantenimiento')),
    starts_at    timestamptz NOT NULL DEFAULT now(),
    ends_at      timestamptz NOT NULL,
    created_by   uuid        REFERENCES users (id) ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    canceled_at  timestamptz,
    reminded_at  timestamptz,
    CONSTRAINT ck_modes_alcance CHECK ((scope = 'vivienda' AND owner_id IS NOT NULL AND mode IN ('visita', 'vacaciones'))
                                    OR (scope = 'comunidad' AND owner_id IS NULL AND mode IN ('evento', 'mantenimiento'))),
    CONSTRAINT ck_modes_fin CHECK (ends_at > starts_at)
);
CREATE INDEX IF NOT EXISTS ix_modes_activos ON operating_modes (community_id, scope, owner_id) WHERE canceled_at IS NULL;

ALTER TABLE events
    ADD COLUMN IF NOT EXISTS level_original text,      -- el nivel que mandó la mini PC, si algo lo ajustó
    ADD COLUMN IF NOT EXISTS adjusted_by    text;      -- qué lo ajustó: «modo vacaciones», «regla #12»...

-- ------------------------------------------------------------------ 019 · falsas alarmas (igual que la migración 019)
ALTER TABLE events ADD COLUMN IF NOT EXISTS discard_reason text;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_events_discard_reason') THEN
        ALTER TABLE events ADD CONSTRAINT ck_events_discard_reason
            CHECK (discard_reason IS NULL OR discard_reason IN ('mascota', 'actividad_vecinal', 'clima', 'otro'));
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS attenuation_rules (
    id           bigserial   PRIMARY KEY,
    community_id uuid        NOT NULL REFERENCES communities (id) ON DELETE CASCADE,
    camera_id    uuid        NOT NULL REFERENCES cameras (id) ON DELETE CASCADE,
    hour_from    smallint    NOT NULL CHECK (hour_from BETWEEN 0 AND 23),
    hour_to      smallint    NOT NULL CHECK (hour_to BETWEEN 1 AND 24),
    signals      text[]      NOT NULL,                        -- solo señales de contexto; nunca posturas ni armas
    evidence     integer     NOT NULL,                        -- cuántas falsas alarmas la respaldan
    main_reason  text,
    status       text        NOT NULL DEFAULT 'sugerida' CHECK (status IN ('sugerida', 'activa', 'rechazada', 'revertida', 'vencida')),
    created_at   timestamptz NOT NULL DEFAULT now(),
    decided_by   uuid        REFERENCES users (id) ON DELETE SET NULL,
    decided_at   timestamptz,
    expires_at   timestamptz,
    CONSTRAINT ck_rules_franja CHECK (hour_to > hour_from),
    CONSTRAINT ck_rules_senales CHECK (NOT signals && ARRAY['climbing', 'fallen', 'hands_up', 'weapon']::text[])
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_rules_vigentes ON attenuation_rules (camera_id, hour_from) WHERE status IN ('sugerida', 'activa');

-- Una corrida del proceso nocturno por día
CREATE TABLE IF NOT EXISTS learning_runs (day date PRIMARY KEY, ran_at timestamptz NOT NULL DEFAULT now(), suggestions integer NOT NULL DEFAULT 0);

-- ------------------------------------------------------------------ 020 · cuadras aliadas (igual que la migración 020)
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

-- ------------------------------------------------------------------ 021 · vehículo detenido (igual que la migración 021)
INSERT INTO signals (code, description) VALUES ('vehicle_stopped', 'Vehículo detenido') ON CONFLICT (code) DO NOTHING;

-- ------------------------------------------------------------------ 022 · registro de comunidades (igual que la migración 022)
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

-- ------------------------------------------------------------------ 023 · contacto (igual que la migración 023)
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

-- ------------------------------------------------------------------ 024 · verificación en 2 pasos (igual que la migración 024)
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
