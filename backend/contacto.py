"""
Solicitudes de contacto desde la landing (intivision.online), y la dirección de las páginas legales.

  • El formulario de la landing envía a POST /contacto. Es la ÚNICA ruta que acepta envíos desde otro dominio, y solo desde los de
    la landing (más los de LANDING_ORIGINS). No usa sesión, así que no hay riesgo de CSRF; los frenos son contra el abuso: un campo
    trampa para robots, 5 solicitudes por conexión al día y 60 por hora en total.
  • Se guarda lo mínimo para responder (sin IP) y se borra a los 180 días. A la plataforma le llega un aviso por Telegram.
  • Privacidad y Términos viven en la landing (una sola versión); /privacidad y /terminos de la aplicación redirigen ahí.
"""
from __future__ import annotations

import json
import os
import re

ORIGENES_LANDING = ("https://intivision.online", "https://www.intivision.online")
POR_IP_DIA, POR_HORA, RETENCION_DIAS = 5, 60, 180
_CORREO = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,24}$")
_TELEFONO = re.compile(r"^\+?\d{6,15}$")


class ErrorContacto(Exception):
    pass


def base_legal() -> str:
    return (os.environ.get("LEGAL_BASE_URL") or "https://intivision.online").rstrip("/")


def origenes() -> set:
    extra = {o.strip().rstrip("/") for o in (os.environ.get("LANDING_ORIGINS") or "").split(",") if o.strip()}
    return set(ORIGENES_LANDING) | extra


def origen_permitido(origin) -> bool:
    return bool(origin) and origin.rstrip("/") in origenes()


def _limpio(v, largo):
    return " ".join(str(v or "").split())[:largo]


def registrar(cur, datos: dict, ip=None) -> int:
    if datos.get("sitio_web"):
        raise ErrorContacto("No se pudo enviar la solicitud.")
    cur.execute("""SELECT count(*) FILTER (WHERE ip = %s AND created_at > now() - interval '1 day') AS por_ip,
                          count(*) FILTER (WHERE created_at > now() - interval '1 hour') AS por_hora
                   FROM audit_log WHERE action = 'contact_request'""", (ip,))
    c = cur.fetchone()
    if (ip and c["por_ip"] >= POR_IP_DIA) or c["por_hora"] >= POR_HORA:
        raise ErrorContacto("Recibimos muchas solicitudes desde tu conexión. Inténtalo mañana o escríbenos por WhatsApp.")
    nombre = _limpio(datos.get("nombre"), 80)
    telefono = re.sub(r"[\s\-()]", "", str(datos.get("telefono") or ""))
    correo = _limpio(datos.get("correo"), 254).lower()
    if len(nombre) < 2:
        raise ErrorContacto("Escribe tu nombre.")
    if telefono and not _TELEFONO.fullmatch(telefono):
        raise ErrorContacto("Revisa tu teléfono.")
    if correo and not _CORREO.fullmatch(correo):
        raise ErrorContacto("Revisa tu correo.")
    if not telefono and not correo:
        raise ErrorContacto("Déjanos un teléfono o un correo para responderte.")
    if datos.get("acepta") not in ("1", "on", "si", "true"):
        raise ErrorContacto("Para enviarla debes aceptar la Política de Privacidad.")
    try:
        casas = int(str(datos.get("casas") or "").strip()) if str(datos.get("casas") or "").strip() else None
    except ValueError:
        casas = None
    if casas is not None and not 1 <= casas <= 5000:
        casas = None
    camaras = {"si": True, "no": False}.get(str(datos.get("camaras") or "").lower())
    cur.execute("DELETE FROM contact_requests WHERE created_at < now() - make_interval(days => %s)", (RETENCION_DIAS,))
    cur.execute("""INSERT INTO contact_requests (nombre, distrito, casas, telefono, correo, tipo, tiene_camaras)
                   VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                (nombre, _limpio(datos.get("distrito"), 60) or None, casas, telefono or None, correo or None,
                 _limpio(datos.get("comunidad"), 40) or None, camaras))
    rid = cur.fetchone()["id"]
    cur.execute("""INSERT INTO audit_log (actor_type, action, entity, entity_id, ip, meta)
                   VALUES ('system', 'contact_request', 'contact_request', %s, %s, %s::jsonb)""",
                (str(rid), ip, json.dumps({"acepta_privacidad": True})))
    from backend import comunidades
    detalle = " · ".join(x for x in (_limpio(datos.get("distrito"), 60), f"{casas} casas" if casas else "",
                                     _limpio(datos.get("comunidad"), 40), "ya tiene cámaras" if camaras else "") if x)
    comunidades.avisar_plataforma(f"📩 Nueva solicitud de contacto #{rid}: {nombre}" + (f" ({detalle})" if detalle else "")
                                  + f"\n{telefono or ''} {correo or ''}".rstrip())
    return rid


def recientes(cur, dias=30) -> list[dict]:
    cur.execute("""SELECT id, created_at, nombre, distrito, casas, telefono, correo, tipo, tiene_camaras FROM contact_requests
                   WHERE created_at > now() - make_interval(days => %s) ORDER BY created_at DESC""", (dias,))
    return [dict(r) for r in cur.fetchall()]
