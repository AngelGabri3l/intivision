"""
Ajuste del nivel de un evento por contexto humano, antes de guardarlo y avisar.

  • Modos operativos (modos.py): Vacaciones sube a ALTO toda persona en las cámaras privadas de esa vivienda; Visita y Evento
    quitan las señales de grupo y cercanía; Mantenimiento deja las zonas comunes en BAJO.
  • Reglas de atenuación aprobadas (aprendizaje.py, si existe): restan señales de contexto en una cámara y franja horaria.

Reglas que nunca se rompen:
  • Las posturas (caída, manos arriba, trepar) y las armas NO se rebajan: si el evento trae una, ningún ajuste lo baja.
  • El evento siempre se guarda con su foto; se anota el nivel original y qué lo ajustó.
"""
from __future__ import annotations

import os

NUNCA = ("climbing", "fallen", "hands_up", "weapon")                          # jamás se rebajan
QUITA_VISITA = ("group", "proximity")                                         # lo que Visita y Evento dejan de contar
_PESOS_POR_DEFECTO = {"person_present": 1, "in_restricted_zone": 3, "sensitive_hour": 2, "loitering": 2, "group": 2,
                      "proximity": 1, "climbing": 3, "fallen": 3, "hands_up": 3, "vehicle_stopped": 2}
_ORDEN = {"BAJO": 0, "MEDIO": 1, "ALTO": 2}


def _config():
    """Pesos y umbrales del mismo config.yaml que usa el motor (si no se puede leer, los valores por defecto del proyecto)."""
    pesos, medio, alto = dict(_PESOS_POR_DEFECTO), 3, 6
    try:
        import yaml
        ruta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.yaml")
        with open(ruta, encoding="utf-8") as f:
            sc = (yaml.safe_load(f) or {}).get("scoring") or {}
        pesos.update({k: int(v) for k, v in (sc.get("weights") or {}).items() if isinstance(v, (int, float))})
        medio = int((sc.get("thresholds") or {}).get("medium", medio))
        alto = int((sc.get("thresholds") or {}).get("high", alto))
    except Exception:                                    # noqa: BLE001 - sin config se usan los valores del proyecto
        pass
    return pesos, medio, alto


PESOS, UMBRAL_MEDIO, UMBRAL_ALTO = _config()


def nivel_de(puntaje: int) -> str:
    return "ALTO" if puntaje >= UMBRAL_ALTO else "MEDIO" if puntaje >= UMBRAL_MEDIO else "BAJO"


def _menor(a, b):
    return a if _ORDEN.get(a, 0) <= _ORDEN.get(b, 0) else b


def _modo_activo(cur, cam):
    if cam["kind"] == "private" and cam["user_id"]:
        cur.execute("""SELECT id, mode FROM operating_modes WHERE scope = 'vivienda' AND owner_id = %s AND canceled_at IS NULL
                       AND now() >= starts_at AND now() < ends_at ORDER BY created_at DESC LIMIT 1""", (cam["user_id"],))
    else:
        cur.execute("""SELECT id, mode FROM operating_modes WHERE scope = 'comunidad' AND community_id = %s AND canceled_at IS NULL
                       AND now() >= starts_at AND now() < ends_at ORDER BY created_at DESC LIMIT 1""", (cam["community_id"],))
    return cur.fetchone()


def aplicar(cur, camera_id, codigos, nivel, puntaje, personas=0):
    """
    Devuelve {"level", "score", "original", "por"} si algo cambia el nivel o el puntaje; None si queda igual.
    `codigos`: las señales del evento (person_present, group...).
    """
    if not camera_id or nivel not in _ORDEN:
        return None
    cur.execute("SELECT kind, user_id, community_id FROM cameras WHERE id = %s", (camera_id,))
    cam = cur.fetchone()
    if cam is None:
        return None
    codigos = set(codigos or ())
    nuevo_nivel, nuevo_puntaje, por = nivel, int(puntaje or 0), []
    tiene_grave = bool(codigos & set(NUNCA))

    # 1) reglas de atenuación aprobadas (aprendizaje por falsas alarmas)
    try:
        from backend import aprendizaje
        regla = aprendizaje.regla_para(cur, camera_id)
    except ImportError:
        regla = None
    if regla and not tiene_grave:
        quitar = [c for c in regla["signals"] if c in codigos and c not in NUNCA]
        if quitar:
            nuevo_puntaje = max(0, nuevo_puntaje - sum(PESOS.get(c, 0) for c in quitar))
            nuevo_nivel = _menor(nuevo_nivel, nivel_de(nuevo_puntaje))
            por.append(f"regla #{regla['id']}")

    # 2) modo operativo vigente
    modo = _modo_activo(cur, cam)
    if modo:
        m = modo["mode"]
        if m == "vacaciones" and (personas > 0 or "person_present" in codigos):
            if _ORDEN[nuevo_nivel] < _ORDEN["ALTO"]:
                nuevo_nivel, nuevo_puntaje = "ALTO", max(nuevo_puntaje, UMBRAL_ALTO)
            por.append("modo vacaciones")
        elif m in ("visita", "evento") and not tiene_grave:
            quitar = [c for c in QUITA_VISITA if c in codigos]
            if quitar:
                nuevo_puntaje = max(0, nuevo_puntaje - sum(PESOS.get(c, 0) for c in quitar))
                nuevo_nivel = _menor(nuevo_nivel, nivel_de(nuevo_puntaje))
                por.append(f"modo {m}")
        elif m == "mantenimiento" and not tiene_grave:
            nuevo_nivel = "BAJO"
            por.append("modo mantenimiento")

    if nuevo_nivel == nivel and nuevo_puntaje == int(puntaje or 0):
        return None
    return {"level": nuevo_nivel, "score": nuevo_puntaje, "original": nivel, "por": ", ".join(por)[:80]}
