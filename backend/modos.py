"""
Modos operativos: el contexto humano que la IA no puede adivinar, con vencimiento automático.

  Vivienda (vecino o administrador, sobre SUS cámaras privadas)
    • visita       reunión o visitas: no cuentan las señales de grupo ni de cercanía. Hasta 12 h.
    • vacaciones   nadie debería estar en casa: toda persona en sus cámaras privadas es ALTO. Hasta 60 días.
  Comunidad (solo el administrador, zonas comunes)
    • evento       actividad de la junta: no cuentan grupo ni cercanía. Hasta 24 h.
    • mantenimiento técnicos o mudanzas: las zonas comunes quedan en BAJO (se guarda, no se avisa). Hasta 12 h.

Las posturas y las armas nunca se rebajan (ajustes.py). Un modo nuevo reemplaza al anterior del mismo alcance. Se avisa por Telegram
al activarlo y 15 minutos antes de que termine. La ausencia de una casa no se comparte con nadie.
"""
from __future__ import annotations

import datetime
import json
import logging
import re

log = logging.getLogger("backend.modos")
MAXIMO = {"visita": datetime.timedelta(hours=12), "vacaciones": datetime.timedelta(days=60),
          "evento": datetime.timedelta(hours=24), "mantenimiento": datetime.timedelta(hours=12)}
ALCANCE = {"visita": "vivienda", "vacaciones": "vivienda", "evento": "comunidad", "mantenimiento": "comunidad"}
NOMBRE = {"visita": "Visita", "vacaciones": "Vacaciones", "evento": "Evento", "mantenimiento": "Mantenimiento"}
EXPLICA = {"visita": "no cuentan las señales de grupo ni de cercanía en tus cámaras",
           "vacaciones": "toda persona que detecten tus cámaras privadas será una alerta ALTO",
           "evento": "no cuentan las señales de grupo ni de cercanía en las zonas comunes",
           "mantenimiento": "las zonas comunes no avisan (los eventos se guardan igual); las posturas y armas sí avisan"}


class ErrorModo(Exception):
    pass


def duracion(texto: str):
    """'4h', '90m', '7d' -> timedelta (o None si no se entiende)."""
    m = re.fullmatch(r"\s*(\d{1,4})\s*([mhd])\s*", (texto or "").lower())
    if not m:
        return None
    n, u = int(m.group(1)), m.group(2)
    return datetime.timedelta(minutes=n) if u == "m" else datetime.timedelta(hours=n) if u == "h" else datetime.timedelta(days=n)


def _filtro(user, alcance):
    if alcance == "vivienda":
        return "scope = 'vivienda' AND owner_id = %s", [user["id"]]
    return "scope = 'comunidad' AND community_id = %s", [user["community_id"]]


def activo(cur, user, alcance):
    where, args = _filtro(user, alcance)
    cur.execute(f"""SELECT id, mode, starts_at, ends_at FROM operating_modes WHERE {where} AND canceled_at IS NULL
                    AND now() >= starts_at AND now() < ends_at ORDER BY created_at DESC LIMIT 1""", args)
    fila = cur.fetchone()
    return dict(fila) if fila else None


def activar(cur, user, modo: str, tiempo: datetime.timedelta):
    if modo not in MAXIMO:
        raise ErrorModo("Ese modo no existe.")
    alcance = ALCANCE[modo]
    if alcance == "vivienda" and user["role"] not in ("resident", "community_admin"):
        raise ErrorModo("Tu cuenta no tiene cámaras propias para poner en un modo.")
    if alcance == "comunidad" and user["role"] != "community_admin":
        raise ErrorModo("Los modos de las zonas comunes los activa solo la administración.")
    if not tiempo or tiempo < datetime.timedelta(minutes=15):
        raise ErrorModo("La duración mínima es de 15 minutos.")
    if tiempo > MAXIMO[modo]:
        raise ErrorModo(f"El modo {NOMBRE[modo]} dura como máximo {_texto_duracion(MAXIMO[modo])}.")
    where, args = _filtro(user, alcance)
    cur.execute(f"UPDATE operating_modes SET canceled_at = now() WHERE {where} AND canceled_at IS NULL AND ends_at > now()", args)
    cur.execute("""INSERT INTO operating_modes (community_id, scope, owner_id, mode, ends_at, created_by)
                   VALUES (%s, %s, %s, %s, now() + %s, %s) RETURNING id, ends_at""",
                (user["community_id"], alcance, user["id"] if alcance == "vivienda" else None, modo, tiempo, user["id"]))
    fila = dict(cur.fetchone())
    _auditar(cur, user, "mode_on", {"modo": modo, "minutos": int(tiempo.total_seconds() // 60)})
    return fila


def desactivar(cur, user, alcance) -> bool:
    if alcance == "comunidad" and user["role"] != "community_admin":
        raise ErrorModo("Los modos de las zonas comunes los cambia solo la administración.")
    where, args = _filtro(user, alcance)
    cur.execute(f"UPDATE operating_modes SET canceled_at = now() WHERE {where} AND canceled_at IS NULL AND ends_at > now() RETURNING mode", args)
    filas = cur.fetchall()
    if filas:
        _auditar(cur, user, "mode_off", {"alcance": alcance})
    return bool(filas)


def _auditar(cur, user, accion, meta):
    cur.execute("""INSERT INTO audit_log (actor_type, actor_id, community_id, action, entity, entity_id, meta)
                   VALUES ('user', %s, %s, %s, 'operating_mode', %s, %s::jsonb)""",
                (str(user["id"]), user["community_id"], accion, str(user["id"]), json.dumps(meta)))


def _texto_duracion(t: datetime.timedelta) -> str:
    if t >= datetime.timedelta(days=2):
        return f"{t.days} días"
    horas = int(t.total_seconds() // 3600)
    return f"{horas} horas" if horas >= 1 else f"{int(t.total_seconds() // 60)} minutos"


def hora_lima(valor) -> str:
    lima = datetime.timezone(datetime.timedelta(hours=-5))
    return valor.astimezone(lima).strftime("%d/%m %H:%M")


def mensaje_activado(modo, fin) -> str:
    return f"🏠 Modo {NOMBRE[modo]} activo hasta el {hora_lima(fin)}: {EXPLICA[modo]}. Para quitarlo: /modo normal"


# ------------------------------------------------------------------ Telegram: /modo

AYUDA = ("Modos: /modo visita 4h · /modo vacaciones 7d · /modo normal. Administración (zonas comunes): /modo evento 3h · "
         "/modo mantenimiento 2h · /modo normal comunidad. Sin nada más, /modo muestra el modo actual.")


def comando(cur, user, args: str) -> str:
    partes = (args or "").lower().split()
    if not partes:
        textos = []
        for alcance in ("vivienda", "comunidad"):
            if alcance == "vivienda" and user["role"] not in ("resident", "community_admin"):
                continue
            m = activo(cur, user, alcance)
            nombre = "Tu casa" if alcance == "vivienda" else "Zonas comunes"
            textos.append(f"{nombre}: " + (f"modo {NOMBRE[m['mode']]} hasta el {hora_lima(m['ends_at'])}" if m else "normal"))
        return "\n".join(textos) + "\n\n" + AYUDA
    if partes[0] == "normal":
        alcance = "comunidad" if len(partes) > 1 and partes[1].startswith("comun") else "vivienda"
        try:
            hubo = desactivar(cur, user, alcance)
        except ErrorModo as e:
            return str(e)
        return "Listo: volviste al modo normal." if hubo else "No había un modo activo."
    modo = partes[0]
    if modo not in MAXIMO:
        return AYUDA
    tiempo = duracion(partes[1]) if len(partes) > 1 else None
    if tiempo is None:
        return f"Indica la duración, por ejemplo: /modo {modo} {'7d' if modo == 'vacaciones' else '3h'}"
    try:
        fila = activar(cur, user, modo, tiempo)
    except ErrorModo as e:
        return str(e)
    return mensaje_activado(modo, fila["ends_at"])


# ------------------------------------------------------------------ recordatorio 15 minutos antes del fin

def recordar_uno() -> bool:
    from backend import alerts, db
    with db.cursor() as cur:
        cur.execute("""SELECT id, community_id, scope, owner_id, mode, ends_at FROM operating_modes
                       WHERE canceled_at IS NULL AND reminded_at IS NULL AND ends_at > now() AND ends_at <= now() + interval '15 minutes'
                       ORDER BY ends_at LIMIT 1 FOR UPDATE SKIP LOCKED""")
        m = cur.fetchone()
        if m is None:
            return False
        cur.execute("UPDATE operating_modes SET reminded_at = now() WHERE id = %s", (m["id"],))
        if m["scope"] == "vivienda":
            destinos = [m["owner_id"]]
        else:
            cur.execute("SELECT id FROM users WHERE community_id = %s AND role = 'community_admin' AND status = 'active'", (m["community_id"],))
            destinos = [r["id"] for r in cur.fetchall()]
    texto = f"⏰ El modo {NOMBRE[m['mode']]} termina a las {hora_lima(m['ends_at'])[-5:]}. Después todo vuelve a lo normal."
    for d in destinos:
        try:
            alerts.notify_user(d, texto)
        except Exception:                                # noqa: BLE001
            log.warning("No se pudo enviar el recordatorio del modo %s", m["id"])
    return True


def ciclo_forever(stop):
    while not stop.is_set():
        try:
            while recordar_uno():
                pass
            try:
                from backend import aprendizaje
                aprendizaje.tarea_nocturna()
            except ImportError:
                pass
        except Exception:                                # noqa: BLE001
            log.exception("Fallo en el ciclo de modos")
        stop.wait(60)
