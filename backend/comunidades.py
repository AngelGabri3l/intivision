"""
Comunidades por cuenta propia: registro, activación con el pago, límites, suspensión y mini PC.

  • Registro (público, /registro): datos de la comunidad (nombre, tipo, distrito) y de quien la administra (nombre, correo, teléfono
    opcional, contraseña y aceptación del aviso de privacidad). Queda «pendiente de pago». Frenos contra el abuso: un campo trampa
    para robots, 3 registros por conexión al día y 30 por hora en total.
  • Activación: la activa sola el primer pago, sin aprobación manual. Con la pasarela, al confirmarse el pago. Con Mercado Pago, al
    AUTORIZARSE la suscripción (la persona ya vio «pago exitoso»): su primera cuota se cobra hasta una hora después, así que la
    activación es provisional (3 días). Si el primer cobro nunca llega, la suscripción se cancela y la comunidad vuelve a
    «pendiente de pago».
  • Mientras está pendiente, su administración puede entrar, vincular Telegram y pagar; no puede registrar mini PC ni invitar personas.
  • Límites de una comunidad registrada por su cuenta: 1 mini PC y 5 personas; con Premium para la comunidad, 5 y 50. Las comunidades
    que creó soporte no tienen límites. Soporte los cambia con un comando.
  • Suspensión: la plataforma recibe un aviso por Telegram de cada registro y cada activación con un botón «Suspender»
    (PLATAFORMA_TELEGRAM_CHAT). Una comunidad suspendida no entra a la aplicación y sus mini PC dejan de ser aceptadas.
  • Mini PC: la administración crea el token de cada una, que se ve UNA sola vez; puede regenerarlo o revocarlo.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import threading
import unicodedata

log = logging.getLogger("backend.comunidades")
TIPOS = {"hogar": "Hogar", "cuadra": "Cuadra", "condominio": "Condominio"}
INICIAL = {"mini_pc": 1, "personas": 5}
PREMIUM = {"mini_pc": 5, "personas": 50}
REGISTROS_POR_IP_DIA, REGISTROS_POR_HORA = 3, 30
_CORREO = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,24}$")
_TELEFONO = re.compile(r"^\+?\d{9,15}$")
_NOMBRE_PC = re.compile(r"^[\w .\-áéíóúñÁÉÍÓÚÑ]{2,40}$")


class ErrorComunidad(Exception):
    def __init__(self, mensaje, campo=None):
        super().__init__(mensaje)
        self.mensaje, self.campo = mensaje, campo


def registro_abierto() -> bool:
    return os.environ.get("REGISTRO_ABIERTO", "1").strip() != "0"


def distritos(cur) -> list[dict]:
    cur.execute("SELECT ubigeo, name, department FROM districts WHERE department IN ('Lima', 'Callao') ORDER BY department DESC, name")
    return [dict(r) for r in cur.fetchall()]


def _slug(nombre: str) -> str:
    base = unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "-", base).strip("-")[:40] or "comunidad"
    return f"{base}-{secrets.token_hex(3)}"


def _limpio(texto, largo) -> str:
    return " ".join(str(texto or "").split())[:largo]


def registrar(cur, datos: dict, ip=None) -> dict:
    """Crea la comunidad (pendiente de pago) y su administrador. Devuelve el usuario creado. Lanza ErrorComunidad."""
    if not registro_abierto():
        raise ErrorComunidad("El registro de comunidades está cerrado por ahora. Escríbenos para crearla.")
    if datos.get("sitio_web"):
        raise ErrorComunidad("No se pudo crear la comunidad.")                # el campo trampa solo lo llena un robot
    cur.execute("""SELECT count(*) FILTER (WHERE ip = %s AND created_at > now() - interval '1 day') AS por_ip,
                          count(*) FILTER (WHERE created_at > now() - interval '1 hour') AS por_hora
                   FROM audit_log WHERE action = 'community_registered'""", (ip,))
    cuenta = cur.fetchone()
    if (ip and cuenta["por_ip"] >= REGISTROS_POR_IP_DIA) or cuenta["por_hora"] >= REGISTROS_POR_HORA:
        raise ErrorComunidad("Hubo demasiados registros desde esta conexión. Inténtalo mañana o escríbenos.")
    nombre_com, tipo = _limpio(datos.get("comunidad"), 80), datos.get("tipo") or "cuadra"
    ubigeo = str(datos.get("distrito") or "")
    nombre, correo = _limpio(datos.get("nombre"), 80), _limpio(datos.get("email"), 254).lower()
    telefono = re.sub(r"[\s\-()]", "", str(datos.get("telefono") or ""))
    clave, confirmacion = str(datos.get("clave") or ""), str(datos.get("confirmacion") or "")
    if len(nombre_com) < 3:
        raise ErrorComunidad("Escribe el nombre de tu comunidad.", "comunidad")
    if tipo not in TIPOS:
        raise ErrorComunidad("Elige si es un hogar, una cuadra o un condominio.", "tipo")
    cur.execute("SELECT name FROM districts WHERE ubigeo = %s", (ubigeo,))
    if cur.fetchone() is None:
        raise ErrorComunidad("Elige tu distrito de la lista.", "distrito")
    if len(nombre) < 3:
        raise ErrorComunidad("Escribe tu nombre.", "nombre")
    if not _CORREO.fullmatch(correo):
        raise ErrorComunidad("Escribe un correo válido: será tu usuario para entrar.", "email")
    if telefono and not _TELEFONO.fullmatch(telefono):
        raise ErrorComunidad("El teléfono debe tener entre 9 y 15 dígitos.", "telefono")
    if datos.get("acepta") != "1":
        raise ErrorComunidad("Para crear la comunidad debes aceptar el aviso de privacidad.", "acepta")
    if clave != confirmacion:
        raise ErrorComunidad("Las dos contraseñas no coinciden.", "clave")
    from backend import auth
    problema = auth.password_issue(clave, correo, telefono, nombre)
    if problema:
        raise ErrorComunidad(problema, "clave")
    cur.execute("SELECT 1 FROM users WHERE lower(email) = %s OR (phone IS NOT NULL AND phone = %s)", (correo, telefono or None))
    if cur.fetchone():
        raise ErrorComunidad("Ya existe una cuenta con ese correo o teléfono. Inicia sesión o recupera tu contraseña.", "email")
    cur.execute("""INSERT INTO communities (name, slug, district_ubigeo, status, kind, self_registered, max_edge_devices, max_people)
                   VALUES (%s, %s, %s, 'pendiente_pago', %s, true, %s, %s) RETURNING id""",
                (nombre_com, _slug(nombre_com), ubigeo, tipo, INICIAL["mini_pc"], INICIAL["personas"]))
    com = cur.fetchone()["id"]
    cur.execute("""INSERT INTO users (community_id, role, full_name, email, phone, password_hash)
                   VALUES (%s, 'community_admin', %s, %s, %s, %s) RETURNING id, community_id, role, full_name""",
                (com, nombre, correo, telefono or None, auth.hash_password(clave)))
    usuario = dict(cur.fetchone())
    cur.execute("""INSERT INTO audit_log (actor_type, actor_id, community_id, action, entity, entity_id, ip, meta)
                   VALUES ('user', %s, %s, 'community_registered', 'community', %s, %s, %s::jsonb)""",
                (str(usuario["id"]), com, str(com), ip, json.dumps({"tipo": tipo, "acepta_privacidad": True})))
    avisar_plataforma(f"🆕 Nueva comunidad registrada: «{nombre_com}» ({TIPOS[tipo]}), pendiente de pago.", com)
    return usuario


# ------------------------------------------------------------------ estado, activación y límites

def estado(cur, community_id) -> dict:
    cur.execute("""SELECT c.id, c.name, c.status, c.kind, c.plan_code, c.self_registered, c.max_edge_devices, c.max_people, d.name AS distrito,
                          (SELECT count(*) FROM edge_devices e WHERE e.community_id = c.id AND e.status IN ('active', 'pending')) AS mini_pc,
                          (SELECT count(*) FROM users u WHERE u.community_id = c.id AND u.status IN ('active', 'suspended'))
                          + (SELECT count(*) FROM invitations i WHERE i.community_id = c.id AND i.accepted_at IS NULL
                                AND i.revoked_at IS NULL AND i.expires_at > now()) AS personas
                   FROM communities c LEFT JOIN districts d ON d.ubigeo = c.district_ubigeo WHERE c.id = %s""", (community_id,))
    e = dict(cur.fetchone())
    premium = e["plan_code"] == "premium"
    cur.execute("SELECT NOT EXISTS (SELECT 1 FROM payments WHERE community_id = %s AND status = 'succeeded') AS sin_cobro", (community_id,))
    e["provisional"] = e["status"] == "activa" and bool(e["self_registered"]) and cur.fetchone()["sin_cobro"]
    e["limite_mini_pc"] = None if e["max_edge_devices"] is None else max(e["max_edge_devices"], PREMIUM["mini_pc"] if premium else 0)
    e["limite_personas"] = None if e["max_people"] is None else max(e["max_people"], PREMIUM["personas"] if premium else 0)
    return e


def activar_si_pago(cur, community_id=None, user_id=None, provisional=False) -> bool:
    """
    La comunidad pendiente se activa con su primer pago confirmado. Con `provisional` (Mercado Pago, suscripción autorizada pero
    primera cuota aún sin cobrar) se activa igual; si el cobro no llega, revertir_si_sin_pago() la devuelve a «pendiente de pago».
    """
    if community_id is None and user_id is not None:
        cur.execute("SELECT community_id FROM users WHERE id = %s", (user_id,))
        fila = cur.fetchone()
        community_id = fila["community_id"] if fila else None
    if community_id is None:
        return False
    cur.execute("""UPDATE communities SET status = 'activa', activated_at = now() WHERE id = %s AND status = 'pendiente_pago'
                   AND (%s OR EXISTS (SELECT 1 FROM payments p WHERE p.community_id = %s AND p.status = 'succeeded')) RETURNING name""",
                (community_id, bool(provisional), community_id))
    fila = cur.fetchone()
    if fila:
        cur.execute("""INSERT INTO audit_log (actor_type, community_id, action, entity, entity_id, meta)
                       VALUES ('system', %s, 'community_activated', 'community', %s, %s::jsonb)""",
                    (community_id, str(community_id), json.dumps({"provisional": bool(provisional)})))
        avisar_plataforma(f"✅ Comunidad activada con su {'suscripción autorizada (primer cobro pendiente, 3 días)' if provisional else 'primer pago'}: "
                          f"«{fila['name']}».", community_id)
    return bool(fila)


def revertir_si_sin_pago(cur, community_id) -> bool:
    """Una comunidad que se activó con un pago provisional y nunca llegó a pagar vuelve a «pendiente de pago»."""
    cur.execute("""UPDATE communities SET status = 'pendiente_pago', activated_at = NULL WHERE id = %s AND self_registered AND status = 'activa'
                   AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.community_id = %s AND p.status = 'succeeded') RETURNING name""",
                (community_id, community_id))
    fila = cur.fetchone()
    if fila:
        cur.execute("""INSERT INTO audit_log (actor_type, community_id, action, entity, entity_id)
                       VALUES ('system', %s, 'community_deactivated_unpaid', 'community', %s)""", (community_id, str(community_id)))
        avisar_plataforma(f"⏳ «{fila['name']}» no completó su primer pago y volvió a «pendiente de pago».", community_id)
    return bool(fila)


def activar_manual(cur, community_id, actor="terminal") -> bool:
    """Soporte: activa una comunidad (por ejemplo, si pagó por otro medio)."""
    cur.execute("UPDATE communities SET status = 'activa', activated_at = coalesce(activated_at, now()), suspended_at = NULL "
                "WHERE id::text = %s AND status <> 'activa' RETURNING id", (str(community_id),))
    fila = cur.fetchone()
    if fila:
        cur.execute("""INSERT INTO audit_log (actor_type, community_id, action, entity, entity_id, meta)
                       VALUES ('system', %s, 'community_activated', 'community', %s, %s::jsonb)""",
                    (fila["id"], str(fila["id"]), json.dumps({"manual": True, "por": actor})))
    return bool(fila)


def exigir_activa(cur, community_id, accion="hacer esto"):
    cur.execute("SELECT status FROM communities WHERE id = %s", (community_id,))
    s = (cur.fetchone() or {}).get("status")
    if s == "pendiente_pago":
        raise ErrorComunidad(f"Para {accion}, primero activa tu comunidad: elige tu plan en «Mi plan».")
    if s != "activa":
        raise ErrorComunidad("Tu comunidad está suspendida. Escríbenos para revisarlo.")


def problema_para_invitar(cur, community_id):
    """Texto del impedimento para invitar a alguien más, o None."""
    try:
        exigir_activa(cur, community_id, "invitar personas")
    except ErrorComunidad as e:
        return e.mensaje
    e = estado(cur, community_id)
    if e["limite_personas"] is not None and e["personas"] >= e["limite_personas"]:
        return (f"Tu comunidad llegó al máximo de {e['limite_personas']} personas (contando invitaciones pendientes). "
                "Con Premium para la comunidad el límite sube a 50.")
    return None


# ------------------------------------------------------------------ mini PC: el token se ve una sola vez

def mini_pcs(cur, user) -> list[dict]:
    cur.execute("""SELECT id, name, status, version, last_seen_at, created_at FROM edge_devices WHERE community_id = %s
                   ORDER BY status = 'revoked', created_at""", (user["community_id"],))
    return [dict(r) for r in cur.fetchall()]


def _auditar_pc(cur, user, accion, device_id, nombre):
    cur.execute("""INSERT INTO audit_log (actor_type, actor_id, community_id, action, entity, entity_id, meta)
                   VALUES ('user', %s, %s, %s, 'edge_device', %s, %s::jsonb)""",
                (str(user["id"]), user["community_id"], accion, str(device_id), json.dumps({"nombre": nombre})))


def agregar_mini_pc(cur, user, nombre: str) -> tuple[dict, str]:
    from backend import auth
    exigir_activa(cur, user["community_id"], "registrar una mini PC")
    nombre = _limpio(nombre, 40)
    if not _NOMBRE_PC.fullmatch(nombre):
        raise ErrorComunidad("Ponle un nombre de 2 a 40 letras o números, por ejemplo «mini-pc-1».")
    e = estado(cur, user["community_id"])
    if e["limite_mini_pc"] is not None and e["mini_pc"] >= e["limite_mini_pc"]:
        raise ErrorComunidad(f"Tu comunidad puede tener hasta {e['limite_mini_pc']} mini PC. Revoca una que ya no uses o pasa a Premium "
                             "para la comunidad.")
    token = secrets.token_urlsafe(32)
    cur.execute("SAVEPOINT pc")
    try:
        cur.execute("""INSERT INTO edge_devices (community_id, name, token_hash, status) VALUES (%s, %s, %s, 'active')
                       RETURNING id, name""", (user["community_id"], nombre, auth.hash_token(token)))
    except Exception:                                   # noqa: BLE001 - el nombre ya existe en la comunidad
        cur.execute("ROLLBACK TO SAVEPOINT pc")
        raise ErrorComunidad("Ya tienes una mini PC con ese nombre.") from None
    pc = dict(cur.fetchone())
    _auditar_pc(cur, user, "edge_device_created", pc["id"], nombre)
    return pc, token


def regenerar_token(cur, user, device_id) -> tuple[dict, str]:
    """Token nuevo para la misma mini PC: el anterior deja de servir en ese instante (también sus conexiones abiertas)."""
    from backend import auth
    exigir_activa(cur, user["community_id"], "regenerar el token")
    token = secrets.token_urlsafe(32)
    cur.execute("""UPDATE edge_devices SET token_hash = %s, status = 'active' WHERE id::text = %s AND community_id = %s
                   RETURNING id, name""", (auth.hash_token(token), str(device_id), user["community_id"]))
    pc = cur.fetchone()
    if pc is None:
        raise ErrorComunidad("No existe esa mini PC.")
    _auditar_pc(cur, user, "edge_device_token_regenerated", pc["id"], pc["name"])
    return dict(pc), token


def revocar(cur, user, device_id) -> None:
    cur.execute("""UPDATE edge_devices SET status = 'revoked' WHERE id::text = %s AND community_id = %s AND status <> 'revoked'
                   RETURNING id, name""", (str(device_id), user["community_id"]))
    pc = cur.fetchone()
    if pc is None:
        raise ErrorComunidad("No existe esa mini PC o ya estaba revocada.")
    _auditar_pc(cur, user, "edge_device_revoked", pc["id"], pc["name"])


# ------------------------------------------------------------------ suspensión (soporte o el botón de Telegram de la plataforma)

def suspender(cur, community_id, actor="system") -> bool:
    cur.execute("""UPDATE communities SET status = 'suspendida', suspended_at = now() WHERE id::text = %s AND status <> 'suspendida'
                   RETURNING id""", (str(community_id),))
    fila = cur.fetchone()
    if fila:
        cur.execute("UPDATE sessions SET revoked_at = now() WHERE revoked_at IS NULL AND user_id IN (SELECT id FROM users WHERE community_id = %s)",
                    (fila["id"],))
        cur.execute("""INSERT INTO audit_log (actor_type, community_id, action, entity, entity_id, meta)
                       VALUES ('system', %s, 'community_suspended', 'community', %s, %s::jsonb)""",
                    (fila["id"], str(fila["id"]), json.dumps({"por": actor})))
    return bool(fila)


def reactivar(cur, community_id) -> bool:
    cur.execute("""UPDATE communities SET status = CASE WHEN EXISTS (SELECT 1 FROM payments p WHERE p.community_id = communities.id
                       AND p.status = 'succeeded') OR NOT self_registered THEN 'activa' ELSE 'pendiente_pago' END, suspended_at = NULL
                   WHERE id::text = %s AND status = 'suspendida' RETURNING id""", (str(community_id),))
    fila = cur.fetchone()
    if fila:
        cur.execute("""INSERT INTO audit_log (actor_type, community_id, action, entity, entity_id)
                       VALUES ('system', %s, 'community_reactivated', 'community', %s)""", (fila["id"], str(fila["id"])))
    return bool(fila)


def chat_plataforma() -> str:
    return (os.environ.get("PLATAFORMA_TELEGRAM_CHAT") or "").strip()


def avisar_plataforma(texto: str, community_id=None) -> None:
    """Aviso a la plataforma (tu Telegram), con un botón para suspender. Sin PLATAFORMA_TELEGRAM_CHAT, no hace nada."""
    chat = chat_plataforma()
    if not chat:
        return

    def enviar():
        from backend import alerts
        if alerts._client is None:
            return
        botones = {"inline_keyboard": [[{"text": "⛔ Suspender", "callback_data": f"cs:{community_id}"}]]} if community_id else None
        try:
            alerts._client.send_message(chat, texto, reply_markup=botones)
        except Exception:                               # noqa: BLE001
            log.warning("No se pudo avisar a la plataforma")
    threading.Thread(target=enviar, daemon=True).start()


def suspender_desde_telegram(chat_id, from_id, chat_type, community_id) -> bool:
    """El botón «Suspender»: solo vale desde el chat privado de la plataforma."""
    from backend import db
    plataforma = chat_plataforma()
    if not plataforma or str(chat_id) != plataforma or str(from_id) != plataforma or chat_type != "private":
        return False
    if not re.fullmatch(r"[0-9a-f\-]{36}", str(community_id or "")):
        return False
    with db.cursor() as cur:
        return suspender(cur, community_id, "telegram")


# ------------------------------------------------------------------ «Mi comunidad» y «Mi perfil»

def actualizar_comunidad(cur, user, nombre, tipo) -> None:
    nombre = _limpio(nombre, 80)
    if len(nombre) < 3:
        raise ErrorComunidad("Escribe el nombre de tu comunidad.")
    if tipo not in TIPOS:
        raise ErrorComunidad("Elige si es un hogar, una cuadra o un condominio.")
    cur.execute("UPDATE communities SET name = %s, kind = %s WHERE id = %s", (nombre, tipo, user["community_id"]))
    cur.execute("""INSERT INTO audit_log (actor_type, actor_id, community_id, action, entity, entity_id)
                   VALUES ('user', %s, %s, 'community_updated', 'community', %s)""", (str(user["id"]), user["community_id"], str(user["community_id"])))


def perfil(cur, user) -> dict:
    cur.execute("SELECT full_name, email, phone FROM users WHERE id = %s", (user["id"],))
    return dict(cur.fetchone())


def actualizar_perfil(cur, user, nombre, telefono, email, verificado=False) -> None:
    """
    Nombre y teléfono se cambian directo. El correo (es el usuario para entrar) exige `verificado`: la contraseña y el código de la
    app se comprueban ANTES, en otra transacción (así los intentos fallidos quedan guardados y cuentan para el bloqueo).
    """
    nombre = _limpio(nombre, 80)
    telefono = re.sub(r"[\s\-()]", "", str(telefono or ""))
    email = _limpio(email, 254).lower()
    if len(nombre) < 3:
        raise ErrorComunidad("Escribe tu nombre.")
    if telefono and not _TELEFONO.fullmatch(telefono):
        raise ErrorComunidad("El teléfono debe tener entre 9 y 15 dígitos.")
    actual = perfil(cur, user)
    if email != (actual["email"] or ""):
        if not _CORREO.fullmatch(email):
            raise ErrorComunidad("Escribe un correo válido.")
        if not verificado:
            raise ErrorComunidad("Para cambiar tu correo escribe tu contraseña actual.")
    if not email and not telefono:
        raise ErrorComunidad("Necesitas un correo o un teléfono para entrar.")
    cur.execute("SELECT 1 FROM users WHERE id <> %s AND (lower(email) = %s OR (phone IS NOT NULL AND phone = %s))",
                (user["id"], email or None, telefono or None))
    if cur.fetchone():
        raise ErrorComunidad("Ese correo o teléfono ya lo usa otra cuenta.")
    cur.execute("UPDATE users SET full_name = %s, phone = %s, email = %s WHERE id = %s", (nombre, telefono or None, email or None, user["id"]))
    cur.execute("""INSERT INTO audit_log (actor_type, actor_id, community_id, action, entity, entity_id, meta)
                   VALUES ('user', %s, %s, 'profile_updated', 'user', %s, %s::jsonb)""",
                (str(user["id"]), user["community_id"], str(user["id"]), json.dumps({"correo_cambiado": email != (actual["email"] or "")})))
