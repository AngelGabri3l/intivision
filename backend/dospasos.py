"""
Verificación en 2 pasos con app autenticadora (Microsoft Authenticator, Google Authenticator, Authy...).

  • TOTP según RFC 6238 (SHA-1, 6 dígitos, 30 s: los valores que aceptan todas las apps). Se acepta un paso de 30 s de diferencia
    por la hora del teléfono, y ningún código se acepta dos veces.
  • La clave de cada persona se guarda CIFRADA con MFA_CLAVE (Fernet). Sin MFA_CLAVE no se puede activar, y la obligación de los
    administradores queda en pausa (así una configuración incompleta nunca deja a nadie fuera).
  • 10 códigos de recuperación de un solo uso, guardados como hash, que se muestran una sola vez.
  • Al entrar, después de la contraseña: un paso pendiente de 5 minutos y 5 intentos (no es una sesión). Los errores cuentan para el
    bloqueo de la cuenta igual que una contraseña mala.
  • «Recordar este dispositivo 30 días»: identificador aleatorio de 256 bits, guardado como hash; 30 días FIJOS; solo se salta el
    código, la contraseña se pide siempre. Se borran al cambiar la contraseña, dejar de estar activa o cambiar la clave de la app
    (disparador de la base), al cerrar sesión en todos los dispositivos y al reiniciar la verificación.
  • Acciones delicadas (token de una mini PC, cambiar el correo, vincular Telegram, desactivar, ver códigos nuevos) piden el código
    otra vez, aunque el dispositivo sea de confianza.
  • Obligatoria para administradores: 14 días desde que la migración se aplica o desde su primer ingreso sin ella.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
import time

COOKIE_PENDIENTE = "intivision_mfa"
COOKIE_DISPOSITIVO = "intivision_dispositivo"
PASO_S, DIGITOS, VENTANA = 30, 6, 1
PENDIENTE_S, MAX_INTENTOS = 300, 5
DISPOSITIVO_DIAS, PLAZO_ADMIN_DIAS, N_CODIGOS = 30, 14, 10
EMISOR = "INTIVISION"
_ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"            # sin O, 0, I ni 1: no se confunden al copiarlos


class ErrorDosPasos(Exception):
    pass


# ------------------------------------------------------------------ TOTP (RFC 6238) con la biblioteca estándar

def generar_secreto() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp(secreto: str, instante: float | None = None, paso: int | None = None) -> str:
    clave = base64.b32decode(secreto.upper() + "=" * (-len(secreto) % 8))
    contador = paso if paso is not None else int((instante if instante is not None else time.time()) // PASO_S)
    h = hmac.new(clave, struct.pack(">Q", contador), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    numero = (struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % (10 ** DIGITOS)
    return str(numero).zfill(DIGITOS)


def _paso_valido(secreto: str, codigo: str, ultimo_paso, instante=None):
    """El paso de tiempo que corresponde al código (±1), si es posterior al último aceptado; si no, None."""
    codigo = re.sub(r"\s", "", str(codigo or ""))
    if not re.fullmatch(r"\d{6}", codigo):
        return None
    actual = int((instante if instante is not None else time.time()) // PASO_S)
    for p in range(actual - VENTANA, actual + VENTANA + 1):
        if (ultimo_paso is None or p > ultimo_paso) and hmac.compare_digest(totp(secreto, paso=p), codigo):
            return p
    return None


def uri(secreto: str, cuenta: str) -> str:
    from urllib.parse import quote
    return (f"otpauth://totp/{quote(EMISOR)}:{quote(cuenta)}?secret={secreto}&issuer={quote(EMISOR)}"
            f"&algorithm=SHA1&digits={DIGITOS}&period={PASO_S}")


def qr_svg(texto: str) -> str:
    import segno
    return segno.make(texto, error="m").svg_inline(scale=4, dark="#111111", light="#ffffff")


# ------------------------------------------------------------------ cifrado de la clave

def configurado() -> bool:
    try:
        _fernet()
        return True
    except Exception:                                    # noqa: BLE001
        return False


def _fernet():
    from cryptography.fernet import Fernet
    return Fernet((os.environ.get("MFA_CLAVE") or "").strip().encode())


def _cifrar(texto: str) -> str:
    return _fernet().encrypt(texto.encode()).decode()


def _descifrar(texto: str) -> str:
    return _fernet().decrypt(texto.encode()).decode()


def _hash(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()


def _auditar(cur, user_id, community_id, accion, meta=None):
    cur.execute("""INSERT INTO audit_log (actor_type, actor_id, community_id, action, entity, entity_id, meta)
                   VALUES ('user', %s, %s, %s, 'user', %s, %s::jsonb)""",
                (str(user_id), community_id, accion, str(user_id), json.dumps(meta or {})))


def _avisar(user_id, texto):
    import threading
    from backend import alerts
    threading.Thread(target=alerts.notify_user, args=(user_id, texto), daemon=True).start()


# ------------------------------------------------------------------ estado y activación

def estado(cur, user_id) -> dict:
    cur.execute("""SELECT u.totp_enabled_at, u.totp_pending_enc IS NOT NULL AS preparando, u.mfa_deadline, u.role, u.email,
                          (SELECT count(*) FROM mfa_recovery_codes c WHERE c.user_id = u.id AND c.used_at IS NULL) AS codigos
                   FROM users u WHERE u.id = %s""", (user_id,))
    e = dict(cur.fetchone())
    e["activa"] = e["totp_enabled_at"] is not None
    e["configurado"] = configurado()
    return e


def iniciar(cur, user) -> dict:
    """Prepara una clave nueva (aún no activa) y devuelve lo que muestra la pantalla: la clave escrita, el enlace y el QR."""
    if not configurado():
        raise ErrorDosPasos("La verificación en 2 pasos aún no está configurada en el servidor (falta MFA_CLAVE).")
    secreto = generar_secreto()
    cur.execute("UPDATE users SET totp_pending_enc = %s WHERE id = %s", (_cifrar(secreto), user["id"]))
    cur.execute("SELECT coalesce(email, phone, full_name) AS cuenta FROM users WHERE id = %s", (user["id"],))
    enlace = uri(secreto, cur.fetchone()["cuenta"])
    return {"secreto": " ".join(secreto[i:i + 4] for i in range(0, len(secreto), 4)), "uri": enlace, "qr": qr_svg(enlace)}


def _codigos_nuevos(cur, user_id) -> list[str]:
    cur.execute("DELETE FROM mfa_recovery_codes WHERE user_id = %s", (user_id,))
    codigos = []
    for _ in range(N_CODIGOS):
        c = "".join(secrets.choice(_ALFABETO) for _ in range(8))
        codigos.append(f"{c[:4]}-{c[4:]}")
        cur.execute("INSERT INTO mfa_recovery_codes (user_id, code_hash) VALUES (%s, %s)", (user_id, _hash(c)))
    return codigos


def confirmar(cur, user, codigo) -> list[str]:
    """Activa la clave preparada si el código de la app es correcto. Devuelve los códigos de recuperación (se ven una sola vez)."""
    cur.execute("SELECT totp_pending_enc FROM users WHERE id = %s FOR UPDATE", (user["id"],))
    fila = cur.fetchone()
    if not fila or not fila["totp_pending_enc"]:
        raise ErrorDosPasos("Primero escanea el código QR.")
    secreto = _descifrar(fila["totp_pending_enc"])
    paso = _paso_valido(secreto, codigo, None)
    if paso is None:
        raise ErrorDosPasos("El código no coincide. Revisa que la hora de tu teléfono esté en automático y escribe el código actual.")
    cur.execute("""UPDATE users SET totp_secret_enc = %s, totp_pending_enc = NULL, totp_enabled_at = now(), totp_last_step = %s
                   WHERE id = %s""", (_cifrar(secreto), paso, user["id"]))
    codigos = _codigos_nuevos(cur, user["id"])
    _auditar(cur, user["id"], user["community_id"], "mfa_enabled")
    _avisar(user["id"], "🔐 Activaste la verificación en 2 pasos en INTIVISION. Si no fuiste tú, escríbenos de inmediato.")
    return codigos


# ------------------------------------------------------------------ verificar un código (TOTP o de recuperación)

def _bloqueada(cur, user_id) -> bool:
    cur.execute("SELECT locked_until IS NOT NULL AND locked_until > now() AS b FROM users WHERE id = %s", (user_id,))
    return bool((cur.fetchone() or {}).get("b"))


def _contar_fallo(cur, user_id):
    from backend import auth
    cur.execute("""UPDATE users SET failed_attempts = CASE WHEN failed_attempts + 1 >= %s THEN 0 ELSE failed_attempts + 1 END,
                          locked_until = CASE WHEN failed_attempts + 1 >= %s THEN now() + make_interval(mins => %s) ELSE locked_until END
                   WHERE id = %s""", (auth.MAX_FAILED_ATTEMPTS, auth.MAX_FAILED_ATTEMPTS, auth.LOCK_MINUTES, user_id))


def verificar(cur, user_id, codigo, permitir_recuperacion=False) -> str | None:
    """'totp' o 'recuperacion' si el código vale (y lo consume); None si no. No cuenta fallos: eso lo decide quien llama."""
    cur.execute("SELECT totp_secret_enc, totp_last_step FROM users WHERE id = %s FOR UPDATE", (user_id,))
    fila = cur.fetchone()
    if not fila or not fila["totp_secret_enc"]:
        return None
    paso = _paso_valido(_descifrar(fila["totp_secret_enc"]), codigo, fila["totp_last_step"])
    if paso is not None:
        cur.execute("UPDATE users SET totp_last_step = %s, failed_attempts = 0 WHERE id = %s", (paso, user_id))
        return "totp"
    limpio = re.sub(r"[\s\-]", "", str(codigo or "")).upper()
    if permitir_recuperacion and re.fullmatch(r"[A-Z2-9]{8}", limpio):
        cur.execute("""UPDATE mfa_recovery_codes SET used_at = now() WHERE id = (SELECT id FROM mfa_recovery_codes
                       WHERE user_id = %s AND code_hash = %s AND used_at IS NULL LIMIT 1) RETURNING id""", (user_id, _hash(limpio)))
        if cur.fetchone():
            cur.execute("UPDATE users SET failed_attempts = 0 WHERE id = %s", (user_id,))
            return "recuperacion"
    return None


def comprobar_identidad(cur, user, clave=None, codigo=None, permitir_recuperacion=False) -> str | None:
    """
    Contraseña (si se pasa) y código de la app (si la persona tiene la verificación activa). Devuelve el error, o None si está bien.
    IMPORTANTE: los fallos se registran en la transacción de `cur`. Llama a esta función en su PROPIA transacción y no lances una
    excepción dentro de ella: un error lanzado ahí desharía el conteo de intentos y no habría bloqueo.
    """
    if clave is not None:
        from backend import cuenta
        ok, mensaje = cuenta.verificar_clave(cur, user["id"], clave)
        if not ok:
            return mensaje
    cur.execute("SELECT totp_enabled_at IS NOT NULL AS activa FROM users WHERE id = %s", (user["id"],))
    if not (cur.fetchone() or {}).get("activa"):
        return None
    if _bloqueada(cur, user["id"]):
        return "Demasiados intentos. Espera unos minutos e inténtalo de nuevo."
    if verificar(cur, user["id"], codigo, permitir_recuperacion=permitir_recuperacion) is None:
        _contar_fallo(cur, user["id"])
        return ("Escribe un código actual de tu app o uno de tus códigos de recuperación." if permitir_recuperacion
                else "Para esta acción escribe el código actual de tu app autenticadora.")
    return None


def exigir_codigo(cur, user, codigo) -> str | None:
    """Para acciones delicadas (ver comprobar_identidad: en su propia transacción)."""
    return comprobar_identidad(cur, user, None, codigo)


def desactivar(cur, user):
    """Apaga la verificación. La identidad (contraseña y código) se comprueba ANTES, en otra transacción."""
    _apagar(cur, user["id"])
    _auditar(cur, user["id"], user["community_id"], "mfa_disabled")
    _avisar(user["id"], "⚠️ Se desactivó la verificación en 2 pasos de tu cuenta de INTIVISION. Si no fuiste tú, cambia tu contraseña ya.")


def _apagar(cur, user_id):
    cur.execute("""UPDATE users SET totp_secret_enc = NULL, totp_pending_enc = NULL, totp_enabled_at = NULL, totp_last_step = NULL,
                          mfa_deadline = CASE WHEN role = 'community_admin' THEN now() ELSE mfa_deadline END WHERE id = %s""", (user_id,))
    cur.execute("DELETE FROM mfa_recovery_codes WHERE user_id = %s", (user_id,))
    cur.execute("DELETE FROM trusted_devices WHERE user_id = %s", (user_id,))
    cur.execute("DELETE FROM mfa_pending WHERE user_id = %s", (user_id,))


def regenerar_codigos(cur, user) -> list[str]:
    """Códigos nuevos. El código de la app se comprueba ANTES, en otra transacción."""
    codigos = _codigos_nuevos(cur, user["id"])
    _auditar(cur, user["id"], user["community_id"], "mfa_codes_regenerated")
    return codigos


def reiniciar(cur, user_id, por="soporte") -> bool:
    """Soporte o la administración: borra la verificación de alguien que perdió su teléfono y sus códigos."""
    cur.execute("SELECT community_id, totp_enabled_at FROM users WHERE id::text = %s", (str(user_id),))
    fila = cur.fetchone()
    if not fila:
        return False
    _apagar(cur, user_id)
    _auditar(cur, user_id, fila["community_id"], "mfa_reset", {"por": por})
    _avisar(user_id, "🔐 Se reinició la verificación en 2 pasos de tu cuenta. Vuelve a activarla en «Mi cuenta».")
    return True


# ------------------------------------------------------------------ al entrar

def paso_al_entrar(cur, user, cookie_dispositivo) -> str:
    """'listo' (sin verificación o con un dispositivo de confianza vigente) o 'codigo' (hay que pedir el código)."""
    cur.execute("SELECT totp_enabled_at IS NOT NULL AS activa, mfa_deadline, role FROM users WHERE id = %s", (user["id"],))
    u = cur.fetchone()
    if not u["activa"]:
        if u["role"] == "community_admin" and u["mfa_deadline"] is None:      # primer ingreso de un administrador sin ella
            cur.execute("UPDATE users SET mfa_deadline = now() + make_interval(days => %s) WHERE id = %s", (PLAZO_ADMIN_DIAS, user["id"]))
        return "listo"
    if cookie_dispositivo and len(cookie_dispositivo) <= 100:
        cur.execute("""UPDATE trusted_devices SET last_used_at = now() WHERE token_hash = %s AND user_id = %s AND expires_at > now()
                       RETURNING id""", (_hash(cookie_dispositivo), user["id"]))
        if cur.fetchone():
            return "listo"
    return "codigo"


def crear_pendiente(cur, user_id) -> str:
    token = secrets.token_urlsafe(32)
    cur.execute("DELETE FROM mfa_pending WHERE user_id = %s OR expires_at < now()", (user_id,))
    cur.execute("INSERT INTO mfa_pending (token_hash, user_id, expires_at) VALUES (%s, %s, now() + make_interval(secs => %s))",
                (_hash(token), user_id, PENDIENTE_S))
    return token


def pendiente_valido(cur, token) -> bool:
    if not token or len(token) > 100:
        return False
    cur.execute("SELECT 1 FROM mfa_pending WHERE token_hash = %s AND expires_at > now() AND attempts < %s", (_hash(token), MAX_INTENTOS))
    return cur.fetchone() is not None


def resolver_pendiente(cur, token, codigo):
    """
    (user, metodo, None) si el código es correcto; (None, None, mensaje) si no. No lanza después de escribir: cada error debe quedar
    guardado (intentos del paso y bloqueo de la cuenta) aunque la respuesta sea un error.
    """
    if not token or len(token) > 100:
        return None, None, "La verificación venció. Vuelve a iniciar sesión."
    cur.execute("""SELECT p.user_id, p.attempts, u.community_id, u.role, u.full_name FROM mfa_pending p JOIN users u ON u.id = p.user_id
                   WHERE p.token_hash = %s AND p.expires_at > now() AND u.status = 'active' FOR UPDATE OF p""", (_hash(token),))
    p = cur.fetchone()
    if p is None or p["attempts"] >= MAX_INTENTOS:
        return None, None, "La verificación venció. Vuelve a iniciar sesión."
    if _bloqueada(cur, p["user_id"]):
        cur.execute("DELETE FROM mfa_pending WHERE token_hash = %s", (_hash(token),))
        return None, None, "Demasiados intentos. Espera unos minutos y vuelve a iniciar sesión."
    metodo = verificar(cur, p["user_id"], codigo, permitir_recuperacion=True)
    if metodo is None:
        cur.execute("UPDATE mfa_pending SET attempts = attempts + 1 WHERE token_hash = %s", (_hash(token),))
        _contar_fallo(cur, p["user_id"])
        return None, None, "El código no es correcto."
    cur.execute("DELETE FROM mfa_pending WHERE token_hash = %s", (_hash(token),))
    user = {"id": p["user_id"], "community_id": p["community_id"], "role": p["role"], "full_name": p["full_name"]}
    if metodo == "recuperacion":
        cur.execute("SELECT count(*) AS n FROM mfa_recovery_codes WHERE user_id = %s AND used_at IS NULL", (p["user_id"],))
        quedan = cur.fetchone()["n"]
        _auditar(cur, p["user_id"], p["community_id"], "mfa_recovery_used", {"quedan": quedan})
        _avisar(p["user_id"], f"🔐 Se usó un código de recuperación para entrar a tu cuenta. Te quedan {quedan}. Si no fuiste tú, "
                              "cambia tu contraseña ya.")
    return user, metodo, None


# ------------------------------------------------------------------ dispositivos de confianza

def etiqueta(user_agent: str) -> str:
    ua = user_agent or ""
    navegador = ("Edge" if "Edg/" in ua else "Opera" if "OPR/" in ua else "Chrome" if "Chrome/" in ua else
                 "Firefox" if "Firefox/" in ua else "Safari" if "Safari/" in ua else "Navegador")
    sistema = ("Android" if "Android" in ua else "iPhone" if "iPhone" in ua else "iPad" if "iPad" in ua else "Windows" if "Windows" in ua
               else "Mac" if "Mac OS" in ua else "Linux" if "Linux" in ua else "otro sistema")
    return f"{navegador} en {sistema}"


def recordar(cur, user_id, user_agent) -> str:
    token = secrets.token_urlsafe(32)
    cur.execute("""INSERT INTO trusted_devices (user_id, token_hash, label, expires_at) VALUES (%s, %s, %s, now() + make_interval(days => %s))""",
                (user_id, _hash(token), etiqueta(user_agent), DISPOSITIVO_DIAS))
    return token


def dispositivos(cur, user_id) -> list[dict]:
    cur.execute("""SELECT id, label, created_at, expires_at, last_used_at FROM trusted_devices WHERE user_id = %s AND expires_at > now()
                   ORDER BY created_at DESC""", (user_id,))
    return [dict(r) for r in cur.fetchall()]


def quitar_dispositivos(cur, user_id, device_id=None) -> int:
    if device_id is None:
        cur.execute("DELETE FROM trusted_devices WHERE user_id = %s", (user_id,))
    else:
        cur.execute("DELETE FROM trusted_devices WHERE user_id = %s AND id = %s", (user_id, int(device_id)))
    return cur.rowcount


def obligatoria_vencida(user) -> bool:
    """Administrador sin verificación cuyo plazo ya pasó (solo si el servidor tiene MFA_CLAVE: si no, nadie queda fuera)."""
    plazo = user.get("mfa_plazo")
    return (user.get("role") == "community_admin" and not user.get("mfa_activa") and plazo is not None
            and plazo <= datetime.datetime.now(datetime.timezone.utc) and configurado())
