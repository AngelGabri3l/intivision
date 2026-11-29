"""
Aprendizaje por falsas alarmas, con una persona en el circuito.

  1. Quien revisa (administrador en Pendientes o Telegram; dueño en la ficha de su cámara) marca una alerta como falsa alarma
     y elige el motivo: mascota, actividad vecinal, clima u otro.
  2. Cada noche (una vez al día, desde las 03:00 de Lima) se agrupan las falsas alarmas de los últimos 14 días por cámara y franja
     de 2 horas. Si en una franja hubo al menos 5 y son el 80 % o más de sus eventos, se PROPONE una regla: dejar de contar las
     señales de contexto que se repiten (persona, merodeo, grupo...) en esa cámara y esa franja.
  3. La regla NO se aplica sola: la aprueba el dueño de la cámara privada, o el administrador si es zona común. Vence a los 30
     días y se puede revertir con un toque.

Nunca se atenúan posturas (caída, manos arriba, trepar) ni armas: ni en la propuesta (la base de datos lo impide) ni al aplicarla
(ajustes.py). No se reentrena ningún modelo: solo cambia cuánto pesa una señal en un lugar y una hora.
"""
from __future__ import annotations

import datetime
import json
import logging

log = logging.getLogger("backend.aprendizaje")
MOTIVOS = {"mascota": "Mascota", "actividad_vecinal": "Actividad vecinal", "clima": "Clima", "otro": "Otro"}
CONTEXTO = ("person_present", "sensitive_hour", "loitering", "group", "proximity", "in_restricted_zone", "vehicle_stopped")
GRAVES = ("climbing", "fallen", "hands_up", "weapon")
DIAS, FRANJA_H, MIN_DESCARTES, PROPORCION, FRECUENCIA_SENAL, VIGENCIA_DIAS = 14, 2, 5, 0.8, 0.6, 30
NOMBRE_SENAL = {"person_present": "Persona detectada", "sensitive_hour": "Horario sensible", "loitering": "Merodeo",
                "group": "Grupo de personas", "proximity": "Cercanía entre personas", "in_restricted_zone": "Zona restringida",
                "vehicle_stopped": "Vehículo detenido"}
LIMA = datetime.timezone(datetime.timedelta(hours=-5))


class ErrorRegla(Exception):
    pass


def regla_para(cur, camera_id):
    """La regla activa de esa cámara para la hora actual de Lima (o None)."""
    hora = datetime.datetime.now(LIMA).hour
    cur.execute("""SELECT id, signals FROM attenuation_rules WHERE camera_id = %s AND status = 'activa' AND expires_at > now()
                   AND %s >= hour_from AND %s < hour_to ORDER BY id DESC LIMIT 1""", (camera_id, hora, hora))
    fila = cur.fetchone()
    return {"id": fila["id"], "signals": list(fila["signals"])} if fila else None


def generar_sugerencias(cur) -> list[dict]:
    """Propone reglas nuevas. Devuelve las creadas (sin aplicarlas)."""
    cur.execute(f"""
        WITH base AS (
            SELECT e.id, e.camera_id, e.community_id, e.status, e.discard_reason,
                   (extract(hour FROM e.occurred_at AT TIME ZONE 'America/Lima')::int / {FRANJA_H}) * {FRANJA_H} AS franja,
                   EXISTS (SELECT 1 FROM event_signals es WHERE es.event_id = e.id AND es.signal_code = ANY(%(graves)s)) AS grave
            FROM events e JOIN cameras c ON c.id = e.camera_id AND c.is_active
            WHERE e.occurred_at > now() - make_interval(days => %(dias)s))
        SELECT camera_id, community_id, franja, count(*) AS total,
               count(*) FILTER (WHERE status = 'falsa alarma' AND NOT grave) AS falsas,
               mode() WITHIN GROUP (ORDER BY discard_reason) FILTER (WHERE status = 'falsa alarma' AND discard_reason IS NOT NULL) AS motivo
        FROM base GROUP BY camera_id, community_id, franja
        HAVING count(*) FILTER (WHERE status = 'falsa alarma' AND NOT grave) >= %(minimo)s
           AND count(*) FILTER (WHERE status = 'falsa alarma' AND NOT grave) >= %(prop)s * count(*)""",
                {"graves": list(GRAVES), "dias": DIAS, "minimo": MIN_DESCARTES, "prop": PROPORCION})
    nuevas = []
    for g in cur.fetchall():
        cur.execute("""SELECT es.signal_code, count(DISTINCT e.id) AS n FROM events e JOIN event_signals es ON es.event_id = e.id
                       WHERE e.camera_id = %s AND e.status = 'falsa alarma' AND e.occurred_at > now() - make_interval(days => %s)
                         AND (extract(hour FROM e.occurred_at AT TIME ZONE 'America/Lima')::int / %s) * %s = %s
                         AND es.signal_code = ANY(%s)
                         AND NOT EXISTS (SELECT 1 FROM event_signals x WHERE x.event_id = e.id AND x.signal_code = ANY(%s))
                       GROUP BY es.signal_code""",
                    (g["camera_id"], DIAS, FRANJA_H, FRANJA_H, g["franja"], list(CONTEXTO), list(GRAVES)))
        senales = sorted(r["signal_code"] for r in cur.fetchall() if r["n"] >= FRECUENCIA_SENAL * g["falsas"])
        if not senales:
            continue
        cur.execute("""INSERT INTO attenuation_rules (community_id, camera_id, hour_from, hour_to, signals, evidence, main_reason)
                       VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING id""",
                    (g["community_id"], g["camera_id"], g["franja"], g["franja"] + FRANJA_H, senales, g["falsas"], g["motivo"]))
        fila = cur.fetchone()
        if fila:
            nuevas.append({"id": fila["id"], "camera_id": str(g["camera_id"]), "community_id": str(g["community_id"]), "franja": g["franja"],
                           "signals": senales, "evidence": g["falsas"], "motivo": g["motivo"]})
    return nuevas


def vencer(cur) -> int:
    cur.execute("UPDATE attenuation_rules SET status = 'vencida' WHERE status = 'activa' AND expires_at <= now()")
    return cur.rowcount


def _destinatarios(cur, camera_id):
    cur.execute("SELECT kind, user_id, community_id, name FROM cameras WHERE id = %s", (camera_id,))
    cam = cur.fetchone()
    if cam["kind"] == "private" and cam["user_id"]:
        return cam["name"], [cam["user_id"]]
    cur.execute("SELECT id FROM users WHERE community_id = %s AND role = 'community_admin' AND status = 'active'", (cam["community_id"],))
    return cam["name"], [r["id"] for r in cur.fetchall()]


def descripcion(r) -> str:
    senales = ", ".join(NOMBRE_SENAL.get(s, s) for s in r["signals"])
    motivo = f" (motivo más común: {MOTIVOS.get(r.get('motivo') or r.get('main_reason'), 'sin motivo')})" if (r.get("motivo") or r.get("main_reason")) else ""
    return (f"entre las {r.get('franja', r.get('hour_from')):02d}:00 y las {r.get('franja', r.get('hour_from')) + FRANJA_H:02d}:00 hubo "
            f"{r.get('evidence')} falsas alarmas{motivo}. Ajuste propuesto: no contar {senales} en esa franja")


def tarea_nocturna(ahora=None) -> int:
    """Una vez al día, desde las 03:00 de Lima: vence reglas viejas, propone nuevas y avisa a quien decide. Devuelve cuántas propuso."""
    from backend import alerts, db
    ahora = ahora or datetime.datetime.now(LIMA)
    if ahora.hour < 3:
        return 0
    avisos = []
    with db.cursor() as cur:
        cur.execute("INSERT INTO learning_runs (day) VALUES (%s) ON CONFLICT DO NOTHING RETURNING day", (ahora.date(),))
        if cur.fetchone() is None:
            return 0                                     # ya corrió hoy
        vencer(cur)
        nuevas = generar_sugerencias(cur)
        cur.execute("UPDATE learning_runs SET suggestions = %s WHERE day = %s", (len(nuevas), ahora.date()))
        for r in nuevas:
            nombre, destinos = _destinatarios(cur, r["camera_id"])
            avisos += [(d, f"💡 Sugerencia para «{nombre}»: {descripcion(r)}. Apruébala o recházala en la ficha de la cámara.") for d in destinos]
    for d, texto in avisos:
        try:
            alerts.notify_user(d, texto)
        except Exception:                                # noqa: BLE001
            log.warning("No se pudo avisar una sugerencia")
    return len(nuevas)


# ------------------------------------------------------------------ quién decide

def _puede(cur, user, camera_id) -> bool:
    cur.execute("SELECT kind, user_id::text AS dueno, community_id::text AS com FROM cameras WHERE id = %s", (camera_id,))
    cam = cur.fetchone()
    if cam is None or cam["com"] != str(user["community_id"]):
        return False
    return (cam["kind"] == "private" and cam["dueno"] == str(user["id"])) or (cam["kind"] == "common" and user["role"] == "community_admin")


def reglas_de_camara(cur, user, camera_id) -> list[dict]:
    if not _puede(cur, user, camera_id):
        return []
    cur.execute("""SELECT id, hour_from, hour_to, signals, evidence, main_reason, status, expires_at FROM attenuation_rules
                   WHERE camera_id = %s AND status IN ('sugerida', 'activa') ORDER BY hour_from""", (camera_id,))
    return [dict(r) for r in cur.fetchall()]


def decidir(cur, user, regla_id, accion) -> str:
    """aceptar | rechazar | revertir. Devuelve el id de la cámara para volver a su ficha."""
    cur.execute("SELECT id, camera_id::text AS camera_id, status FROM attenuation_rules WHERE id = %s FOR UPDATE", (int(regla_id),))
    r = cur.fetchone()
    if r is None or not _puede(cur, user, r["camera_id"]):
        raise ErrorRegla("No existe esa sugerencia.")
    paso = {("aceptar", "sugerida"): "activa", ("rechazar", "sugerida"): "rechazada", ("revertir", "activa"): "revertida"}.get((accion, r["status"]))
    if paso is None:
        raise ErrorRegla("Esa sugerencia ya no admite ese cambio.")
    cur.execute("""UPDATE attenuation_rules SET status = %s, decided_by = %s, decided_at = now(),
                          expires_at = CASE WHEN %s = 'activa' THEN now() + make_interval(days => %s) ELSE expires_at END WHERE id = %s""",
                (paso, user["id"], paso, VIGENCIA_DIAS, r["id"]))
    cur.execute("""INSERT INTO audit_log (actor_type, actor_id, community_id, action, entity, entity_id, meta)
                   VALUES ('user', %s, %s, 'attenuation_rule', 'camera', %s, %s::jsonb)""",
                (str(user["id"]), user["community_id"], r["camera_id"], json.dumps({"regla": r["id"], "paso": paso})))
    return r["camera_id"]


def marcar_falsa_alarma(cur, user, event_id, motivo) -> str:
    """El dueño de una cámara privada (o el administrador en una zona común sin revisión pendiente) marca una falsa alarma."""
    if motivo not in MOTIVOS:
        raise ErrorRegla("Elige un motivo.")
    cur.execute("""SELECT e.id, e.camera_id::text AS camera_id, e.status, e.escalate_at FROM events e WHERE e.id = %s AND e.community_id = %s""",
                (int(event_id), user["community_id"]))
    ev = cur.fetchone()
    if ev is None or not ev["camera_id"] or not _puede(cur, user, ev["camera_id"]):
        raise ErrorRegla("No existe ese evento.")
    if ev["status"] != "sin verificar" or ev["escalate_at"] is not None:
        raise ErrorRegla("Ese evento ya fue revisado o se revisa desde Pendientes.")
    cur.execute("""UPDATE events SET status = 'falsa alarma', discard_reason = %s, reviewed_by = %s, reviewed_at = now() WHERE id = %s""",
                (motivo, user["id"], ev["id"]))
    cur.execute("""INSERT INTO audit_log (actor_type, actor_id, community_id, action, entity, entity_id, meta)
                   VALUES ('user', %s, %s, 'false_alarm_marked', 'event', %s, %s::jsonb)""",
                (str(user["id"]), user["community_id"], str(ev["id"]), json.dumps({"motivo": motivo})))
    return ev["camera_id"]
