"""
HTML de las pantallas de cámaras (/cameras y /cameras/{id}). Todo lo que viene de la base de datos o de lo
que escribió un usuario se escapa antes de entrar a la página.
"""
import datetime
import html
import logging
import os
import re
from urllib.parse import urlencode

from backend import alerts, auth, cameras, hitl
from backend.suscripciones import fecha as suscripciones_fecha, soles as suscripciones_soles

log = logging.getLogger("pages")

TEMPLATES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
SOURCE_LABELS = {"browser": "Cámara web", "video": "Video", "edge": "Mini PC"}


def esc(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def fill(template, **values):
    """
    Sustituye {nombre} en UNA sola pasada. Lo que se inserta no se vuelve a interpretar: si un usuario
    se llamara «{cards}» o escribiera «{error}», no podría colar contenido en la página.
    """
    patron = r"\{(" + "|".join(re.escape(k) for k in values) + r")\}"
    return re.sub(patron, lambda m: values[m.group(1)], template)


def read_template(name) -> str:
    with open(os.path.join(TEMPLATES_DIR, name), encoding="utf-8") as fh:
        return fh.read()


def role_text(user) -> str:
    from backend import acceso
    return acceso.nombre_rol(user)


def pending_link(user, active=None) -> str:
    """
    El enlace «Pendientes (n)» del menú, solo para administradores. Si la base de datos falla, la página sigue
    funcionando: el enlace aparece sin número.
    """
    if user.get("role") != "community_admin":
        return ""
    try:
        n = hitl.pending_count(user)
    except Exception:
        log.warning("No se pudo contar las alertas pendientes para el menú", exc_info=True)
        n = 0
    actual = ' aria-current="page"' if active == "pendientes" else ""
    return f'<a class="pestana" id="nav-pendientes" href="/admin/pendientes"{actual}>Pendientes{f" ({n})" if n else ""}</a>'


def equipos_link(user, active=None) -> str:
    """El enlace «Equipos» del menú, solo para administradores."""
    if user.get("role") != "community_admin":
        return ""
    actual = ' aria-current="page"' if active == "equipos" else ""
    return f'<a class="pestana" id="nav-equipos" href="/admin/equipos"{actual}>Equipos</a>'


def panel_link(user, active=None) -> str:
    """El enlace «Panel» del menú, solo para administradores."""
    if user.get("role") != "community_admin":
        return ""
    actual = ' aria-current="page"' if active == "panel" else ""
    return f'<a class="pestana" id="nav-panel" href="/admin"{actual}>Panel</a>'


def mapa_link(user, active=None) -> str:
    """El enlace «Mapa» del menú, solo para administradores."""
    if user.get("role") != "community_admin":
        return ""
    actual = ' aria-current="page"' if active == "mapa" else ""
    return f'<a class="pestana" id="nav-mapa" href="/admin/mapa"{actual}>Mapa</a>'


def admin_links(user, active=None) -> str:
    """Los enlaces que solo ve un administrador: Panel, Mapa, Pendientes (con su número) y Equipos."""
    return panel_link(user, active) + pending_link(user, active) + equipos_link(user, active) + personas_link(user, active)


def personas_link(user, active=None) -> str:
    if user.get("role") != "community_admin":
        return ""
    actual = ' aria-current="page"' if active == "personas" else ""
    return f'<a class="pestana" href="/admin/personas"{actual}>Personas</a>'


# Las pantallas se agrupan: el menú del nombre lleva a la primera pestaña de cada grupo, y dentro del grupo unas pestañas permiten
# pasar de una a otra. Las direcciones de siempre siguen funcionando.
GRUPOS = [
    {"id": "casa", "titulo": "Mi casa", "roles": ("resident", "community_admin"), "menu": True,
     "pestanas": [("modos", "/modos", "Modo de la casa"), ("familia", "/familia", "Familia"), ("plan", "/plan", "Mi plan")]},
    {"id": "comunidad", "titulo": "Mi comunidad", "roles": ("community_admin",), "menu": True,
     "pestanas": [("mi-comunidad", "/mi-comunidad", "Datos"), ("aliadas", "/aliadas", "Cuadras aliadas")]},
    {"id": "cuenta", "titulo": "Mi cuenta", "roles": None, "menu": True,
     "pestanas": [("mi-perfil", "/mi-perfil", "Perfil"), ("cuenta", "/cuenta/contrasena", "Contraseña"),
                  ("dospasos", "/cuenta/2fa", "Verificación en 2 pasos")]},
    {"id": "camaras", "titulo": "Cámaras", "roles": ("resident", "community_admin"), "menu": False,
     "pestanas": [("camaras", "/cameras", "Cámaras"), ("asistente", "/asistente", "Pregúntale a tus cámaras")]},
    {"id": "panel", "titulo": "Panel", "roles": ("community_admin",), "menu": False,
     "pestanas": [("panel", "/admin", "Resumen"), ("mapa", "/admin/mapa", "Mapa")]},
    {"id": "equipos", "titulo": "Equipos", "roles": ("community_admin",), "menu": False,
     "pestanas": [("equipos", "/admin/equipos", "Cámaras y fuentes"), ("minipc", "/admin/minipc", "Mini PC")]},
]
# En la barra principal, una pestaña de un grupo marca como activa la entrada del grupo.
_EN_LA_BARRA = {"mapa": "panel", "minipc": "equipos", "asistente": "camaras"}


def _grupos_de(user):
    rol = user.get("role")
    return [dict(g, claves=[c for c, _, _ in g["pestanas"]], inicio=g["pestanas"][0][1])
            for g in GRUPOS if g["roles"] is None or rol in g["roles"]]


def _grupos_menu(user):
    return [g for g in _grupos_de(user) if g["menu"]]


def aviso_dos_pasos(user, active=None) -> str:
    """Administración sin verificación en 2 pasos: una línea con la fecha límite (si el servidor ya puede activarla)."""
    from backend import dospasos
    if (user.get("role") != "community_admin" or user.get("mfa_activa") or not user.get("mfa_plazo") or active == "dospasos"
            or not dospasos.configurado()):
        return ""
    return ('<div class="aviso-2fa" role="note"><div class="contenedor">Activa tu verificación en 2 pasos antes del '
            f'{suscripciones_fecha(user["mfa_plazo"])}. <a href="/cuenta/2fa">Activar</a></div></div>')


def subpestanas(user, active) -> str:
    """Las pestañas del grupo de la pantalla actual (vacío si la pantalla no pertenece a un grupo)."""
    for g in _grupos_de(user):
        if active in g["claves"]:
            enlaces = ""
            for c, h, t in g["pestanas"]:
                actual = ' aria-current="page"' if c == active else ""      # fuera del f-string: Python 3.11 no admite «\\» dentro de {}
                enlaces += f'<a class="subpestana" href="{h}"{actual}>{t}</a>'
            return (f'<nav aria-label="{esc(g["titulo"])}" class="subpestanas"><div class="contenedor subpestanas__fila">{enlaces}</div></nav>')
    return ""


def menu_usuario(user, active) -> str:
    """
    El nombre de la persona abre un menú corto: Mi casa (modo, familia y plan), Mi comunidad (solo administración), Mi cuenta y
    Cerrar sesión. Es un <details>: funciona sin JavaScript; un script pequeño lo cierra con Esc o al tocar fuera.
    """
    def enlace(href, texto, clave=None):
        actual = ' aria-current="page"' if clave and clave == active else ""
        return f'<a href="{href}"{actual}>{texto}</a>'
    nombre = (user["full_name"] or "").strip() or "Mi cuenta"
    return ('<details class="menu-usuario"><summary class="menu-usuario__boton">'
            f'<span class="menu-usuario__avatar" aria-hidden="true">{esc(nombre[:1].upper())}</span>'
            f'<span class="menu-usuario__texto"><span class="menu-usuario__nombre">{esc(nombre)}</span>'
            f'<span class="menu-usuario__rol">{role_text(user)}</span></span>'
            '<span class="menu-usuario__flecha" aria-hidden="true">▾</span><span class="solo-lectores">Menú de tu cuenta</span></summary>'
            '<div class="menu-usuario__panel">'
            f'<div class="menu-usuario__cabecera"><strong>{esc(nombre)}</strong><span>{role_text(user)}</span></div>'
            + "".join(enlace(g["inicio"], g["titulo"], active if active in g["claves"] else None)
                      for g in _grupos_menu(user))
            + '<form method="post" action="/logout"><button class="menu-usuario__salir" type="submit">Cerrar sesión</button></form>'
            '</div></details>')


def nav(user, active) -> str:
    """
    La cabecera completa menos su marco: en la primera fila la marca, y a la derecha el usuario con «Cerrar sesión»; en la segunda, las
    pestañas. El vecino ve Cámaras y Alertas; el administrador, además, Panel, Mapa, Pendientes y Equipos.
    """
    barra = _EN_LA_BARRA.get(active, active)

    def pestana(href, texto, clave):
        actual = ' aria-current="page"' if clave == barra else ""
        return f'<a class="pestana" href="{href}"{actual}>{texto}</a>'
    return ('<div class="contenedor cabecera__fila"><div class="marca">'
            '<span class="marca__nombre pixel">INTIVISION</span></div>'
            f'<div class="cabecera__usuario"><a class="boton-sos" href="/sos" title="Pedir ayuda a toda la comunidad">SOS</a>'
            f'{menu_usuario(user, active)}</div></div>'
            '<nav aria-label="Principal" class="cabecera__pestanas"><div class="contenedor cabecera__tabs">'
            + pestana("/cameras", "Cámaras", "camaras") + pestana("/alerts", "Alertas", "alertas")
            + pestana("/comunicados", "Comunicados", "comunicados")
            + admin_links(user, barra)
            + '</div></nav>' + subpestanas(user, active) + aviso_dos_pasos(user, active))


_ALERT_LABELS = {"error": "Error", "alerta": "Aviso", "ok": "Listo", "info": "Info"}


def alert_block(message, kind="error") -> str:
    if not message:
        return ""
    etiqueta = _ALERT_LABELS.get(kind, "Aviso")
    return (f'<p class="estado" data-tipo="{esc(kind)}" role="alert"><span class="estado__tag">{etiqueta}</span>'
            f'<span>{esc(message)}</span></p>')


def level_badge(level) -> str:
    clave = str(level).lower() if level in cameras.LEVELS else "otro"
    return f'<span class="nivel nivel--{clave}">{esc(level)}</span>'


def format_when(created_at) -> str:
    """'2026-11-03T22:26:10' (hora de Lima) -> '03/11/26 22:26'."""
    try:
        return datetime.datetime.fromisoformat(created_at).strftime("%d/%m/%y %H:%M")
    except (TypeError, ValueError):
        return esc(created_at)


def count_text(n, singular, plural) -> str:
    return f"{n} {singular if n == 1 else plural}"


# ------------------------------------------------------------------ tarjetas

def ajuste_block(r) -> str:
    """Si un modo o una regla cambió el nivel, se dice: transparencia sobre por qué avisó o no avisó."""
    if not r.get("adjusted_by"):
        return ""
    return (f'<p class="evento__ia"><span class="evento__ia-rotulo">Nivel ajustado</span>Por {esc(r["adjusted_by"])}; '
            f'la mini PC lo había marcado como {esc(r.get("level_original") or "")}.</p>')


MOTIVOS_TEXTO = {"mascota": "Mascota", "actividad_vecinal": "Actividad vecinal", "clima": "Clima", "otro": "Otro"}


def falsa_block(r) -> str:
    """Marcar una falsa alarma con su motivo (el dueño, o el administrador en zonas comunes sin revisión pendiente)."""
    if r.get("discard_reason"):
        return f'<p class="evento__ia-aviso">Falsa alarma · {esc(MOTIVOS_TEXTO.get(r["discard_reason"], ""))}</p>'
    if not r.get("_puede_marcar") or r.get("status") != "sin verificar" or r.get("en_revision") or not r.get("id"):
        return ""
    opciones = "".join(f'<option value="{k}">{v}</option>' for k, v in MOTIVOS_TEXTO.items())
    return (f'<form class="evento__falsa" method="post" action="/events/{esc(r["id"])}/falsa-alarma">'
            f'<label class="solo-lectores" for="motivo-{esc(r["id"])}">Motivo</label><select id="motivo-{esc(r["id"])}" name="motivo">{opciones}</select>'
            '<button class="btn btn--texto" type="submit">Fue una falsa alarma</button></form>')


def reglas_block(reglas) -> str:
    """Las reglas que propuso el sistema para esta cámara: aceptar, rechazar o revertir (nunca se aplican solas)."""
    if not reglas:
        return ""
    from backend import aprendizaje
    filas = []
    for r in reglas:
        texto = aprendizaje.descripcion(r)
        if r["status"] == "sugerida":
            acciones = (f'<form method="post" action="/reglas/{r["id"]}/aceptar" style="display:inline"><button class="btn" type="submit">Aceptar</button></form> '
                        f'<form method="post" action="/reglas/{r["id"]}/rechazar" style="display:inline"><button class="btn btn--texto" type="submit">Rechazar</button></form>')
            estado = "Sugerencia"
        else:
            acciones = f'<form method="post" action="/reglas/{r["id"]}/revertir" style="display:inline"><button class="btn btn--texto" type="submit">Revertir</button></form>'
            estado = f"Activa hasta el {suscripciones_fecha(r['expires_at'])}"
        filas.append(f'<div class="visibilidad"><p class="visibilidad__texto"><strong>{estado}:</strong> {esc(texto)}. '
                     'Las posturas y las armas siempre avisan.</p>' + acciones + '</div>')
    return "".join(filas)


def sos_link(r) -> str:
    return (f'<a class="evento__sos" href="/sos?evento={esc(r["id"])}">🚨 Pedir ayuda a la comunidad</a>'
            if r.get("_puede_sos") and r.get("id") else "")


def event_card(r, show_owner) -> str:
    """La misma tarjeta del historial del panel, ya con sus clases finales (esta pantalla no usa JavaScript)."""
    imagen = (f'<img class="evento__img" src="/evidence/{esc(r["image"])}" loading="lazy" '
              f'alt="Imagen de evidencia del evento">') if r["image"] else ""
    seg = f'en el seg. {r["video_time_s"]:g}' if r["video_time_s"] is not None else "En vivo"
    origen = SOURCE_LABELS.get(r["source"], r["source"])
    linea = ""
    if show_owner and r.get("owner_name"):
        linea = f'<div class="evento__camara">De: {esc(r["owner_name"])}</div>'
    return (f'<div class="evento{"" if r["image"] else " evento--sin-imagen"}" role="listitem">{imagen}'
            f'<div class="evento__cuerpo"><div class="evento__fila">{level_badge(r["level"])}'
            f'<span class="evento__puntaje">Puntaje {esc(r["score"])}</span></div>'
            f'<div class="evento__motivo">{esc(r["reasons"])}</div>'
            f'<div class="evento__meta"><span class="evento__origen">{esc(origen)}</span><span>{seg}</span>'
            f'<span>{format_when(r["created_at"])}</span></div>{linea}{ajuste_block(r)}{ia_block(r)}{video_block(r)}{zip_link(r)}{sos_link(r)}{falsa_block(r)}</div></div>')


def ia_block(r) -> str:
    """La descripción automática del evento, rotulada como tal (puede equivocarse)."""
    if not r.get("ai_description"):
        return ""
    aviso = ('<span class="evento__ia-aviso">La IA no ve personas: podría ser una falsa alarma.</span>'
             if r.get("ai_sees_people") is False else "")
    return (f'<p class="evento__ia"><span class="evento__ia-rotulo">Descripción automática · puede equivocarse</span>'
            f'{esc(r["ai_description"])}{aviso}</p>')


def zip_link(r) -> str:
    """Descarga de la evidencia con huellas (Plan Premium)."""
    if not r.get("premium") or not r.get("id"):
        return ""
    return f'<a class="evento__zip" href="/events/{esc(r["id"])}/evidencia.zip" download>Descargar evidencia (ZIP)</a>'


def video_block(r) -> str:
    """El clip del evento (Plan Premium), plegado para no cargarlo hasta que se pida."""
    if not r.get("clip"):
        return ""
    poster = f' poster="/evidence/{esc(r["image"])}"' if r.get("image") else ""
    return (f'<details class="evento__video"><summary>▶ Ver video del evento</summary>'
            f'<video controls preload="none" playsinline src="/evidence/{esc(r["clip"])}"{poster}></video></details>')


def camera_status(c) -> str:
    if c["is_active"]:
        return f'<span class="punto punto--activa"></span> Activa · {esc(cameras.ago(c["last_seen_at"]))}'
    return '<span class="punto"></span> Inactiva'


def ownership_text(c, user) -> str:
    if c["kind"] == "common":
        return "Zona común"
    if c["user_id"] != user["id"]:
        return f'De: {esc(c["owner_name"])}'
    return "Visible para el administrador" if c["admin_can_view"] else "Oculta al administrador"


def plan_badge(c) -> str:
    """La marca «Premium» de una cámara (las del plan Base no llevan marca)."""
    return '<span class="plan plan--premium" title="Clip de video, posibles armas blancas (en piloto) y detección más precisa">Premium</span>' if c.get("premium") else ""


def camera_card(c, user) -> str:
    lugar = f'<p class="cam__lugar">{esc(c["place"])}</p>' if c["place"] else ""
    ultimo = level_badge(c["ultimo_nivel"]) if c["ultimo_nivel"] else ""
    return (f'<article class="cam" role="listitem"><div class="cam__fila">'
            f'<h3 class="cam__nombre">{esc(c["name"])}</h3><span class="cam__marcas">{plan_badge(c)}{ultimo}</span></div>{lugar}'
            f'<div class="cam__datos"><span>{esc(cameras.SOURCE_TEXT.get(c["source_type"], c["source_type"]))}</span>'
            f'<span>{camera_status(c)}</span>'
            f'<span>{count_text(c["hoy"], "evento hoy", "eventos hoy")} · {c["total"]} en total</span>'
            f'<span>{ownership_text(c, user)}</span></div>'
            f'<div class="cam__pie"><a class="btn" href="/cameras/{esc(c["id"])}">Abrir</a></div></article>')


# ------------------------------------------------------------------ pantallas

def camera_block(clave, titulo, cams, user, vacio, aviso="") -> str:
    """
    Una sección de la lista de cámaras: su título, cuántas hay activas y sus tarjetas (o el mensaje de vacío). Las cámaras archivadas
    no cuentan ni se mezclan con las activas: van en un desplegable al final, para no perder el acceso a su historial.
    """
    activas = [c for c in cams if c["is_active"]]
    archivadas = [c for c in cams if not c["is_active"]]
    grilla = f'<div class="camaras" role="list">{"".join(camera_card(c, user) for c in activas) if activas else vacio}</div>'
    desplegable = ""
    if archivadas:
        desplegable = (f'<details class="archivadas"><summary>Archivadas ({len(archivadas)})</summary>'
                       f'<div class="camaras" role="list">{"".join(camera_card(c, user) for c in archivadas)}</div></details>')
    return (f'<section class="seccion" aria-labelledby="titulo-{clave}"><div class="contenedor">{aviso}'
            f'<div class="historial__cabecera"><h2 class="historial__titulo" id="titulo-{clave}">'
            f'<span class="pixel">{titulo}</span></h2>'
            f'<span class="historial__total">{esc(count_text(len(activas), "cámara", "cámaras"))}</span></div>'
            f'{grilla}{desplegable}</div></section>')


def _vacio(titulo, texto) -> str:
    return f'<div class="vacio"><p class="vacio__titulo">{titulo}</p><p class="vacio__texto">{texto}</p></div>'


def render_cameras(user, cams, message=None) -> str:
    """
    El vecino ve solo «Mis cámaras». El administrador ve primero las registradas a su cuenta y, más abajo, todas las demás de la
    comunidad que puede ver; cada cámara sale en un solo bloque.
    """
    admin = user["role"] == "community_admin"
    aviso = alert_block(message)
    if admin:
        mias = [c for c in cams if c["user_id"] == user["id"]]
        otras = [c for c in cams if c["user_id"] != user["id"]]
        bloques = (camera_block("mias", "Mis cámaras", mias, user,
                                _vacio("Ninguna cámara está a tu nombre", "Las cámaras de la comunidad están más abajo."), aviso)
                   + camera_block("comunidad", "Cámaras de la comunidad", otras, user,
                                  _vacio("Todavía no hay otras cámaras en la comunidad",
                                         'Asígnalas desde <a href="/admin/equipos">Equipos y cámaras</a>.')))
    else:
        bloques = camera_block("mias", "Mis cámaras", cams, user,
                               _vacio("Aún no tienes cámaras", "Tu administrador te asignará una desde el panel de equipos y cámaras."), aviso)
    return fill(
        read_template("camaras.html"),
        nav=nav(user, "camaras"),
        titulo="Cámaras" if admin else "Mis cámaras",
        descripcion=("Primero las que están a tu nombre y, más abajo, las de la comunidad que puedes ver. Las de los vecinos "
                     "aparecen mientras su dueño no te las oculte." if admin else
                     "Las cámaras que tu administrador te asignó, cada una con su historial de eventos."),
        bloques=bloques)


def filter_link(cam_id, nivel, desde, hasta, limite, texto="") -> str:
    params = {k: v for k, v in (("nivel", nivel), ("desde", desde), ("hasta", hasta), ("q", texto)) if v}
    params["limite"] = limite
    return f"/cameras/{cam_id}?{urlencode(params)}"


def live_block(cam, nonce) -> str:
    """El visor en vivo de la ficha. Las cámaras del navegador no tienen mini PC: no llevan visor."""
    if cam.get("source_type") == "browser":
        return ""
    return fill(read_template("vivo.html"), nonce=esc(nonce),
                script=fill(read_template("vivo.js"), camera_id=esc(cam["id"])))


def ia_control(user, cam) -> str:
    """Quién decide si las fotos de esta cámara se describen con IA: su dueño, o el administrador si es zona común."""
    puede = (cam["kind"] == "private" and cam["user_id"] == user["id"]) or (cam["kind"] == "common" and user["role"] == "community_admin")
    if not puede:
        return ""
    activa = cam.get("ai_enabled", True)
    return (f'<form class="visibilidad" method="post" action="/cameras/{esc(cam["id"])}/ia">'
            f'<p class="visibilidad__texto">Descripción automática con IA de las fotos de los eventos: <strong>{"activada" if activa else "desactivada"}</strong>. '
            'Antes de enviarse, a la foto se le desenfocan los rostros.</p>'
            f'<input type="hidden" name="activa" value="{0 if activa else 1}">'
            f'<button class="btn btn--texto" type="submit">{"Desactivar en esta cámara" if activa else "Activar en esta cámara"}</button></form>')


def render_camera(user, cam, events, nivel, desde, hasta, limite, has_more, message=None, nonce="", ubicacion=None, texto="", reglas=None) -> str:
    es_dueno = cam["user_id"] == user["id"]
    admin = user["role"] == "community_admin"
    filtrando = bool(nivel or desde or hasta or texto)

    resumen = "".join(
        f'<div class="resumen__dato"><span class="resumen__valor pixel">{valor}</span>'
        f'<span class="resumen__etiqueta">{etiqueta}</span></div>'
        for valor, etiqueta in ((cam["hoy"], "Hoy"), (cam["semana"], "7 días"), (cam["altos"], "Nivel alto")))

    datos = (f'<div class="ficha"><span class="ficha__clave">Tipo</span><span>{esc(cameras.SOURCE_TEXT.get(cam["source_type"], cam["source_type"]))}</span>'
             f'<span class="ficha__clave">Estado</span><span>{camera_status(cam)}</span>'
             f'<span class="ficha__clave">Dueño</span><span>{"Zona común" if cam["kind"] == "common" else esc(cam["owner_name"])}</span>'
             f'<span class="ficha__clave">Eventos</span><span>{cam["total"]} en total</span>'
             f'<span class="ficha__clave">Plan</span><span>{"Premium" if cam.get("premium") else "Base"}</span></div>')

    if es_dueno and cam["kind"] == "private":
        visible = cam["admin_can_view"]
        visibilidad = (f'<form class="visibilidad" method="post" action="/cameras/{esc(cam["id"])}/visibilidad">'
                       f'<p class="visibilidad__texto">El administrador de la comunidad '
                       f'<strong>{"puede" if visible else "no puede"}</strong> ver esta cámara y sus eventos.</p>'
                       f'<input type="hidden" name="visible" value="{0 if visible else 1}">'
                       f'<button class="btn btn--texto" type="submit">'
                       f'{"Ocultar al administrador" if visible else "Permitir al administrador"}</button></form>')
    elif admin and cam["kind"] == "private":
        visibilidad = ('<p class="visibilidad__texto">Estás viendo la cámara de otra persona. '
                       'Este acceso queda registrado.</p>')
    else:
        visibilidad = ""
    visibilidad += ia_control(user, cam) + reglas_block(reglas)

    opciones = "".join(f'<option value="{n}"{" selected" if n == nivel else ""}>{n.capitalize()}</option>'
                       for n in cameras.LEVELS)
    filtros = (f'<form class="filtros" method="get" action="/cameras/{esc(cam["id"])}">'
               f'<div class="campo"><label class="campo__etiqueta" for="f-nivel">Nivel</label>'
               f'<select class="campo__entrada" id="f-nivel" name="nivel"><option value="">Todos</option>{opciones}</select></div>'
               f'<div class="campo"><label class="campo__etiqueta" for="f-desde">Desde</label>'
               f'<input class="campo__entrada" id="f-desde" name="desde" type="date" value="{esc(desde)}"></div>'
               f'<div class="campo"><label class="campo__etiqueta" for="f-hasta">Hasta</label>'
               f'<input class="campo__entrada" id="f-hasta" name="hasta" type="date" value="{esc(hasta)}"></div>'
               + (f'<div class="campo"><label class="campo__etiqueta" for="f-q">Buscar en las descripciones</label>'
                  f'<input class="campo__entrada" id="f-q" name="q" type="search" maxlength="80" value="{esc(texto)}" '
                  'placeholder="mochila roja, moto…"></div>' if cam.get("premium") else "")
               + f'<div class="filtros__acciones"><button class="btn" type="submit">Filtrar</button>'
               + (f'<a class="btn btn--texto" href="/cameras/{esc(cam["id"])}">Quitar filtros</a>' if filtrando else "")
               + '</div></form>')

    if events:
        puede_sos = (cam["kind"] == "private" and es_dueno) or (cam["kind"] == "common" and user["role"] in ("community_admin", "guard"))
        puede_marcar = (cam["kind"] == "private" and es_dueno) or (cam["kind"] == "common" and user["role"] == "community_admin")
        lista = "".join(event_card(dict(e, _puede_sos=puede_sos, _puede_marcar=puede_marcar), False) for e in events)
    else:
        lista = ('<div class="vacio"><p class="vacio__titulo">'
                 + ("Ningún evento coincide con el filtro" if filtrando else "Esta cámara aún no tiene eventos")
                 + '</p><p class="vacio__texto">'
                 + ("Prueba con otro nivel o con otras fechas." if filtrando else
                    "Cuando elijas esta cámara en «Analizar» y se detecte algo, aparecerá aquí.")
                 + '</p></div>')
    mas = ""
    if has_more:
        mas = (f'<div class="mas"><a class="btn" href="{esc(filter_link(cam["id"], nivel, desde, hasta, limite + 12, texto))}">'
               f'Ver más eventos</a></div>')

    return fill(
        read_template("camara.html"),
        titulo_pagina=esc(cam["name"]), nav=nav(user, "camaras"),
        nombre=esc(cam["name"]), lugar=esc(cam["place"]) if cam["place"] else "Sin lugar indicado.",
        aviso=alert_block(message, "alerta"), resumen=resumen, datos=datos, visibilidad=visibilidad,
        filtros=filtros, total=esc(count_text(len(events), "evento", "eventos")) + ("+" if has_more else ""),
        eventos=lista, mas=mas, vivo=live_block(cam, nonce), ubicacion=ubicacion_block(cam, ubicacion, nonce))


# ------------------------------------------------------------------ alertas por Telegram

_DELIVERY_TEXT = {"sent": ("Enviado", "ok"), "pending": ("Pendiente", "info"), "failed": ("No se pudo enviar", "error")}


def delivery_row(r) -> str:
    texto, tipo = _DELIVERY_TEXT.get(r["status"], ("—", "info"))
    detalle = f' title="{esc(r["last_error"])}"' if r["last_error"] else ""
    return (f'<div class="aviso">{level_badge(r["level"])}<span class="aviso__camara">{esc(r["camera_name"] or "Sin cámara")}</span>'
            f'<span class="aviso__fecha">{esc(r["cuando"])}</span>'
            f'<span class="aviso__estado aviso__estado--{tipo}"{detalle}>{texto}</span></div>')


def render_pending(user, nonce) -> str:
    """La pantalla «Pendientes de revisión» (H9). Las alertas las pide el navegador a /admin/review/pending."""
    return fill(read_template("pendientes.html"), nav=nav(user, "pendientes"), nonce=esc(nonce),
                script=read_template("pendientes.js"))


def render_panel(user, nonce) -> str:
    """El panel de incidentes (H8). Los datos los pide el navegador a /admin/panel/datos."""
    return fill(read_template("panel.html"), nav=nav(user, "panel"), nonce=esc(nonce), script=read_template("panel.js"))


def render_mapa(user, nonce) -> str:
    """El mapa de calor por cámara (H8). Los datos los pide el navegador a /admin/mapa/datos."""
    return fill(read_template("mapa.html"), nav=nav(user, "mapa"), nonce=esc(nonce),
                script=read_template("coordenadas.js") + "\n" + read_template("mapa.js"))


def ubicacion_block(cam, ubic, nonce) -> str:
    """La sección «Ubicación de la cámara» de la ficha. Solo la ve el dueño de una cámara privada (ubic es None para los demás)."""
    if not ubic:
        return ""
    def num(v):
        return "" if v is None else repr(float(v))
    centro = ubic["centro"]
    atributos = (f'data-camara="{esc(cam["id"])}" data-lat="{num(ubic["lat"])}" data-lng="{num(ubic["lng"])}" '
                 f'data-precision="{"" if ubic["precision_m"] is None else int(ubic["precision_m"])}" '
                 f'data-visible="{1 if ubic["visible_en_mapa"] else 0}" data-admin-ve="{1 if ubic["admin_puede_ver"] else 0}" '
                 f'data-fijada="{esc(ubic["fijada_en"] or "")}" data-centro-lat="{num(centro["lat"])}" data-centro-lng="{num(centro["lng"])}" '
                 f'data-centro-definido="{1 if centro["definido"] else 0}"')
    return fill(read_template("ubicacion.html"), atributos=atributos, nonce=esc(nonce),
                script=read_template("coordenadas.js") + "\n" + read_template("ubicacion.js"))


def render_equipos(user, nonce) -> str:
    """La pantalla «Equipos y cámaras» (H5). Los datos los pide el navegador a /admin/equipos/datos."""
    return fill(read_template("equipos.html"), nav=nav(user, "equipos"), nonce=esc(nonce),
                script=read_template("equipos.js"))


def campo_codigo(user, id_="codigo-app", etiqueta="Código de tu app autenticadora") -> str:
    """El código de la app para acciones delicadas: aparece solo si la persona tiene la verificación en 2 pasos activa."""
    if not (user or {}).get("mfa_activa"):
        return ""
    return (f'<div class="campo"><label class="campo__etiqueta" for="{id_}">{etiqueta}</label>'
            f'<input class="campo__entrada" id="{id_}" name="codigo" inputmode="numeric" autocomplete="one-time-code" maxlength="6" '
            'pattern="[0-9]{6}" required></div>')


def _campo_confirmar(id_, user=None) -> str:
    return (f'<div class="campo"><label class="campo__etiqueta" for="{id_}">Tu contraseña, para confirmar</label>'
            f'<input class="campo__entrada" id="{id_}" name="password" type="password" autocomplete="current-password" maxlength="1024" required></div>'
            + campo_codigo(user, f"{id_}-codigo"))


def _linked_panel(channel, user=None) -> str:
    activo = channel["is_active"]
    estado = ('<span class="punto punto--activa"></span> Vinculado · alertas activas' if activo
              else '<span class="punto"></span> Vinculado · alertas en pausa')

    def radio(valor, texto):
        marcado = " checked" if channel["min_level"] == valor else ""
        return f'<label class="opcion"><input type="radio" name="min_level" value="{valor}"{marcado}> {texto}</label>'
    return (f'<form class="canal" method="post" action="/alerts/settings">'
            f'<p class="canal__estado">{estado}</p>'
            f'<fieldset class="opciones"><legend class="campo__etiqueta">Avisarme desde el nivel</legend>'
            f'{radio("MEDIO", "Medio y alto")}{radio("ALTO", "Solo alto")}</fieldset>'
            f'<label class="opcion"><input type="checkbox" name="active" value="1"{" checked" if activo else ""}> Alertas activas</label>'
            f'<div><button class="btn" type="submit">Guardar</button></div></form>'
            f'<div class="canal__acciones">'
            f'<form method="post" action="/alerts/test"><button class="btn btn--texto" type="submit">Enviar mensaje de prueba</button></form>'
            f'<form method="post" action="/alerts/unlink">{_campo_confirmar("clave-desvincular", user)}'
            f'<button class="btn btn--texto" type="submit">Desvincular</button></form></div>'
            f'<p class="zona__ayuda">Desvincular detiene los avisos nuevos; los mensajes que ya llegaron siguen en tu Telegram.</p>')


def duration_text(segundos) -> str:
    """'30 minutos', '12 horas', '7 días': la duración con la unidad que se lee mejor."""
    for unidad, tam, singular, plural in (("d", 86400, "día", "días"), ("h", 3600, "hora", "horas"), ("m", 60, "minuto", "minutos")):
        if segundos >= tam and (segundos / tam) == int(segundos / tam):
            n = int(segundos / tam)
            return f"{n} {singular if n == 1 else plural}"
    n = max(1, round(segundos / 60))
    return f"{n} {'minuto' if n == 1 else 'minutos'}"


def security_block(user) -> str:
    """La política de sesión de su rol, dicha en simple, y el botón para cerrar la sesión en todos sus dispositivos."""
    idle, maximo = auth.session_policy(user["role"])
    return ('<p class="analisis__descripcion">'
            f'Tu sesión se cierra sola después de {duration_text(idle)} sin actividad y, en todo caso, a los {duration_text(maximo)} de haber entrado. '
            'Si perdiste un celular o usaste una computadora ajena, ciérrala en todos tus dispositivos.</p>'
            '<form method="post" action="/logout/todos"><button class="btn" type="submit">Cerrar sesión en todos mis dispositivos</button></form>')


def render_alerts(user, channel, configured, recent, notice=None, link=None) -> str:
    if not configured:
        panel = alert_block("Telegram no está configurado en este servidor: falta definir TELEGRAM_TOKEN.", "alerta")
    elif link:
        panel = (f'<div class="canal"><p class="canal__texto">Abre este enlace en tu celular y pulsa <strong>Iniciar</strong> '
                 f'en Telegram. Vale {alerts.CODE_MINUTES} minutos y se usa una sola vez.</p>'
                 f'<div><a class="btn" href="{esc(link)}">Abrir Telegram</a></div>'
                 f'<p class="canal__enlace">{esc(link)}</p>'
                 f'<div><a class="btn btn--texto" href="/alerts">Ya lo abrí, actualizar</a></div></div>')
    elif channel and channel["verified_at"]:
        panel = _linked_panel(channel, user)
    else:
        pendiente = ""
        if channel and channel["link_pending"]:
            pendiente = (f'<p class="canal__texto">Hay un enlace pendiente (vence en {channel["link_minutes"]} min). '
                         f'Si lo perdiste, genera otro.</p>')
        panel = ('<div class="canal"><p class="canal__texto">Recibe en tu celular una foto cada vez que se detecte algo en '
                 'tus cámaras. Los avisos de una cámara los recibe solo su dueño.</p>' + pendiente +
                 '<form method="post" action="/alerts/link">' + _campo_confirmar("clave-vincular", user)
                 + '<button class="btn" type="submit">' + ('Generar otro enlace' if pendiente else 'Vincular Telegram') + '</button></form></div>')
    if recent:
        avisos = "".join(delivery_row(r) for r in recent)
    else:
        avisos = ('<div class="vacio"><p class="vacio__titulo">Aún no hay avisos</p>'
                  '<p class="vacio__texto">Cuando se detecte algo en tus cámaras, aquí verás si el aviso se envió.</p></div>')
    return fill(
        read_template("alertas.html"),
        nav=nav(user, "alertas"),
        descripcion=("Vincula tu Telegram para recibir en tu celular la foto y los datos de cada alerta. "
                     "Elige desde qué nivel quieres que te avisemos."),
        aviso=alert_block(notice[1], notice[0]) if notice else "", panel=panel, seguridad=security_block(user),
        total=esc(count_text(len(recent), "aviso", "avisos")) if recent else "", avisos=avisos)


# ------------------------------------------------------------------ Mi plan

def _beneficios(p, comunidad=False) -> str:
    if p.get("code") == "premium":
        items = [f"Clip de video de {p.get('clip_seconds') or 20} s en Telegram" if p.get("highlight_clips") else "",
                 "Detección de posibles armas blancas (en piloto)" if p.get("weapon_detection") else "",
                 "Detección más precisa" if p.get("high_precision") else "",
                 f"Fotos y clips por {p.get('retention_days')} días",
                 "Resumen semanal por Telegram" if p.get("weekly_report") else "",
                 "Descarga de evidencia con huella SHA-256" if p.get("evidence_export") else ""]
        items.insert(0, "Todas las cámaras de la comunidad" if comunidad else "Tus cámaras privadas")
    else:
        items = ["Detección de personas y posturas de riesgo", "Alertas con foto por Telegram", "Revisión del administrador",
                 f"Fotos por {p.get('retention_days') or 7} días"]
    return "<ul>" + "".join(f"<li>{esc(i)}</li>" for i in items if i) + "</ul>"


def plan_estado(est) -> str:
    """El recuadro de arriba: qué plan tiene hoy esta persona y qué va a pasar."""
    v = est["vivienda"]
    if est["vivienda_premium"]:
        lineas = [f'<strong>Premium de tu vivienda</strong>',
                  f'<span>{esc(suscripciones_soles(est["premium"]["price_pen_cents"]))} al mes'
                  + (f' · tarjeta {esc(v["card_brand"])} •••• {esc(v["card_last4"])}' if v and v.get("card_last4") else "")
                  + (' · se cobra con Mercado Pago' if v and v.get("provider") == "mercadopago" else "") + '</span>']
        if v["scheduled_action"] == "dar_de_baja":
            lineas.append(f'<span>Diste de baja el servicio: tu cuenta se cierra el {esc(suscripciones_fecha(v["current_period_end"]))}.</span>')
        elif v["cancel_at_period_end"]:
            lineas.append(f'<span>Vuelves al Plan Base el {esc(suscripciones_fecha(v["current_period_end"]))}. Hasta entonces sigues con Premium.</span>')
        elif v["status"] == "past_due":
            lineas.append(f'<span class="estado-pago--falla">No pudimos cobrar la renovación. Reintentaremos; si no se cobra, volverás al Plan Base.</span>')
        else:
            lineas.append(f'<span>Se renueva el {esc(suscripciones_fecha(v["current_period_end"]))}.</span>')
    elif est["comunidad_premium"]:
        lineas = ['<strong>Premium de tu comunidad</strong>', '<span>Tu comunidad tiene el Plan Premium: tus cámaras lo incluyen.</span>']
    else:
        lineas = ['<strong>Plan Base</strong>', '<span>Incluido en la cuota de tu comunidad.</span>']
    return '<div class="estado-plan">' + "".join(lineas) + "</div>"


def plan_tarjetas(est) -> str:
    base, prem = est["base"], est["premium"]
    actual_base = not est["vivienda_premium"] and not est["comunidad_premium"]
    tarjetas = [
        f'<article class="plan-tarjeta{" plan-tarjeta--actual" if actual_base else ""}"><h3 class="plan-tarjeta__nombre">Plan Base</h3>'
        f'<p class="plan-tarjeta__precio">{esc(suscripciones_soles(base.get("price_pen_cents")))} <small>por vivienda al mes</small></p>'
        f'<p class="plan-tarjeta__nota">Lo cobra tu junta vecinal en la cuota de la comunidad.</p>{_beneficios(base)}{plan_boton_base(est)}</article>',
        f'<article class="plan-tarjeta{" plan-tarjeta--actual" if est["vivienda_premium"] else ""}"><h3 class="plan-tarjeta__nombre">Premium · vivienda</h3>'
        f'<p class="plan-tarjeta__precio">{esc(suscripciones_soles(prem.get("price_pen_cents")))} <small>al mes</small></p>'
        f'<p class="plan-tarjeta__nota">Lo pagas tú; vale para tus cámaras privadas. Cancela cuando quieras.</p>'
        f'{_beneficios(prem)}{plan_boton_premium(est)}</article>']
    if est["es_admin"]:
        tarjetas.append(
            f'<article class="plan-tarjeta{" plan-tarjeta--actual" if est["comunidad_premium"] else ""}"><h3 class="plan-tarjeta__nombre">Premium · comunidad</h3>'
            f'<p class="plan-tarjeta__precio">{esc(suscripciones_soles(prem.get("community_price_pen_cents")))} <small>al mes</small></p>'
            f'<p class="plan-tarjeta__nota">Lo paga la junta; vale para todas las cámaras de la comunidad.</p>'
            f'{_beneficios(prem, comunidad=True)}{plan_boton_comunidad(est)}</article>')
    return "".join(tarjetas)


def plan_pagos(est) -> str:
    if not est["pagos"]:
        return '<div class="vacio"><p class="vacio__titulo">Aún no hay pagos</p><p class="vacio__texto">Aquí verás cada cobro y su comprobante.</p></div>'
    filas = []
    for p in est["pagos"]:
        ok = p["status"] == "succeeded"
        estado = "Pagado" if ok else ("Rechazado" if p["status"] == "failed" else "Pendiente")
        detalle = esc(p["failure_message"] or "") if not ok else plan_comprobante_link(p)
        filas.append(f'<tr><td>{esc(suscripciones_fecha(p["created_at"]))}</td>'
                     f'<td>{"Premium comunidad" if p["scope"] == "comunidad" else "Premium vivienda"} · {"renovación" if p["kind"] == "renovacion" else "alta"}</td>'
                     f'<td>{esc(suscripciones_soles(p["amount_cents"]))}</td><td>{esc(p["card_brand"] or "")}{(" •••• " + esc(p["card_last4"])) if p.get("card_last4") else ""}</td>'
                     f'<td class="{"estado-pago--ok" if ok else "estado-pago--falla"}">{estado}</td><td>{detalle}</td></tr>')
    return ('<div class="pagos__tabla"><table class="pagos"><thead><tr><th>Fecha</th><th>Concepto</th><th>Monto</th><th>Tarjeta</th>'
            '<th>Estado</th><th></th></tr></thead><tbody>' + "".join(filas) + '</tbody></table></div>')


# Ganchos que completan los PR de pagos y de cambios de plan
def plan_boton_base(est) -> str:
    v = est["vivienda"]
    if not est["vivienda_premium"]:
        return ""
    if v["scheduled_action"] in ("bajar_a_base", "dar_de_baja"):
        return ('<form method="post" action="/plan/reactivar"><button class="btn" type="submit">Seguir con Premium</button></form>')
    return ('<form method="post" action="/plan/cancelar"><button class="btn btn--texto" type="submit">Bajar a Base al final del período</button></form>'
            f'<p class="plan-tarjeta__nota">Sigues con Premium hasta el {esc(suscripciones_fecha(v["current_period_end"]))}. No hay reembolso del mes en curso.</p>')


def plan_baja(est) -> str:
    return ('<section class="seccion" aria-labelledby="titulo-baja"><div class="contenedor"><div class="historial__cabecera">'
            '<h2 class="historial__titulo" id="titulo-baja"><span class="pixel">Darte de baja</span></h2></div>'
            '<div class="zona-peligro"><p>Si dejas INTIVISION:</p><ul>'
            '<li>Tus cámaras privadas se desasignan y quedan en «Equipos y cámaras» para que el administrador decida qué hacer.</li>'
            '<li>Dejas de pertenecer a la comunidad: se cierra tu cuenta y todas tus sesiones.</li>'
            '<li>Se desvincula tu Telegram y se borran tus tarjetas guardadas.</li>'
            '<li>Tus eventos se conservan el tiempo de retención de tu plan y luego se borran.</li>'
            '<li>Si tienes Premium pagado, la baja ocurre al final de ese período y puedes deshacerla hasta entonces.</li></ul>'
            '<form method="post" action="/plan/baja" class="estado-plan"><label for="confirmacion">Escribe <strong>DAR DE BAJA</strong> para confirmar</label>'
            '<input type="text" id="confirmacion" name="confirmacion" autocomplete="off" required>'
            '<button class="btn btn--peligro" type="submit">Darme de baja</button></form></div></div></section>')


def plan_boton_premium(est) -> str:
    if est["vivienda_premium"]:
        return ""
    if est["comunidad_premium"]:
        return '<p class="plan-tarjeta__nota">Ya lo tienes por el plan de tu comunidad.</p>'
    return ('<form method="post" action="/plan/checkout"><input type="hidden" name="scope" value="vivienda">'
            '<button class="btn" type="submit">Pasar a Premium</button></form>')


def plan_boton_comunidad(est) -> str:
    c = est["comunidad"]
    if c:
        if c["cancel_at_period_end"]:
            return (f'<p class="plan-tarjeta__nota">Termina el {esc(suscripciones_fecha(c["current_period_end"]))}.</p>'
                    '<form method="post" action="/plan/comunidad/reactivar"><button class="btn" type="submit">Seguir con Premium</button></form>')
        return (f'<p class="plan-tarjeta__nota">Activo · se renueva el {esc(suscripciones_fecha(c["current_period_end"]))}'
                + (f' · {esc(c["card_brand"])} •••• {esc(c["card_last4"])}' if c.get("card_last4") else "") + '</p>'
                '<form method="post" action="/plan/comunidad/cancelar"><button class="btn btn--texto" type="submit">Bajar a Base al final del período</button></form>')
    return ('<form method="post" action="/plan/checkout"><input type="hidden" name="scope" value="comunidad">'
            '<button class="btn" type="submit">Activar Premium para la comunidad</button></form>')


def plan_comprobante_link(p) -> str:
    return f'<a href="/pagos/comprobante/{esc(p["id"])}">Comprobante {esc(p["receipt_number"] or "")}</a>' if p.get("receipt_number") else ""


# ------------------------------------------------------------------ pasarela simulada (páginas propias, como Stripe Checkout)

_PRUEBA = ('<details class="tarjetas-prueba"><summary>Tarjetas de prueba</summary><p>'
           '<code>4242 4242 4242 4242</code> pago aprobado · <code>4000 0027 6000 3184</code> pide autenticación del banco · '
           '<code>4000 0000 0000 0002</code> rechazada · <code>4000 0000 0000 9995</code> sin fondos · '
           '<code>4000 0000 0000 0341</code> aprobada, pero fallará la renovación. '
           'Cualquier fecha futura, cualquier CVC de 3 dígitos y cualquier nombre.</p></details>')


def _resumen(s, alcance) -> str:
    total = int(s["amount_cents"]); base = round(total / 1.18)
    return (f'<section class="resumen"><a href="/plan">← Volver a Mi plan</a><p class="resumen__producto">INTIVISION · Plan Premium {alcance}</p>'
            f'<p class="resumen__monto">{esc(suscripciones_soles(total))}</p><p class="resumen__detalle">al mes · se renueva cada 30 días · cancela cuando quieras</p>'
            f'<div class="lineas"><div><span>Subtotal</span><span>{esc(suscripciones_soles(base))}</span></div>'
            f'<div><span>IGV (18 %)</span><span>{esc(suscripciones_soles(total - base))}</span></div>'
            f'<div><strong>Total hoy</strong><strong>{esc(suscripciones_soles(total))}</strong></div></div></section>')


def render_checkout(s, error=None, nombre="") -> str:
    alcance = "de la comunidad" if s["scope"] == "comunidad" else "de tu vivienda"
    formulario = (f'<section class="caja"><h2>Pagar con tarjeta</h2>'
                  + (f'<p class="error" role="alert">{esc(error)}</p>' if error else "") +
                  f'<form method="post" action="/pagos/checkout/{esc(s["id"])}" autocomplete="off" class="caja" style="padding:0;border:0;box-shadow:none">'
                  '<label>Número de tarjeta<input name="numero" inputmode="numeric" autocomplete="cc-number" placeholder="1234 1234 1234 1234" required maxlength="23"></label>'
                  '<div class="fila"><label>Vence<input name="vence" placeholder="MM/AA" autocomplete="cc-exp" required maxlength="7"></label>'
                  '<label>CVC<input name="cvc" inputmode="numeric" autocomplete="cc-csc" placeholder="123" required maxlength="4"></label></div>'
                  f'<label>Nombre en la tarjeta<input name="nombre" autocomplete="cc-name" required maxlength="80" value="{esc(nombre)}"></label>'
                  f'<button class="boton" type="submit">Pagar {esc(suscripciones_soles(s["amount_cents"]))}</button></form>'
                  '<p class="nota">Tu tarjeta se guarda como un token para la renovación mensual: solo vemos la marca y los últimos 4 dígitos.</p>'
                  + _PRUEBA + '</section>')
    return fill(read_template("pago.html"), titulo="Pagar Premium", contenido=_resumen(s, alcance) + formulario)


def render_3ds(pid, pago) -> str:
    caja = (f'<section class="resumen"><p class="resumen__producto">Banco emisor (simulado) · 3-D Secure</p>'
            f'<p class="resumen__monto">{esc(suscripciones_soles(pago["amount_cents"]))}</p>'
            f'<p class="resumen__detalle">Tarjeta {esc(pago["card_brand"])} •••• {esc(pago["card_last4"])} · comercio: INTIVISION</p></section>'
            f'<section class="caja"><h2>Confirma tu compra</h2><p class="nota">Tu banco pide que confirmes este pago. En la vida real llegaría '
            f'un código o una notificación a tu celular.</p>'
            f'<form method="post" action="/pagos/3ds/{esc(pid)}"><input type="hidden" name="decision" value="autorizar">'
            f'<button class="boton" type="submit" style="width:100%">Autorizar el pago</button></form>'
            f'<form method="post" action="/pagos/3ds/{esc(pid)}"><input type="hidden" name="decision" value="rechazar">'
            f'<button class="boton boton--secundario" type="submit" style="width:100%">No reconozco este pago</button></form></section>')
    return fill(read_template("pago.html"), titulo="Autenticación del banco", contenido=caja)


def render_comprobante(c) -> str:
    total = int(c["amount_cents"]); base = round(total / 1.18)
    concepto = "Plan Premium de la comunidad" if c["scope"] == "comunidad" else "Plan Premium de la vivienda"
    caja = (f'<section class="caja" style="grid-column: 1 / -1"><h2>Boleta de venta electrónica {esc(c["receipt_number"])}</h2>'
            + ('<p class="nota">Comprobante interno de INTIVISION; el cobro lo procesó Mercado Pago. No tiene valor tributario.</p>'
               if c.get("provider") == "mercadopago" else
               '<p class="nota">Documento de PRUEBA emitido por la pasarela simulada; no tiene valor tributario.</p>') +
            f'<table><tr><td>Emisor</td><td>INTIVISION (proyecto académico)</td></tr>'
            f'<tr><td>Cliente</td><td>{esc(c["full_name"])} · {esc(c["contacto"])}</td></tr>'
            f'<tr><td>Comunidad</td><td>{esc(c["comunidad"])}</td></tr>'
            f'<tr><td>Fecha</td><td>{esc(suscripciones_fecha(c["paid_at"]))}</td></tr>'
            f'<tr><td>Concepto</td><td>{concepto} · {"renovación" if c["kind"] == "renovacion" else "alta"} · 30 días</td></tr>'
            f'<tr><td>Medio de pago</td><td>{esc(c["card_brand"])}{(" •••• " + esc(c["card_last4"])) if c.get("card_last4") else ""}</td></tr>'
            f'<tr><td>Operación</td><td>{esc(c["id"])}</td></tr>'
            f'<tr><td>Valor de venta</td><td>{esc(suscripciones_soles(base))}</td></tr>'
            f'<tr><td>IGV (18 %)</td><td>{esc(suscripciones_soles(total - base))}</td></tr>'
            f'<tr><td><strong>Importe total</strong></td><td><strong>{esc(suscripciones_soles(total))}</strong></td></tr></table>'
            f'<p class="no-imprimir"><a href="/plan">← Volver a Mi plan</a></p></section>')
    return fill(read_template("pago.html"), titulo=f"Comprobante {c['receipt_number']}", contenido=caja)


def render_plan(user, est, notice=None) -> str:
    return fill(read_template("plan.html"), nav=nav(user, "plan"),
                descripcion="Tu plan, lo que incluye y tus pagos. El Plan Premium suma clip de video, posibles armas blancas (en piloto) y más.",
                aviso=alert_block(notice[1], notice[0]) if notice else "", estado=plan_estado(est), planes=plan_tarjetas(est),
                pagos=plan_pagos(est), baja=plan_baja(est))



def render_mp_ir(s, url) -> str:
    """Paso intermedio hacia Mercado Pago: resumen y botón (y redirección automática a los 2 segundos)."""
    alcance = "de la comunidad" if s["scope"] == "comunidad" else "de tu vivienda"
    caja = (f'<section class="caja"><h2>Continúa en Mercado Pago</h2>'
            f'<p class="nota">Vas a autorizar un cobro mensual de {esc(suscripciones_soles(s["amount_cents"]))}. Tus datos de pago los '
            f'recibe solo Mercado Pago; INTIVISION nunca los ve. Puedes cancelar cuando quieras desde «Mi plan».</p>'
            f'<a class="boton" style="display:grid;place-items:center;text-decoration:none" href="{esc(url)}" rel="noopener">Ir a Mercado Pago</a>'
            f'<p class="nota"><a href="/plan">Cancelar y volver</a></p></section>')
    pagina = fill(read_template("pago.html"), titulo="Pagar con Mercado Pago", contenido=_resumen(s, alcance) + caja)
    pagina = pagina.replace("Modo de prueba · pasarela de pagos simulada · no se cobra dinero real",
                            "Pago seguro con Mercado Pago · si usas credenciales de prueba no se cobra dinero real")
    return pagina.replace("</head>", f'<meta http-equiv="refresh" content="2;url={esc(url)}">\n</head>', 1)



# ------------------------------------------------------------------ contraseña: cambiar y recuperar

def _campo_clave(id_, etiqueta, auto, minimo=False) -> str:
    return (f'<div class="campo"><label class="campo__etiqueta" for="{id_}">{etiqueta}</label>'
            f'<input class="campo__entrada" id="{id_}" name="{id_}" type="password" autocomplete="{auto}" maxlength="1024"'
            + (f' minlength="{auth.MIN_PASSWORD_CHARS}"' if minimo else "") + ' required></div>')


def _reglas_clave() -> str:
    return (f'<p class="analisis__descripcion">Mínimo {auth.MIN_PASSWORD_CHARS} caracteres, sin tu nombre, tu correo ni tu teléfono, '
            'y que no sea de las más comunes.</p>')


def render_cuenta_contrasena(user, notice=None) -> str:
    formulario = ('<form method="post" action="/cuenta/contrasena" autocomplete="off" class="formulario">'
                  + _campo_clave("actual", "Contraseña actual", "current-password")
                  + _campo_clave("nueva", "Contraseña nueva", "new-password", minimo=True)
                  + _campo_clave("confirmacion", "Repite la contraseña nueva", "new-password", minimo=True)
                  + _reglas_clave() + '<div><button class="btn" type="submit">Cambiar contraseña</button></div></form>')
    return fill(read_template("cuenta.html"), nav=nav(user, "cuenta"),
                descripcion="Al cambiarla cerramos tus sesiones en los demás dispositivos; esta sigue abierta y te avisamos por Telegram.",
                aviso=alert_block(notice[1], notice[0]) if notice else "", formulario=formulario)


def _estado_login(mensaje, tipo="error") -> str:
    etiqueta = {"alerta": "Aviso", "ok": "Listo"}.get(tipo, "Error")
    return (f'<p class="estado" data-tipo="{tipo}" role="alert"><span class="estado__tag">{etiqueta}</span><span>{esc(mensaje)}</span></p>')


def render_recuperar(modo, error=None, token="", identifier="") -> str:
    """modo: 'pedir' (formulario), 'enviado' (respuesta única), 'nueva' (elegir contraseña con el enlace) o 'invalido'."""
    def cabecera(titulo, texto):
        return (f'<div class="analisis__texto"><h1 class="analisis__titulo pixel" id="titulo-acceso">{titulo}</h1>'
                f'<p class="analisis__descripcion">{texto}</p></div>')
    volver = '<p class="analisis__descripcion acceso__nota"><a href="/login" style="color:inherit;text-decoration:underline;text-underline-offset:4px">Volver a iniciar sesión</a></p>'
    if modo == "enviado":
        cuerpo = (cabecera("Revisa tu Telegram", "Si esa cuenta existe y tiene Telegram vinculado, te enviamos un enlace para cambiar la contraseña. "
                           f"Vale {cuenta_minutos()} minutos y solo se puede usar una vez.")
                  + '<div class="formulario">' + _estado_login("Si no te llega nada, tu cuenta no tiene Telegram vinculado: pídele al administrador de tu comunidad "
                                                               "que te genere un enlace.", "alerta") + volver + "</div>")
    elif modo == "nueva":
        cuerpo = (cabecera("Elige tu contraseña nueva", "Al guardarla cerramos tus sesiones en todos los dispositivos.")
                  + f'<form class="formulario" method="post" action="/recuperar/{esc(token)}" autocomplete="off">'
                  + _campo_clave("nueva", "Contraseña nueva", "new-password", minimo=True)
                  + _campo_clave("confirmacion", "Repite la contraseña nueva", "new-password", minimo=True)
                  + (_estado_login(error) if error else "") + _reglas_clave()
                  + '<div><button class="btn" type="submit">Guardar contraseña</button></div></form>')
    elif modo == "invalido":
        cuerpo = (cabecera("Este enlace ya no sirve", "Pudo vencer (dura unos minutos) o ya se usó.")
                  + '<div class="formulario"><div><a class="btn" href="/recuperar" style="text-decoration:none;display:inline-block">Pedir un enlace nuevo</a></div></div>')
    else:
        cuerpo = (cabecera("Recupera tu contraseña", "Escribe el correo o el teléfono de tu cuenta. Si tienes Telegram vinculado, te mandamos un enlace.")
                  + '<form class="formulario" method="post" action="/recuperar" autocomplete="on"><div class="campo">'
                  '<label class="campo__etiqueta" for="identifier">Correo o teléfono</label>'
                  '<input class="campo__entrada" id="identifier" name="identifier" type="text" inputmode="email" autocomplete="username" '
                  f'autocapitalize="none" spellcheck="false" maxlength="254" value="{esc(identifier)}" required autofocus></div>'
                  + (_estado_login(error, "alerta") if error else "")
                  + '<div><button class="btn" type="submit">Enviarme el enlace</button></div>' + volver + "</form>")
    return fill(read_template("recuperar.html"), contenido='<div class="contenedor analisis">' + cuerpo + "</div>")


def cuenta_minutos() -> int:
    from backend import cuenta
    return cuenta.TOKEN_MINUTOS


# ------------------------------------------------------------------ personas, familia e invitaciones

def enmascarar(email=None, phone=None) -> str:
    """El contacto a medias: suficiente para reconocerlo, sin exponerlo entero en pantalla."""
    partes = []
    if email:
        nombre, _, dominio = email.partition("@")
        partes.append(f"{nombre[:2]}{'•' * max(1, min(6, len(nombre) - 2))}@{dominio}")
    if phone:
        partes.append(f"{phone[:4]}{'•' * max(1, len(phone) - 7)}{phone[-3:]}" if len(phone) > 7 else "•••")
    return " · ".join(partes)


def _bloque_enlace(enlace) -> str:
    """El enlace recién creado (invitación o contraseña): se muestra UNA vez, con copiar y enviar por WhatsApp."""
    if not enlace:
        return ""
    from urllib.parse import quote
    texto = f"{enlace['mensaje']} {enlace['url']}"
    digitos = "".join(ch for ch in (enlace.get("telefono") or "") if ch.isdigit())
    destino = f"https://wa.me/{digitos}" if digitos else "https://wa.me/"
    return (f'<div class="enlace-nuevo" role="status"><strong>{esc(enlace["titulo"])}</strong>'
            f'<label for="enlace-copiar" class="analisis__descripcion">Cópialo ahora: por seguridad no se vuelve a mostrar. {esc(enlace["vigencia"])}</label>'
            f'<input id="enlace-copiar" type="text" readonly value="{esc(enlace["url"])}">'
            f'<a class="btn" href="{esc(destino)}?text={esc(quote(texto))}" target="_blank" rel="noopener noreferrer">Enviar por WhatsApp</a></div>')


def _fecha_corta(valor) -> str:
    return suscripciones_fecha(valor) if valor else "nunca"


ROLES_TEXTO = {"resident": "Vecino", "community_admin": "Administrador", "guard": "Vigilante", "family": "Familiar"}


def _acciones_persona(p, yo) -> str:
    if p["id"] == str(yo["id"]):
        return '<span class="analisis__descripcion">(tú)</span>'
    base = f'/admin/personas/{esc(p["id"])}'
    activa = p["status"] == "active"
    partes = [f'<form method="post" action="{base}/{"suspender" if activa else "reactivar"}"><button class="btn btn--texto" type="submit">'
              f'{"Suspender" if activa else "Reactivar"}</button></form>']
    if p["role"] != "family":
        opciones = "".join(f'<option value="{r}"{" selected" if r == p["role"] else ""}>{ROLES_TEXTO[r]}</option>'
                           for r in ("resident", "community_admin", "guard"))
        partes.append(f'<form method="post" action="{base}/rol"><label class="solo-lectores" for="rol-{esc(p["id"])}">Rol</label>'
                      f'<select id="rol-{esc(p["id"])}" name="rol">{opciones}</select><button class="btn btn--texto" type="submit">Cambiar rol</button></form>')
    if activa:
        partes.append(f'<form method="post" action="{base}/enlace"><button class="btn btn--texto" type="submit">Enlace para cambiar su contraseña</button></form>')
    partes.append(f'<form method="post" action="{base}/sesiones"><button class="btn btn--texto" type="submit">Cerrar sus sesiones</button></form>')
    if p.get("mfa_activa"):
        partes.append(f'<form method="post" action="{base}/dospasos"><button class="btn btn--texto" type="submit">'
                      'Reiniciar su verificación en 2 pasos (perdió su teléfono)</button></form>')
    partes.append(f'<form method="post" action="{base}/baja"><label for="baja-{esc(p["id"])}">Escribe BAJA para darla de baja</label>'
                  f'<input type="text" id="baja-{esc(p["id"])}" name="confirmacion" autocomplete="off" required>'
                  '<button class="btn btn--peligro" type="submit">Dar de baja</button></form>')
    return f'<details class="acciones-persona"><summary>Acciones</summary>{"".join(partes)}</details>'


def render_personas(user, personas, pendientes, notice=None, enlace=None) -> str:
    invitar = ('<form method="post" action="/admin/personas/invitar" class="form-linea" style="margin-top:24px">'
               '<label>Nombre<input name="nombre" maxlength="120" required></label>'
               '<label>Correo<input name="email" type="email" maxlength="254" autocomplete="off"></label>'
               '<label>Teléfono<input name="phone" inputmode="tel" maxlength="20" autocomplete="off"></label>'
               '<label>Rol<select name="rol"><option value="resident">Vecino</option><option value="guard">Vigilante</option>'
               '<option value="community_admin">Administrador</option></select></label>'
               '<div><button class="btn" type="submit">Crear invitación</button></div></form>'
               '<p class="analisis__descripcion">El correo o el teléfono será su usuario. Los familiares los invita cada vecino desde «Mi familia».</p>')
    filas = []
    for p in personas:
        nombre = esc(p["full_name"]) + (f'<br><span class="analisis__descripcion">familiar de {esc(p["vecino"])}</span>' if p.get("vecino") else "")
        estado = "Activa" if p["status"] == "active" else '<span class="estado-suspendida">Suspendida</span>'
        filas.append(f'<tr><td>{nombre}<br><span class="analisis__descripcion">{esc(enmascarar(p["email"], p["phone"]))}</span></td>'
                     f'<td><span class="chip-rol">{ROLES_TEXTO.get(p["role"], p["role"])}</span>{" · Premium" if p["premium"] else ""}</td>'
                     f'<td>{estado}</td><td>{_fecha_corta(p["last_login_at"])}</td><td>{p["camaras"]}</td><td>{p["familiares"]}</td>'
                     f'<td>{"Sí" if p["telegram"] else "—"}</td><td>{_acciones_persona(p, user)}</td></tr>')
    tabla = ('<div class="tabla-personas__envoltura"><table class="tabla-personas"><thead><tr><th>Persona</th><th>Rol</th><th>Estado</th>'
             '<th>Último ingreso</th><th>Cámaras</th><th>Familiares</th><th>Telegram</th><th></th></tr></thead><tbody>'
             + "".join(filas) + "</tbody></table></div>")
    secciones = _seccion("personas-lista", "En tu comunidad", tabla) + _seccion("personas-pendientes", "Invitaciones pendientes",
                                                                                _tabla_pendientes(pendientes, "/admin/personas/invitaciones"))
    return fill(read_template("personas.html"), nav=nav(user, "personas"),
                descripcion="Invita a vecinos, administradores y vigilantes. Cada acción queda registrada.",
                aviso=alert_block(notice[1], notice[0]) if notice else "", enlace=_bloque_enlace(enlace), invitar=invitar, secciones=secciones)


def _seccion(id_, titulo, contenido) -> str:
    return (f'<section class="seccion" aria-labelledby="{id_}"><div class="contenedor"><div class="historial__cabecera">'
            f'<h2 class="historial__titulo" id="{id_}"><span class="pixel">{titulo}</span></h2></div>{contenido}</div></section>')


def _tabla_pendientes(pendientes, base) -> str:
    if not pendientes:
        return '<p class="analisis__descripcion">No hay invitaciones pendientes.</p>'
    filas = []
    for i in pendientes:
        vence = "vencida" if i["vencida"] else f"vence el {suscripciones_fecha(i['expires_at'])}"
        filas.append(f'<tr><td>{esc(i["full_name"])}<br><span class="analisis__descripcion">{esc(enmascarar(i["email"], i["phone"]))}</span></td>'
                     f'<td><span class="chip-rol">{ROLES_TEXTO.get(i["role"], i["role"])}</span></td><td>{vence}</td><td>'
                     f'<form method="post" action="{base}/{esc(i["id"])}/reenviar" style="display:inline"><button class="btn btn--texto" type="submit">Nuevo enlace</button></form> '
                     f'<form method="post" action="{base}/{esc(i["id"])}/revocar" style="display:inline"><button class="btn btn--texto" type="submit">Revocar</button></form></td></tr>')
    return ('<div class="tabla-personas__envoltura"><table class="tabla-personas"><thead><tr><th>Persona</th><th>Rol</th><th>Vigencia</th><th></th>'
            '</tr></thead><tbody>' + "".join(filas) + "</tbody></table></div>")


def _casillas_camaras(camaras, elegidas=(), prefijo="cam") -> str:
    if not camaras:
        return '<p class="analisis__descripcion">Aún no tienes cámaras privadas: tu familiar no vería nada hasta que tengas una.</p>'
    return '<div class="casillas">' + "".join(
        f'<label><input type="checkbox" name="camaras" value="{esc(c["id"])}"{" checked" if c["id"] in elegidas else ""}> {esc(c["name"])}</label>'
        for c in camaras) + "</div>"


def render_familia(user, familiares, camaras, pendientes, maximo, notice=None, enlace=None) -> str:
    invitar = ('<form method="post" action="/familia/invitar" class="form-linea" style="margin-top:24px">'
               '<label>Nombre<input name="nombre" maxlength="120" required></label>'
               '<label>Correo<input name="email" type="email" maxlength="254" autocomplete="off"></label>'
               '<label>Teléfono<input name="phone" inputmode="tel" maxlength="20" autocomplete="off"></label>'
               '<div><button class="btn" type="submit">Crear invitación</button></div>'
               f'<fieldset style="grid-column:1/-1;border:0;padding:0"><legend class="analisis__descripcion">Qué cámaras podrá ver</legend>{_casillas_camaras(camaras)}</fieldset></form>'
               f'<p class="analisis__descripcion">Hasta {maximo} familiares. Ven en vivo y el historial solo de las cámaras que elijas, '
               'y reciben sus alertas si vinculan Telegram. No ven el plan ni pagos.</p>')
    if familiares:
        filas = []
        for f in familiares:
            filas.append(f'<tr><td>{esc(f["full_name"])}<br><span class="analisis__descripcion">{esc(enmascarar(f["email"], f["phone"]))}</span></td>'
                         f'<td><form method="post" action="/familia/{esc(f["id"])}/camaras">{_casillas_camaras(camaras, set(f["camaras"]))}'
                         '<button class="btn btn--texto" type="submit">Guardar cámaras</button></form></td>'
                         f'<td><form method="post" action="/familia/{esc(f["id"])}/quitar"><button class="btn btn--peligro" type="submit">Quitar</button></form></td></tr>')
        lista = ('<div class="tabla-personas__envoltura"><table class="tabla-personas"><thead><tr><th>Familiar</th><th>Cámaras que ve</th><th></th>'
                 '</tr></thead><tbody>' + "".join(filas) + "</tbody></table></div>")
    else:
        lista = '<p class="analisis__descripcion">Todavía no invitaste a nadie.</p>'
    secciones = _seccion("familia-lista", "Tus familiares", lista) + _seccion("familia-pendientes", "Invitaciones pendientes",
                                                                             _tabla_pendientes(pendientes, "/familia/invitaciones"))
    return fill(read_template("familia.html"), nav=nav(user, "familia"),
                descripcion="Comparte tus cámaras con tu familia sin compartir tu contraseña. Puedes cambiar o quitar el acceso cuando quieras.",
                aviso=alert_block(notice[1], notice[0]) if notice else "", enlace=_bloque_enlace(enlace), invitar=invitar, secciones=secciones)


def render_invitacion(inv=None, error=None, token="") -> str:
    """La página pública para aceptar una invitación (usa el mismo marco que «Recuperar contraseña»)."""
    if inv is None:
        cuerpo = ('<div class="analisis__texto"><h1 class="analisis__titulo pixel" id="titulo-acceso">Esta invitación ya no sirve</h1>'
                  '<p class="analisis__descripcion">Pudo vencer, ya se usó o fue revocada. Pide un enlace nuevo a quien te invitó.</p></div>')
    else:
        rol = ROLES_TEXTO.get(inv["role"], "Vecino")
        usuario = inv["email"] or inv["phone"]
        cuerpo = ('<div class="analisis__texto"><h1 class="analisis__titulo pixel" id="titulo-acceso">Te invitaron a INTIVISION</h1>'
                  f'<p class="analisis__descripcion">{esc(inv["invitado_por"] or "Tu comunidad")} te invitó a «{esc(inv["comunidad"])}» como {rol}. '
                  f'Tu usuario será <strong>{esc(usuario)}</strong>.</p></div>'
                  f'<form class="formulario" method="post" action="/invitacion/{esc(token)}" autocomplete="off">'
                  + _campo_clave("nueva", "Elige tu contraseña", "new-password", minimo=True)
                  + _campo_clave("confirmacion", "Repítela", "new-password", minimo=True) + _reglas_clave()
                  + '<label style="display:flex;gap:10px;align-items:flex-start"><input type="checkbox" name="acepta" value="1" required style="margin-top:4px">'
                  '<span class="analisis__descripcion">Acepto que INTIVISION use mi nombre y mi contacto para darme acceso a las cámaras que '
                  'me correspondan y enviarme alertas, y que una IA describa las fotos de los eventos (con los rostros desenfocados antes de '
                  'enviarlas). Puedo darme de baja cuando quiera. He leído la ' + _enlaces_legales() + '.</span></label>'
                  + (_estado_login(error) if error else "")
                  + '<div><button class="btn" type="submit">Crear mi cuenta</button></div></form>')
    return fill(read_template("recuperar.html"), contenido='<div class="contenedor analisis">' + cuerpo + "</div>").replace(
        "<title>Recuperar contraseña · INTIVISION</title>", "<title>Invitación · INTIVISION</title>", 1)



# ------------------------------------------------------------------ comunicados y asistente

def _parrafos(texto) -> str:
    return esc(texto or "")


def difusion_form(d) -> str:
    """El interruptor de la revisión de alertas (H6): las alertas de zonas comunes pasan por un administrador y luego llegan a todos."""
    d = d or {"enabled": False, "timeout_s": 180}
    minutos = "".join(f'<option value="{m}"{" selected" if d["timeout_s"] == m * 60 else ""}>{m} min</option>' for m in (2, 3, 5, 10))
    return ('<form method="post" action="/admin/difusion" class="form-columna">'
            '<label style="display:flex;gap:10px;align-items:flex-start;color:inherit">'
            f'<input type="checkbox" name="activa" value="1"{" checked" if d["enabled"] else ""} style="margin-top:4px">'
            '<span><strong>Avisar a toda la comunidad las alertas de zonas comunes.</strong> Primero llegan a la administración para '
            'confirmarlas o descartarlas; si se confirman, o si nadie responde a tiempo, llegan a todos los vecinos. '
            'Las cámaras privadas no se difunden: su dueño decide con el botón SOS.</span></label>'
            f'<label for="espera">Tiempo para revisar antes de avisar a todos</label><select id="espera" name="minutos">{minutos}</select>'
            '<div><button class="btn" type="submit">Guardar</button></div></form>')


def render_sos(user, evento=None, notice=None) -> str:
    """Confirmar el SOS: dos pasos para que no se envíe por un toque accidental."""
    adjunto = ""
    if evento:
        adjunto = (f'<input type="hidden" name="evento" value="{esc(evento["id"])}">'
                   f'<p class="analisis__descripcion">Se compartirá con todos la foto del evento #{esc(evento["id"])} '
                   f'({esc(evento["camara"])}, {esc(evento["hora"])}).</p>')
    cuerpo = ('<form method="post" action="/sos" class="form-columna">'
              '<label for="mensaje">Qué pasa (opcional)</label>'
              '<textarea id="mensaje" name="mensaje" maxlength="280" placeholder="Ej.: alguien intenta abrir la puerta del garaje del 214"></textarea>'
              + adjunto +
              '<input type="hidden" name="confirmacion" value="si">'
              '<div><button class="btn btn--peligro boton-sos--grande" type="submit">🚨 Enviar SOS a toda la comunidad</button></div>'
              '<p class="analisis__descripcion">Llega a la vez por Telegram a todos tus vecinos, al vigilante y a la administración, y queda '
              'en «Comunicados». Úsalo solo en una emergencia. Si corre peligro una vida, llama también al 105.</p></form>')
    return fill(_plantilla_con_titulo("SOS vecinal"),
                nav=nav(user, "sos"), descripcion="Pide ayuda a toda tu comunidad.",
                aviso=alert_block(notice[1], notice[0]) if notice else "", enlace="", invitar=cuerpo, secciones="")


def render_comunicados(user, lista, notice=None, borrador=None, alcances=None, ia_disponible=False, difusion=None) -> str:
    from backend import comunicados as com
    componer = ""
    if user["role"] == "community_admin":
        b = borrador or {}
        opciones = "".join(
            f'<option value="{a}"{" selected" if a == b.get("audiencia", "todos") else ""}>{com.AUDIENCIA_TEXTO[a]} · '
            f'{(alcances or {}).get(a, {}).get("total", 0)} personas, {(alcances or {}).get(a, {}).get("telegram", 0)} con Telegram</option>'
            for a in com.AUDIENCIAS)
        idea = ('<form method="post" action="/comunicados/redactar" class="form-columna">'
                '<label for="idea">1. Escribe la idea con tus palabras</label>'
                f'<textarea id="idea" name="idea" maxlength="1500" placeholder="Ej.: reunión de la junta el sábado a las 7 pm en el parque para hablar de la cámara nueva">{esc(b.get("idea", ""))}</textarea>'
                + ('<div><button class="btn" type="submit">Redactar con IA</button></div>' if ia_disponible else
                   '<p class="analisis__descripcion">La IA no está configurada en este servidor: escribe el comunicado directamente abajo.</p>')
                + '</form>')
        envio = ('<form method="post" action="/comunicados/enviar" class="form-columna">'
                 '<label for="titulo">2. Revisa y edita antes de enviar · Título</label>'
                 f'<input id="titulo" name="titulo" maxlength="120" required value="{esc(b.get("titulo", ""))}">'
                 '<label for="mensaje">Mensaje</label>'
                 f'<textarea id="mensaje" name="mensaje" maxlength="1500" required>{esc(b.get("mensaje", ""))}</textarea>'
                 f'<label for="audiencia">¿A quién?</label><select id="audiencia" name="audiencia">{opciones}</select>'
                 f'<input type="hidden" name="ai" value="{"1" if b.get("ai") else "0"}">'
                 '<div><button class="btn" type="submit">Enviar a la comunidad</button></div>'
                 '<p class="analisis__descripcion">Llega a la vez por Telegram a quienes lo tienen vinculado, y todos lo ven aquí, en «Comunicados».</p></form>')
        componer = idea + envio
    if user["role"] == "community_admin":
        componer += difusion_form(difusion)
    tarjetas = []
    for c in lista:
        kind = c.get("kind") or "comunicado"
        meta = f'{esc(suscripciones_fecha(c["created_at"]))} · {esc(c["autor"] or "Administración")} · {com.AUDIENCIA_TEXTO.get(c["audience"], "")}'
        if user["role"] == "community_admin":
            meta += f' · llegó por Telegram a {c["enviados"]} de {c["recipients"]}'
        extra = ""
        if kind == "sos":
            foto = (f'<img class="tarjeta-comunicado__foto" src="/sos/{esc(c["id"])}/foto" loading="lazy" alt="Foto compartida con el SOS">'
                    if c.get("event_id") else "")
            if c.get("resolved_at"):
                estado = f'<p class="tarjeta-comunicado__meta">✅ Atendido por {esc(c.get("atendido_por") or "la administración")}</p>'
            elif user["role"] in ("community_admin", "guard"):
                estado = (f'<form method="post" action="/sos/{esc(c["id"])}/atendido"><button class="btn" type="submit">'
                          'Marcar como atendido</button></form>')
            else:
                estado = '<p class="tarjeta-comunicado__meta">Sin atender todavía</p>'
            extra = foto + estado
        clase = " tarjeta-comunicado--sos" if kind == "sos" else ""
        titulo = ("🚨 " if kind == "sos" else "✅ " if kind == "sos_atendido" else "🏘️ " if kind == "aliada" else "") + esc(c["title"])
        tarjetas.append(f'<article class="tarjeta-comunicado{clase}"><h3>{titulo}</h3><span class="tarjeta-comunicado__meta">{meta}'
                        + (' <span class="marca-ia">redactado con IA</span>' if c["ai_assisted"] else "")
                        + f'</span><p class="tarjeta-comunicado__cuerpo">{_parrafos(c["body"])}</p>{extra}</article>')
    listado = ('<div class="lista-comunicados">' + "".join(tarjetas) + "</div>") if tarjetas else \
        '<p class="analisis__descripcion">Todavía no hay comunicados.</p>'
    return fill(read_template("comunicados.html"), nav=nav(user, "comunicados"),
                descripcion=("Avisos de la junta para toda la comunidad." if user["role"] != "community_admin" else
                             "Escribe la idea, deja que la IA la redacte, revísala y envíala a toda la comunidad a la vez."),
                aviso=alert_block(notice[1], notice[0]) if notice else "", enlace="", invitar=componer,
                secciones=_seccion("lista-comunicados", "Comunicados", listado))


def render_asistente(user, limite, usadas, recientes, notice=None, pregunta="", respuesta=None, fotos=None) -> str:
    if limite <= 0:
        destino = ('<a class="btn" href="/plan">Ver el Plan Premium</a>' if user.get("role") in ("resident", "community_admin") else
                   '<p class="analisis__descripcion">Pídele a tu vecino o a la administración que activen el Plan Premium.</p>')
        cuerpo = ('<div class="form-columna"><p class="analisis__descripcion">Pregunta en tus propias palabras: «¿Pasó algo anoche?», '
                  '«¿Cuántas alertas hubo esta semana en el portón?». Es parte del Plan Premium.</p>' + destino + '</div>')
        return fill(read_template("asistente.html"), nav=nav(user, "asistente"), descripcion="Tus cámaras responden tus preguntas.",
                    aviso=alert_block(notice[1], notice[0]) if notice else "", enlace="", invitar=cuerpo, secciones="")
    ejemplos = ("¿Pasó algo anoche?", "¿Cuántas alertas hubo esta semana y en qué cámara?", "¿A qué hora suele haber más alertas?",
                "¿Hubo alguna alerta de nivel alto hoy?")
    formulario = ('<form method="post" action="/asistente" class="form-columna"><label for="pregunta">Tu pregunta</label>'
                  f'<textarea id="pregunta" name="pregunta" maxlength="500" required>{esc(pregunta)}</textarea>'
                  '<div class="ejemplos">' + "".join(f'<button type="submit" name="ejemplo" value="{esc(e)}">{esc(e)}</button>' for e in ejemplos)
                  + '</div><div><button class="btn" type="submit">Preguntar</button></div>'
                  f'<p class="analisis__descripcion">Hoy te quedan {max(0, limite - usadas)} de {limite} preguntas. También puedes preguntar en Telegram: '
                  '<strong>/pregunta</strong> seguido de tu pregunta.</p></form>')
    if respuesta is not None:
        galeria = "".join(
            f'<figure class="foto-evento"><a href="/evidence/{esc(f["imagen"])}" target="_blank" rel="noopener">'
            f'<img src="/evidence/{esc(f["imagen"])}" loading="lazy" alt="Foto del evento #{esc(f["evento"])}"></a>'
            f'<figcaption>#{esc(f["evento"])} · {esc(f["hora"])} · {esc(f["camara"])} · {esc(f["nivel"])}</figcaption></figure>'
            for f in (fotos or []))
        formulario += ('<div class="form-columna"><span class="marca-ia">respuesta de la IA · verifica en el historial</span>'
                       f'<div class="respuesta-ia">{esc(respuesta)}</div>'
                       + (f'<div class="galeria-eventos">{galeria}</div>' if galeria else "") + '</div>')
    previas = "".join(f'<article class="tarjeta-comunicado"><h3>{esc(r["question"])}</h3>'
                      f'<span class="tarjeta-comunicado__meta">{esc(suscripciones_fecha(r["created_at"]))}</span>'
                      f'<p class="tarjeta-comunicado__cuerpo">{esc(r["answer"] or "")}</p></article>' for r in recientes)
    secciones = _seccion("asistente-recientes", "Tus últimas preguntas", f'<div class="lista-comunicados">{previas}</div>') if recientes else ""
    return fill(read_template("asistente.html"), nav=nav(user, "asistente"),
                descripcion="Pregunta en tus palabras. Respondo solo con lo que puedes ver en INTIVISION; nunca cambio nada.",
                aviso=alert_block(notice[1], notice[0]) if notice else "", enlace="", invitar=formulario, secciones=secciones)



# ------------------------------------------------------------------ modos operativos

def _estado_modo(m, alcance) -> str:
    from backend import modos
    if not m:
        return '<p class="analisis__descripcion">Estado actual: <strong>normal</strong>.</p>'
    return (f'<form method="post" action="/modos/normal" class="form-columna"><p class="analisis__descripcion">Estado actual: '
            f'<strong>modo {modos.NOMBRE[m["mode"]]}</strong> hasta el {esc(modos.hora_lima(m["ends_at"]))}: {esc(modos.EXPLICA[m["mode"]])}.</p>'
            f'<input type="hidden" name="alcance" value="{alcance}"><div><button class="btn" type="submit">Volver a normal</button></div></form>')


def _form_modo(modo, opciones, etiqueta) -> str:
    from backend import modos
    sel = "".join(f'<option value="{v}">{t}</option>' for v, t in opciones)
    return (f'<form method="post" action="/modos" class="form-columna"><input type="hidden" name="modo" value="{modo}">'
            f'<label for="v-{modo}"><strong>{modos.NOMBRE[modo]}</strong>: {esc(modos.EXPLICA[modo])}. {etiqueta}</label>'
            f'<select id="v-{modo}" name="valor">{sel}</select><div><button class="btn" type="submit">Activar {modos.NOMBRE[modo]}</button></div></form>')


def render_modos(user, casa, comun, notice=None) -> str:
    partes = []
    if user.get("role") in ("resident", "community_admin"):
        partes.append('<h2 class="historial__titulo"><span class="pixel">Tu casa</span></h2>' + _estado_modo(casa, "vivienda")
                      + _form_modo("visita", [("2h", "2 horas"), ("4h", "4 horas"), ("6h", "6 horas"), ("12h", "12 horas")], "¿Por cuánto tiempo?")
                      + _form_modo("vacaciones", [("1d", "1 día"), ("3d", "3 días"), ("7d", "7 días"), ("14d", "14 días"), ("30d", "30 días"),
                                                  ("60d", "60 días")], "¿Cuántos días?"))
    if user.get("role") == "community_admin":
        partes.append('<h2 class="historial__titulo"><span class="pixel">Zonas comunes</span></h2>' + _estado_modo(comun, "comunidad")
                      + _form_modo("evento", [("2h", "2 horas"), ("4h", "4 horas"), ("8h", "8 horas"), ("24h", "24 horas")], "¿Por cuánto tiempo?")
                      + _form_modo("mantenimiento", [("1h", "1 hora"), ("2h", "2 horas"), ("4h", "4 horas"), ("8h", "8 horas"), ("12h", "12 horas")],
                                   "¿Por cuánto tiempo?"))
    elif comun:
        from backend import modos
        partes.append(f'<p class="analisis__descripcion">Zonas comunes: modo {modos.NOMBRE[comun["mode"]]} hasta el {esc(modos.hora_lima(comun["ends_at"]))}.</p>')
    cuerpo = "".join(partes) + ('<p class="analisis__descripcion">Las posturas (caída, manos arriba, trepar) y las armas siempre avisan, en '
                                'cualquier modo. Cada modo vence solo. Tu modo no se comparte con nadie. También por Telegram: /modo</p>')
    return fill(_plantilla_con_titulo("Modo de la casa"),
                nav=nav(user, "modos"), descripcion="Dile al sistema lo que pasa en casa para que avise mejor.",
                aviso=alert_block(notice[1], notice[0]) if notice else "", enlace="", invitar=cuerpo, secciones="")



# ------------------------------------------------------------------ cuadras aliadas

def render_aliadas(user, conf, cercanas, vinculos, notice=None) -> str:
    def boton(accion, lid, texto, clase="btn btn--texto"):
        return (f'<form method="post" action="/aliadas/{lid}/{accion}" style="display:inline">'
                f'<button class="{clase}" type="submit">{texto}</button></form>')
    radios = "".join(f'<option value="{r}"{" selected" if conf["alliance_radius_m"] == r else ""}>{r / 1000:g} km</option>' for r in (500, 1000, 1500, 2000))
    lat = "" if conf["center_lat"] is None else f'{float(conf["center_lat"]):.6f}'
    lng = "" if conf["center_lng"] is None else f'{float(conf["center_lng"]):.6f}'
    config = ('<form method="post" action="/aliadas/config" class="form-columna">'
              '<label style="display:flex;gap:10px;align-items:flex-start;color:inherit">'
              f'<input type="checkbox" name="visible" value="1"{" checked" if conf["alliance_visible"] else ""} style="margin-top:4px">'
              '<span><strong>Visible para alianzas.</strong> Otras cuadras cercanas podrán encontrar a la tuya por su nombre y una distancia '
              'aproximada, nunca su ubicación exacta, personas ni cámaras.</span></label>'
              f'<label for="radio">Radio de búsqueda</label><select id="radio" name="radio">{radios}</select>'
              f'<label for="lat">Latitud del centro de tu cuadra</label><input id="lat" name="lat" inputmode="decimal" value="{lat}" placeholder="-12.083000">'
              f'<label for="lng">Longitud</label><input id="lng" name="lng" inputmode="decimal" value="{lng}" placeholder="-76.938000">'
              '<div><button class="btn" type="submit">Guardar</button></div></form>')
    if conf["center_lat"] is None:
        lista = '<p class="analisis__descripcion">Fija el centro de tu cuadra para buscar cuadras cercanas.</p>'
    elif not cercanas:
        lista = '<p class="analisis__descripcion">No hay cuadras visibles para alianzas dentro de tu radio.</p>'
    else:
        filas = []
        for c in cercanas:
            accion = ("Alianza activa" if c["vinculo"] == "aceptada" else "Solicitud pendiente" if c["vinculo"] == "pendiente"
                      else "No disponible" if c["vinculo"] == "bloqueada" else
                      f'<form method="post" action="/aliadas/solicitar/{esc(c["id"])}" style="display:inline"><button class="btn" type="submit">Enviar solicitud</button></form>')
            filas.append(f'<tr><td>{esc(c["name"])}</td><td>{esc(c["banda"])}</td><td>{accion}</td></tr>')
        lista = ('<div class="tabla-personas__envoltura"><table class="tabla-personas"><thead><tr><th>Cuadra</th><th>Distancia</th><th></th></tr></thead><tbody>'
                 + "".join(filas) + "</tbody></table></div>")
    recibidas = "".join(f'<p>{esc(v["nombre"])} quiere ser tu aliada. ' + boton("aceptar", v["id"], "Aceptar", "btn") + " "
                        + boton("rechazar", v["id"], "Rechazar") + " " + boton("bloquear", v["id"], "Bloquear") + "</p>" for v in vinculos["recibidas"])
    enviadas = "".join(f'<p>Esperando respuesta de {esc(v["nombre"])} (vence el {suscripciones_fecha(v["vence"])}).</p>' for v in vinculos["enviadas"])
    aliadas = "".join(f'<p>🤝 {esc(v["nombre"])} ' + boton("revocar", v["id"], "Revocar alianza") + "</p>" for v in vinculos["aliadas"])
    aviso = ('<form method="post" action="/aliadas/avisar" class="form-columna"><label for="texto">Avisar a tus cuadras aliadas</label>'
             '<textarea id="texto" name="texto" maxlength="280" placeholder="Ej.: a las 22:40 confirmamos una persona forzando una puerta en el pasaje"></textarea>'
             '<div><button class="btn" type="submit">Avisar a cuadras aliadas</button></div>'
             '<p class="analisis__descripcion">Solo texto: sin fotos, sin nombres de vecinos ni datos de cámaras. Llega a la administración y los '
             'vigilantes de cada cuadra aliada.</p></form>') if vinculos["aliadas"] else ""
    secciones = (_seccion("aliadas-cercanas", "Cuadras cercanas", lista)
                 + (_seccion("aliadas-recibidas", "Solicitudes recibidas", recibidas) if recibidas else "")
                 + (_seccion("aliadas-enviadas", "Solicitudes enviadas", enviadas) if enviadas else "")
                 + _seccion("aliadas-activas", "Tus cuadras aliadas", (aliadas or '<p class="analisis__descripcion">Todavía no tienes aliadas.</p>') + aviso))
    return fill(_plantilla_con_titulo("Cuadras aliadas"),
                nav=nav(user, "aliadas"), descripcion="Coopera con las cuadras vecinas: ambas aceptan la alianza y cada aviso lo decide una persona.",
                aviso=alert_block(notice[1], notice[0]) if notice else "", enlace="", invitar=config, secciones=secciones)



# ------------------------------------------------------------------ registro de comunidades, bienvenida, mini PC, mi comunidad y mi perfil

def render_registro(distritos, datos=None, error=None, abierto=True) -> str:
    """Página pública: crear una comunidad y su cuenta de administración (usa el mismo marco que «Recuperar contraseña»)."""
    from backend import comunidades
    d = datos or {}
    if not abierto:
        cuerpo = ('<div class="analisis__texto"><h1 class="analisis__titulo pixel" id="titulo-acceso">Registro cerrado por ahora</h1>'
                  '<p class="analisis__descripcion">Escríbenos y creamos tu comunidad. <a href="/login">Volver a iniciar sesión</a>.</p></div>')
    else:
        def campo(nombre, etiqueta, tipo="text", auto="off", requerido=True, extra=""):
            return (f'<div class="campo"><label class="campo__etiqueta" for="{nombre}">{etiqueta}</label>'
                    f'<input class="campo__entrada" id="{nombre}" name="{nombre}" type="{tipo}" autocomplete="{auto}" value="{esc(d.get(nombre, ""))}"'
                    f'{" required" if requerido else ""}{extra}></div>')
        tipos = "".join(f'<option value="{k}"{" selected" if d.get("tipo", "cuadra") == k else ""}>{v}</option>' for k, v in comunidades.TIPOS.items())
        opciones = "".join(f'<option value="{esc(x["ubigeo"])}"{" selected" if d.get("distrito") == x["ubigeo"] else ""}>'
                           f'{esc(x["name"])}{" (Callao)" if x["department"] == "Callao" else ""}</option>' for x in distritos)
        cuerpo = ('<div class="analisis__texto"><h1 class="analisis__titulo pixel" id="titulo-acceso">Crea tu comunidad</h1>'
                  '<p class="analisis__descripcion">Para un hogar, una cuadra o un condominio. Después de crearla eliges tu plan: con el primer '
                  'pago tu comunidad queda activa y puedes registrar tu mini PC e invitar a tu familia o tus vecinos.</p></div>'
                  '<form class="formulario" method="post" action="/registro" autocomplete="off">'
                  + campo("comunidad", "Nombre de tu comunidad", extra=' maxlength="80" placeholder="Ej.: Cuadra 5 de Los Pinos"')
                  + f'<div class="campo"><label class="campo__etiqueta" for="tipo">Es un</label><select class="campo__entrada" id="tipo" name="tipo">{tipos}</select></div>'
                  + f'<div class="campo"><label class="campo__etiqueta" for="distrito">Distrito</label><select class="campo__entrada" id="distrito" name="distrito" required>'
                    f'<option value="">Elige tu distrito</option>{opciones}</select></div>'
                  + campo("nombre", "Tu nombre", auto="name", extra=' maxlength="80"')
                  + campo("email", "Tu correo (será tu usuario)", tipo="email", auto="email", extra=' maxlength="254"')
                  + campo("telefono", "Tu teléfono (opcional)", tipo="tel", auto="tel", requerido=False, extra=' maxlength="20"')
                  + _campo_clave("clave", "Elige tu contraseña", "new-password", minimo=True)
                  + _campo_clave("confirmacion", "Repítela", "new-password", minimo=True) + _reglas_clave()
                  + '<div style="position:absolute;left:-10000px" aria-hidden="true"><label for="sitio_web">No llenar</label>'
                    '<input id="sitio_web" name="sitio_web" tabindex="-1" autocomplete="off"></div>'
                  + '<label style="display:flex;gap:10px;align-items:flex-start"><input type="checkbox" name="acepta" value="1" required style="margin-top:4px">'
                    '<span class="analisis__descripcion">Acepto que INTIVISION use mis datos para crear y administrar la comunidad, darme acceso a sus '
                    'cámaras y enviarme alertas, y que una IA describa las fotos de los eventos (con los rostros desenfocados antes de enviarlas). '
                    'Como administración, me comprometo a invitar solo a personas que estén de acuerdo. He leído la ' + _enlaces_legales() + '.</span></label>'
                  + (_estado_login(error) if error else "")
                  + '<div><button class="btn" type="submit">Crear mi comunidad</button></div>'
                    '<p class="analisis__descripcion">¿Ya tienes cuenta? <a href="/login">Inicia sesión</a>.</p></form>')
    return fill(read_template("recuperar.html"), contenido='<div class="contenedor analisis">' + cuerpo + "</div>").replace(
        "<title>Recuperar contraseña · INTIVISION</title>", "<title>Crea tu comunidad · INTIVISION</title>", 1)


def _enlaces_legales() -> str:
    return ('<a href="/privacidad" target="_blank" rel="noopener">Política de Privacidad</a> y los '
            '<a href="/terminos" target="_blank" rel="noopener">Términos y Condiciones</a>')


def _plantilla_con_titulo(titulo: str) -> str:
    """
    La plantilla de Comunicados la reutilizan otras pantallas: hay que cambiar el título de la pestaña Y el encabezado visible
    (antes solo se cambiaba el primero y todas mostraban «Comunicados»).
    """
    return (read_template("comunicados.html")
            .replace("<title>Comunicados · INTIVISION</title>", f"<title>{esc(titulo)} · INTIVISION</title>")
            .replace('aria-labelledby="titulo-comunicados"', 'aria-labelledby="titulo-pagina"')
            .replace('id="titulo-comunicados">Comunicados</h1>', f'id="titulo-pagina">{esc(titulo)}</h1>'))


def _pagina(user, activo, titulo, descripcion, cuerpo, notice=None, secciones="") -> str:
    return fill(_plantilla_con_titulo(titulo),
                nav=nav(user, activo), descripcion=descripcion, aviso=alert_block(notice[1], notice[0]) if notice else "", enlace="",
                invitar=cuerpo, secciones=secciones)


def render_bienvenida(user, e, telegram) -> str:
    from backend import comunidades
    activa = e["status"] == "activa"

    def paso(hecho, titulo, texto, enlace=None, etiqueta=None):
        marca = "✓" if hecho else "○"
        boton = f' <a class="btn btn--texto" href="{enlace}">{etiqueta}</a>' if enlace and not hecho else ""
        return f'<p class="analisis__descripcion">{marca} <strong>{titulo}</strong>: {texto}{boton}</p>'
    cuerpo = (f'<p class="analisis__descripcion">«{esc(e["name"])}» · {comunidades.TIPOS.get(e["kind"], "Cuadra")} en {esc(e["distrito"] or "")}.</p>'
              + paso(telegram, "Vincula tu Telegram", "ahí llegan las alertas y los avisos", "/alerts", "Vincular")
              + paso(activa, "Activa tu comunidad", "elige tu plan; con el primer pago queda activa" if not activa else
                     "activa" + (" (Mercado Pago confirma tu primer cobro, hasta una hora)" if e.get("provisional") else ""), "/plan", "Elegir plan")
              + paso(e["mini_pc"] > 0, "Registra tu mini PC", "crea su token y ponlo en la mini PC", "/admin/minipc" if activa else None,
                     "Agregar mini PC")
              + paso(e["personas"] > 1, "Invita a tu familia o tus vecinos", "desde «Personas»", "/admin/personas" if activa else None, "Invitar"))
    if e["status"] == "suspendida":
        cuerpo = '<p class="analisis__descripcion">Tu comunidad está suspendida. Escríbenos para revisarlo.</p>'
    return _pagina(user, "bienvenida", "Bienvenida", "Tu comunidad en cuatro pasos.", cuerpo)


def render_minipc(user, e, lista, notice=None, token=None, pc=None, base="") -> str:
    """Mini PC de la comunidad. El token aparece UNA sola vez, justo después de crearlo o regenerarlo."""
    partes = []
    if token:
        partes.append('<div class="visibilidad"><p class="visibilidad__texto"><strong>Token de «' + esc(pc["name"]) + '»: cópialo ahora, no se '
                      'volverá a mostrar.</strong></p><pre class="respuesta-ia" style="user-select:all">' + esc(token) + '</pre>'
                      '<p class="visibilidad__texto">En la mini PC, dentro de la carpeta <code>edge</code>, el archivo <code>.env</code> debe decir:</p>'
                      f'<pre class="respuesta-ia">SERVER_URL={esc(base)}\nEDGE_TOKEN={esc(token)}</pre>'
                      '<p class="visibilidad__texto">No lo envíes por chat ni lo subas a git. Si se pierde, regenéralo aquí.</p></div>')
    if e["status"] != "activa":
        partes.append('<p class="analisis__descripcion">Para registrar una mini PC, primero activa tu comunidad en <a href="/plan">Mi plan</a>.</p>')
    else:
        limite = e["limite_mini_pc"]
        partes.append('<form method="post" action="/admin/minipc" class="form-columna"><label for="nombre-pc">Nombre de la mini PC</label>'
                      '<input id="nombre-pc" name="nombre" maxlength="40" placeholder="mini-pc-1" required>' + campo_codigo(user, "codigo-nueva-pc")
                      + '<div><button class="btn" type="submit">Agregar mini PC</button></div>'
                      + (f'<p class="analisis__descripcion">Tu comunidad puede tener hasta {limite} mini PC.</p>' if limite else "") + '</form>')
    filas = []
    for p in lista:
        estado = {"active": "Activa", "pending": "Pendiente", "revoked": "Revocada"}.get(p["status"], p["status"])
        visto = suscripciones_fecha(p["last_seen_at"]) if p["last_seen_at"] else "nunca"
        acciones = "" if p["status"] == "revoked" else (
            f'<form method="post" action="/admin/minipc/{esc(p["id"])}/regenerar" style="display:inline">'
            + campo_codigo(user, f"codigo-regenerar-{esc(p['id'])}", "Código de tu app, para regenerar")
            + '<button class="btn btn--texto" type="submit">Regenerar token</button></form> '
            f'<form method="post" action="/admin/minipc/{esc(p["id"])}/revocar" style="display:inline"><button class="btn btn--texto" type="submit">Revocar</button></form>')
        filas.append(f'<tr><td>{esc(p["name"])}</td><td>{estado}</td><td>{esc(p["version"] or "")}</td><td>{visto}</td><td>{acciones}</td></tr>')
    tabla = ('<div class="tabla-personas__envoltura"><table class="tabla-personas"><thead><tr><th>Mini PC</th><th>Estado</th><th>Versión</th>'
             '<th>Última conexión</th><th></th></tr></thead><tbody>' + "".join(filas) + "</tbody></table></div>") if filas else \
        '<p class="analisis__descripcion">Todavía no hay mini PC registradas.</p>'
    return _pagina(user, "minipc", "Mini PC", "Cada mini PC se conecta con su propio token.", "".join(partes), notice,
                   _seccion("lista-minipc", "Tus mini PC", tabla))


def render_mi_comunidad(user, e, notice=None) -> str:
    from backend import comunidades
    tipos = "".join(f'<option value="{k}"{" selected" if e["kind"] == k else ""}>{v}</option>' for k, v in comunidades.TIPOS.items())
    estado = {"activa": "Activa", "pendiente_pago": "Pendiente de pago", "suspendida": "Suspendida"}.get(e["status"], e["status"])
    if e.get("provisional"):
        estado = "Activa (Mercado Pago confirma tu primer cobro, hasta una hora)"
    limites = (f'{e["mini_pc"]} de {e["limite_mini_pc"]} mini PC · {e["personas"]} de {e["limite_personas"]} personas'
               if e["limite_mini_pc"] else "Sin límites")
    cuerpo = (f'<p class="analisis__descripcion">Estado: <strong>{estado}</strong> · Distrito: {esc(e["distrito"] or "")} · {limites}.</p>'
              '<form method="post" action="/mi-comunidad" class="form-columna">'
              f'<label for="nombre">Nombre</label><input id="nombre" name="nombre" maxlength="80" value="{esc(e["name"])}" required>'
              f'<label for="tipo">Es un</label><select id="tipo" name="tipo">{tipos}</select>'
              '<div><button class="btn" type="submit">Guardar</button></div></form>'
              '<p class="analisis__descripcion">La ubicación y las alianzas con cuadras vecinas están en «Cuadras aliadas».</p>')
    return _pagina(user, "mi-comunidad", "Mi comunidad", "Los datos de tu comunidad.", cuerpo, notice)


def render_mi_perfil(user, p, notice=None) -> str:
    cuerpo = ('<form method="post" action="/mi-perfil" class="form-columna">'
              f'<label for="nombre">Nombre</label><input id="nombre" name="nombre" maxlength="80" value="{esc(p["full_name"])}" required autocomplete="name">'
              f'<label for="telefono">Teléfono</label><input id="telefono" name="telefono" maxlength="20" value="{esc(p["phone"] or "")}" autocomplete="tel">'
              f'<label for="email">Correo (tu usuario para entrar)</label><input id="email" name="email" type="email" maxlength="254" value="{esc(p["email"] or "")}" autocomplete="email">'
              '<label for="clave">Contraseña actual (solo si cambias tu correo)</label>'
              '<input id="clave" name="clave" type="password" maxlength="1024" autocomplete="current-password">'
              + (('<label for="codigo-perfil">Código de tu app (solo si cambias tu correo)</label>'
                  '<input id="codigo-perfil" name="codigo" inputmode="numeric" autocomplete="one-time-code" maxlength="6">') if user.get("mfa_activa") else "")
              + '<div><button class="btn" type="submit">Guardar</button></div></form>')
    return _pagina(user, "mi-perfil", "Mi perfil", "Tus datos de contacto.", cuerpo, notice)



# ------------------------------------------------------------------ verificación en 2 pasos

def render_login_2fa(error=None) -> str:
    """El segundo paso al entrar: el código de la app (o uno de recuperación) y «recordar este dispositivo 30 días»."""
    cuerpo = ('<div class="analisis__texto"><h1 class="analisis__titulo pixel" id="titulo-acceso">Verificación en 2 pasos</h1>'
              '<p class="analisis__descripcion">Abre tu app autenticadora (por ejemplo, Microsoft Authenticator) y escribe el código de '
              '6 dígitos de INTIVISION.</p></div>'
              '<form class="formulario" method="post" action="/login/2fa" autocomplete="off">'
              '<div class="campo"><label class="campo__etiqueta" for="codigo">Código</label>'
              '<input class="campo__entrada" id="codigo" name="codigo" inputmode="numeric" autocomplete="one-time-code" maxlength="9" '
              'autofocus required></div>'
              '<label style="display:flex;gap:10px;align-items:flex-start"><input type="checkbox" name="recordar" value="1" style="margin-top:4px">'
              '<span class="analisis__descripcion">Recordar este dispositivo 30 días. <strong>Solo en tu dispositivo personal.</strong> '
              'La contraseña se pide siempre.</span></label>'
              + (_estado_login(error) if error else "")
              + '<div><button class="btn" type="submit">Entrar</button></div>'
              '<p class="analisis__descripcion">¿No tienes tu teléfono? Escribe uno de tus códigos de recuperación (por ejemplo, ABCD-EF23). '
              '<a href="/login">Volver</a>.</p></form>')
    return fill(read_template("recuperar.html"), contenido='<div class="contenedor analisis">' + cuerpo + "</div>").replace(
        "<title>Recuperar contraseña · INTIVISION</title>", "<title>Verificación en 2 pasos · INTIVISION</title>", 1)


def render_dospasos(user, e, dispositivos, notice=None, preparacion=None, codigos=None) -> str:
    partes = []
    if codigos:
        lista = "".join(f"<li><code>{esc(c)}</code></li>" for c in codigos)
        partes.append('<div class="visibilidad"><p class="visibilidad__texto"><strong>Tus códigos de recuperación. Guárdalos ahora: no se '
                      'volverán a mostrar.</strong> Cada uno sirve una sola vez para entrar si pierdes tu teléfono. Anótalos en papel o '
                      'guárdalos en un gestor de contraseñas; no los envíes por chat.</p>'
                      f'<ul style="columns:2;font-family:monospace">{lista}</ul></div>')
    if not e["configurado"]:
        partes.append('<p class="analisis__descripcion">La verificación en 2 pasos aún no está configurada en el servidor. '
                      'Avísale a soporte (falta MFA_CLAVE).</p>')
    elif e["activa"]:
        partes.append(f'<p class="analisis__descripcion">Estado: <strong>activa</strong> desde el {suscripciones_fecha(e["totp_enabled_at"])}. '
                      f'Te quedan {e["codigos"]} códigos de recuperación.</p>'
                      '<form method="post" action="/cuenta/2fa/codigos" class="form-columna">'
                      + campo_codigo(user, "codigo-regenerar-codigos", "Código de tu app, para generar códigos nuevos")
                      + '<div><button class="btn btn--texto" type="submit">Generar códigos de recuperación nuevos</button></div></form>')
        filas = "".join(
            f'<tr><td>{esc(d["label"])}</td><td>{suscripciones_fecha(d["created_at"])}</td><td>{suscripciones_fecha(d["expires_at"])}</td>'
            f'<td>{suscripciones_fecha(d["last_used_at"]) if d["last_used_at"] else "—"}</td>'
            f'<td><form method="post" action="/cuenta/2fa/dispositivos/{esc(d["id"])}/quitar"><button class="btn btn--texto" type="submit">Quitar</button></form></td></tr>'
            for d in dispositivos)
        partes.append('<h2 class="historial__titulo"><span class="pixel">Dispositivos de confianza</span></h2>'
                      + ('<div class="tabla-personas__envoltura"><table class="tabla-personas"><thead><tr><th>Dispositivo</th><th>Desde</th>'
                         '<th>Vence</th><th>Último uso</th><th></th></tr></thead><tbody>' + filas + '</tbody></table></div>'
                         '<form method="post" action="/cuenta/2fa/dispositivos/todos/quitar"><button class="btn btn--texto" type="submit">'
                         'Quitar todos</button></form>' if filas else
                         '<p class="analisis__descripcion">Ninguno. Al entrar puedes marcar «Recordar este dispositivo 30 días».</p>'))
        if user.get("role") == "community_admin":
            aviso_admin = ('<p class="analisis__descripcion">Como administración la verificación es obligatoria: si la desactivas, '
                           'tendrás que activarla de nuevo para seguir administrando.</p>')
        else:
            aviso_admin = ""
        partes.append('<h2 class="historial__titulo"><span class="pixel">Desactivar</span></h2>' + aviso_admin
                      + '<form method="post" action="/cuenta/2fa/desactivar" class="form-columna">'
                      '<label for="clave-desactivar">Tu contraseña</label><input id="clave-desactivar" name="clave" type="password" '
                      'autocomplete="current-password" maxlength="1024" required>'
                      '<label for="codigo-desactivar">Código de tu app o un código de recuperación</label>'
                      '<input id="codigo-desactivar" name="codigo" autocomplete="one-time-code" maxlength="9" required>'
                      '<div><button class="btn btn--peligro" type="submit">Desactivar la verificación en 2 pasos</button></div></form>')
    elif preparacion:
        partes.append('<ol class="analisis__descripcion">'
                      '<li>En Microsoft Authenticator (u otra app), toca <strong>+</strong> y elige <strong>Otra cuenta (Google, Facebook, etc.)</strong>.</li>'
                      '<li>Escanea este código QR.</li>'
                      '<li>Escribe abajo el código de 6 dígitos que muestra la app.</li></ol>'
                      f'<div style="background:#fff;display:inline-block;padding:8px">{preparacion["qr"]}</div>'
                      f'<p class="analisis__descripcion">¿No puedes escanear? Escribe esta clave en la app: <code>{esc(preparacion["secreto"])}</code></p>'
                      '<form method="post" action="/cuenta/2fa/confirmar" class="form-columna">'
                      '<label for="codigo-confirmar">Código de la app</label>'
                      '<input id="codigo-confirmar" name="codigo" inputmode="numeric" autocomplete="one-time-code" maxlength="6" required>'
                      '<div><button class="btn" type="submit">Activar</button></div></form>')
    else:
        plazo = (f' Como administración es obligatoria: actívala antes del {suscripciones_fecha(e["mfa_deadline"])}.'
                 if e["role"] == "community_admin" and e["mfa_deadline"] else "")
        partes.append('<p class="analisis__descripcion">Estado: <strong>desactivada</strong>. Al entrar te pediremos, además de la contraseña, '
                      f'un código de tu app autenticadora (Microsoft Authenticator, Google Authenticator u otra).{plazo}</p>'
                      '<form method="post" action="/cuenta/2fa/iniciar"><button class="btn" type="submit">Activar la verificación en 2 pasos</button></form>')
    return _pagina(user, "dospasos", "Verificación en 2 pasos", "Protege tu cuenta con un código de tu teléfono.", "".join(partes), notice)
