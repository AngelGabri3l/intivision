"""
Cuadras aliadas: cooperación entre comunidades cercanas, con consentimiento de ambas y por decisión humana.

  • Visibilidad: una comunidad solo aparece en la búsqueda de otras si su administración marca «visible para alianzas»
    (apagado por defecto) y tiene fijado el centro de su cuadra.
  • Búsqueda: el administrador ve las comunidades visibles dentro de SU radio (300 m a 2 km), con el nombre y una distancia
    aproximada («a menos de 500 m»). Nunca coordenadas, personas ni cámaras.
  • Alianza: una solicitud que la otra administración acepta, rechaza o bloquea; vence a los 7 días; cualquiera la revoca después.
  • Aviso: MANUAL, solo texto (sin fotos, sin descripción de IA, sin direcciones supuestas), a la administración y los vigilantes
    de las aliadas. Con topes por día. Las cámaras de cada comunidad siguen completamente aisladas.
"""
from __future__ import annotations

import json

RADIOS = (500, 1000, 1500, 2000)
MAX_SOLICITUDES_DIA, MAX_AVISOS_DIA, SOLICITUD_DIAS = 10, 5, 7
_DIST = """(6371000 * 2 * asin(sqrt(power(sin(radians(o.center_lat - m.center_lat) / 2), 2)
            + cos(radians(m.center_lat)) * cos(radians(o.center_lat)) * power(sin(radians(o.center_lng - m.center_lng) / 2), 2))))"""


class ErrorAlianza(Exception):
    pass


def _vencer(cur):
    """Las solicitudes pendientes que pasaron su plazo dejan de bloquear el par (se marcan vencidas)."""
    cur.execute("UPDATE community_links SET status = 'vencida' WHERE status = 'pendiente' AND expires_at <= now()")


def _activa(cur, user):
    from backend import comunidades
    try:
        comunidades.exigir_activa(cur, user["community_id"], "usar las cuadras aliadas")
    except comunidades.ErrorComunidad as e:
        raise ErrorAlianza(e.mensaje) from None


def _solo_admin(user):
    if user["role"] != "community_admin":
        raise ErrorAlianza("Solo la administración gestiona las cuadras aliadas.")


def _auditar(cur, user, accion, meta):
    cur.execute("""INSERT INTO audit_log (actor_type, actor_id, community_id, action, entity, entity_id, meta)
                   VALUES ('user', %s, %s, %s, 'community', %s, %s::jsonb)""",
                (str(user["id"]), user["community_id"], accion, str(user["community_id"]), json.dumps(meta)))


def configuracion(cur, user) -> dict:
    cur.execute("SELECT name, center_lat, center_lng, alliance_visible, alliance_radius_m FROM communities WHERE id = %s", (user["community_id"],))
    return dict(cur.fetchone())


def configurar(cur, user, visible: bool, radio, lat, lng):
    _solo_admin(user)
    try:
        radio = int(radio)
        lat = float(lat) if str(lat).strip() else None
        lng = float(lng) if str(lng).strip() else None
    except (TypeError, ValueError):
        raise ErrorAlianza("Las coordenadas o el radio no son válidos.") from None
    if radio not in RADIOS:
        raise ErrorAlianza("Elige un radio de 500 m, 1 km, 1.5 km o 2 km.")
    if (lat is None) != (lng is None) or (lat is not None and not (-90 <= lat <= 90 and -180 <= lng <= 180)):
        raise ErrorAlianza("Escribe la latitud y la longitud del centro de tu cuadra.")
    if visible and lat is None:
        raise ErrorAlianza("Para ser visible, primero fija el centro de tu cuadra.")
    cur.execute("""UPDATE communities SET alliance_visible = %s, alliance_radius_m = %s, center_lat = %s, center_lng = %s WHERE id = %s""",
                (bool(visible), radio, lat, lng, user["community_id"]))
    _auditar(cur, user, "alliance_settings", {"visible": bool(visible), "radio": radio})


def _banda(metros: float) -> str:
    return "a menos de 500 m" if metros < 500 else "entre 500 m y 1 km" if metros < 1000 else "entre 1 y 2 km"


def cercanas(cur, user) -> list[dict]:
    """Comunidades visibles dentro del radio de la mía: nombre, distancia aproximada y estado del vínculo. Nada más."""
    _solo_admin(user)
    _vencer(cur)
    cur.execute(f"""SELECT o.id::text AS id, o.name, {_DIST} AS metros,
                           (SELECT l.status FROM community_links l WHERE l.status IN ('pendiente', 'aceptada', 'bloqueada')
                              AND LEAST(l.from_community, l.to_community) = LEAST(m.id, o.id)
                              AND GREATEST(l.from_community, l.to_community) = GREATEST(m.id, o.id)) AS vinculo
                    FROM communities m JOIN communities o ON o.id <> m.id AND o.alliance_visible
                         AND o.center_lat IS NOT NULL AND o.center_lng IS NOT NULL
                    WHERE m.id = %s AND m.center_lat IS NOT NULL AND m.center_lng IS NOT NULL AND {_DIST} <= m.alliance_radius_m
                    ORDER BY metros LIMIT 20""", (user["community_id"],))
    return [{"id": r["id"], "name": r["name"], "banda": _banda(float(r["metros"])), "vinculo": r["vinculo"]} for r in cur.fetchall()]


def _admins(cur, community_id):
    cur.execute("SELECT id FROM users WHERE community_id = %s AND role = 'community_admin' AND status = 'active'", (community_id,))
    return [r["id"] for r in cur.fetchall()]


def solicitar(cur, user, destino) -> list:
    """Pide una alianza. Devuelve [(user_id, texto)] para avisar a la otra administración."""
    _solo_admin(user)
    _activa(cur, user)
    if destino not in {c["id"] for c in cercanas(cur, user)}:
        raise ErrorAlianza("Esa comunidad no está disponible para alianzas dentro de tu radio.")
    cur.execute("""SELECT count(*) AS n FROM community_links WHERE from_community = %s AND created_at > now() - interval '1 day'""",
                (user["community_id"],))
    if cur.fetchone()["n"] >= MAX_SOLICITUDES_DIA:
        raise ErrorAlianza(f"Ya enviaste {MAX_SOLICITUDES_DIA} solicitudes hoy.")
    cur.execute("SAVEPOINT pedir")
    try:
        cur.execute("""INSERT INTO community_links (from_community, to_community, requested_by, expires_at)
                       VALUES (%s, %s, %s, now() + make_interval(days => %s)) RETURNING id""",
                    (user["community_id"], destino, user["id"], SOLICITUD_DIAS))
    except Exception:                                    # noqa: BLE001 - ya hay un vínculo vivo entre ambas
        cur.execute("ROLLBACK TO SAVEPOINT pedir")
        raise ErrorAlianza("Ya existe una solicitud o una alianza con esa comunidad.") from None
    _auditar(cur, user, "alliance_requested", {"destino": destino})
    nombre = configuracion(cur, user)["name"]
    return [(a, f"🏘️ La comunidad «{nombre}» quiere ser cuadra aliada de la tuya. Acéptala o recházala en la aplicación (Cuadras aliadas).")
            for a in _admins(cur, destino)]


def responder(cur, user, link_id, accion) -> list:
    """aceptar | rechazar | bloquear (quien la recibió) · revocar (cualquiera de las dos, si está aceptada)."""
    _solo_admin(user)
    cur.execute("""SELECT id, from_community::text AS de, to_community::text AS para, status, expires_at > now() AS vigente
                   FROM community_links WHERE id = %s FOR UPDATE""", (int(link_id),))
    l = cur.fetchone()
    mia = str(user["community_id"])
    if l is None or mia not in (l["de"], l["para"]):
        raise ErrorAlianza("No existe esa solicitud.")
    if accion in ("aceptar", "rechazar", "bloquear"):
        if l["para"] != mia or l["status"] != "pendiente":
            raise ErrorAlianza("Esa solicitud ya no se puede responder.")
        if not l["vigente"]:
            raise ErrorAlianza("La solicitud venció.")       # queda marcada como vencida al volver a consultar la página
        nuevo = {"aceptar": "aceptada", "rechazar": "rechazada", "bloquear": "bloqueada"}[accion]
    elif accion == "revocar":
        if l["status"] != "aceptada":
            raise ErrorAlianza("Solo se revoca una alianza aceptada.")
        nuevo = "revocada"
    else:
        raise ErrorAlianza("Acción no válida.")
    cur.execute("UPDATE community_links SET status = %s, responded_by = %s, responded_at = now() WHERE id = %s", (nuevo, user["id"], l["id"]))
    _auditar(cur, user, "alliance_" + nuevo, {"vinculo": l["id"]})
    if nuevo == "aceptada":
        nombre = configuracion(cur, user)["name"]
        return [(a, f"🤝 «{nombre}» aceptó la alianza: ahora pueden avisarse incidentes entre cuadras.") for a in _admins(cur, l["de"])]
    return []


def vinculos(cur, user) -> dict:
    _solo_admin(user)
    _vencer(cur)
    cur.execute("""SELECT l.id, l.status, l.from_community::text AS de, l.to_community::text AS para, l.expires_at,
                          cd.name AS nombre_de, cp.name AS nombre_para
                   FROM community_links l JOIN communities cd ON cd.id = l.from_community JOIN communities cp ON cp.id = l.to_community
                   WHERE (l.from_community = %s OR l.to_community = %s) AND l.status IN ('pendiente', 'aceptada')
                   ORDER BY l.created_at DESC""", (user["community_id"], user["community_id"]))
    mia = str(user["community_id"])
    out = {"recibidas": [], "enviadas": [], "aliadas": []}
    for r in cur.fetchall():
        otra = r["nombre_para"] if r["de"] == mia else r["nombre_de"]
        fila = {"id": r["id"], "nombre": otra, "vence": r["expires_at"]}
        if r["status"] == "aceptada":
            out["aliadas"].append(fila)
        elif r["para"] == mia:
            out["recibidas"].append(fila)
        else:
            out["enviadas"].append(fila)
    return out


def avisar(cur, user, texto: str) -> dict:
    """Aviso MANUAL y solo de texto a la administración y los vigilantes de cada cuadra aliada."""
    _solo_admin(user)
    _activa(cur, user)
    texto = " ".join((texto or "").split())
    if not 5 <= len(texto) <= 280:
        raise ErrorAlianza("Escribe el aviso (entre 5 y 280 caracteres).")
    cur.execute("""SELECT count(*) AS n FROM announcements WHERE origin_community = %s AND kind = 'aliada' AND created_at > now() - interval '1 day'""",
                (user["community_id"],))
    if cur.fetchone()["n"] >= MAX_AVISOS_DIA:
        raise ErrorAlianza(f"Tu comunidad ya envió {MAX_AVISOS_DIA} avisos a aliadas hoy.")
    cur.execute("""SELECT CASE WHEN from_community = %s THEN to_community ELSE from_community END AS otra FROM community_links
                   WHERE status = 'aceptada' AND (from_community = %s OR to_community = %s)""",
                (user["community_id"], user["community_id"], user["community_id"]))
    destinos = [r["otra"] for r in cur.fetchall()]
    if not destinos:
        raise ErrorAlianza("Todavía no tienes cuadras aliadas.")
    nombre = configuracion(cur, user)["name"]
    total = 0
    for com in destinos:
        cur.execute("""INSERT INTO announcements (community_id, author_id, audience, title, body, kind, origin_community)
                       VALUES (%s, %s, 'seguridad', %s, %s, 'aliada', %s) RETURNING id""",
                    (com, user["id"], f"Aviso de la cuadra aliada «{nombre}»"[:120], texto, user["community_id"]))
        aid = cur.fetchone()["id"]
        cur.execute("""INSERT INTO announcement_deliveries (announcement_id, user_id, channel_id)
                       SELECT %s, u.id, ch.id FROM users u
                       JOIN LATERAL (SELECT id FROM notification_channels ch WHERE ch.user_id = u.id AND ch.kind = 'telegram' AND ch.is_active
                                     AND ch.verified_at IS NOT NULL AND ch.chat_id IS NOT NULL LIMIT 1) ch ON true
                       WHERE u.community_id = %s AND u.status = 'active' AND u.role IN ('community_admin', 'guard')
                       ON CONFLICT DO NOTHING""", (aid, com))
        total += cur.rowcount
        cur.execute("""UPDATE announcements SET recipients = (SELECT count(*) FROM users WHERE community_id = %s AND status = 'active'
                       AND role IN ('community_admin', 'guard')) WHERE id = %s""", (com, aid))
    _auditar(cur, user, "alliance_alert", {"aliadas": len(destinos), "telegram": total})
    return {"aliadas": len(destinos), "telegram": total}
