"""
Vehículo detenido: una señal de contexto SIN leer placas ni identificar a nadie.

  • El detector usa las clases de vehículos del modelo general YOLO11 (auto, moto, bus, camión) y corre cada pocos cuadros.
  • El vigía sigue cada vehículo por su posición en la imagen. La señal se da UNA vez por parada cuando un vehículo que LLEGÓ
    (apareció después de los primeros `calentamiento_s`, o se lo vio moverse) se queda quieto entre `detenido_s` (2 min) y `max_s`
    (20 min). Los autos que ya estaban cuando empezó el análisis nunca la disparan, y uno que lleva más de 20 minutos quieto se
    considera estacionado. Con pocas imágenes por segundo un auto puede «saltar» entre detecciones: por eso cuenta su aparición.
  • No guarda placas, colores, ni historial entre días: el vigía olvida todo vehículo que deja de verse 60 segundos.

Está APAGADO por defecto (agent.yaml → vehiculos.enabled: false): primero hay que medirlo con clips reales de la cámara.
"""
from __future__ import annotations

import math

CLASES = {2: "auto", 3: "moto", 5: "bus", 7: "camión"}


class DetectorVehiculos:
    def __init__(self, modelo: str = "yolo11n.pt", conf: float = 0.45, device=None):
        from ultralytics import YOLO                       # import diferido: solo si la función está encendida
        self.model, self.conf, self.device = YOLO(modelo), conf, device

    def detectar(self, cuadro) -> list[dict]:
        salida = []
        for r in self.model.predict(cuadro, conf=self.conf, classes=list(CLASES), verbose=False, device=self.device):
            for caja in r.boxes:
                x1, y1, x2, y2 = (int(v) for v in caja.xyxy[0].tolist())
                salida.append({"bbox": (x1, y1, x2, y2), "tipo": CLASES.get(int(caja.cls[0]), "vehículo")})
        return salida


def _iou(a, b) -> float:
    ix1, iy1, ix2, iy2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


class _Pista:
    def __init__(self, bbox, tipo, ahora, llego):
        self.bbox, self.tipo, self.visto = bbox, tipo, ahora
        self.ancla = self._centro(bbox)
        self.quieto_desde = ahora
        self.se_movio = llego                               # llegó después del calentamiento: cuenta como que se movió
        self.avisado = False

    @staticmethod
    def _centro(b):
        return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


class VigiaVehiculos:
    def __init__(self, detenido_s: float = 120, max_s: float = 1200, mov_rel: float = 0.25, iou_min: float = 0.3, olvido_s: float = 60,
                 calentamiento_s: float = 30):
        self.detenido_s, self.max_s, self.mov_rel, self.iou_min, self.olvido_s = detenido_s, max_s, mov_rel, iou_min, olvido_s
        self.calentamiento_s = calentamiento_s
        self.inicio = None                                  # primera actualización: lo que ya estaba entonces, estaba estacionado
        self.pistas: list[_Pista] = []

    def actualizar(self, detecciones, ahora: float):
        """Devuelve {"tipo", "segundos", "bbox"} la primera vez que un vehículo que llegó se queda detenido; si no, None."""
        if self.inicio is None:
            self.inicio = ahora
        libres = list(self.pistas)
        for d in detecciones or []:
            b = tuple(d["bbox"])
            mejor = max(libres, key=lambda p: _iou(p.bbox, b), default=None)
            if mejor is None or _iou(mejor.bbox, b) < self.iou_min:
                self.pistas.append(_Pista(b, d.get("tipo", "vehículo"), ahora, llego=ahora - self.inicio > self.calentamiento_s))
                continue
            libres.remove(mejor)
            cx, cy = _Pista._centro(b)
            alto = max(1, b[3] - b[1])
            if math.hypot(cx - mejor.ancla[0], cy - mejor.ancla[1]) > self.mov_rel * alto:
                mejor.se_movio, mejor.ancla, mejor.quieto_desde, mejor.avisado = True, (cx, cy), ahora, False
            mejor.bbox, mejor.visto = b, ahora
        self.pistas = [p for p in self.pistas if ahora - p.visto <= self.olvido_s]
        for p in self.pistas:
            quieto = ahora - p.quieto_desde
            if p.se_movio and not p.avisado and self.detenido_s <= quieto <= self.max_s:
                p.avisado = True
                return {"tipo": p.tipo, "segundos": int(quieto), "bbox": p.bbox}
        return None
