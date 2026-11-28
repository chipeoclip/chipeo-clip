# -*- coding: utf-8 -*-
"""
IA LOCAL de ChipeoClip (1.23) — «Ponle IA, no importa lo
que pese» (orden del dueño, 2026-11-28).

Tres piezas, todas GRATIS y corriendo en la computadora
del usuario (con su tarjeta gráfica si la hay), sin
mandar nada a internet salvo la primera descarga de los
modelos:

1. OJOS — ver y SEGUIR personas/caras de verdad.
   Modelo: YuNet (face_detection_yunet_2023mar.onnx,
   233 KB, del zoológico oficial de OpenCV).
   ¿Por qué YuNet y no lo que había? Se probó en la VM
   contra el camino viejo (Haar + tono de piel):
   - YuNet detectó la cara de prueba con score 0.91 en
     ~17 ms por frame (CPU compartida débil), devuelve
     caja + 5 puntos de la cara (ojos, nariz, boca).
   - En un video con la persona moviéndose a velocidad
     constante detectó 8 de 8 muestreos con el centro
     siguiendo el movimiento exacto (±1 px), con
     umbral 0.6.
   - Haar ni siquiera existe ya en el OpenCV 5 actual
     (cv2.CascadeClassifier desapareció del paquete), y
     el tono de piel confunde fondos con caras.
   El seguimiento asocia la cara más cercana a la
   última posición y suaviza: la ventana va DETRÁS de
   la persona, no salta a cualquier borde.

2. OÍDOS — transcripción REAL de lo que se habla.
   Motor: faster-whisper (Whisper de OpenAI convertido
   a CTranslate2), modelo «base» por defecto (~145 MB,
   buen español; «small» si la PC es fuerte, «tiny»
   si es débil). Devuelve segmentos con tiempos y,
   pidiéndolo, las palabras una a una: subtítulos de
   verdad y el texto para el cerebro de momentos.
   En la PC usa la GPU (CUDA) si está disponible;
   si no, CPU con int8.

3. CEREBRO DE MOMENTOS — elegir lo mejor por el
   CONTENIDO, no solo por el ruido: combina el puntaje
   de lo que se DIJO (risas escritas, exclamaciones,
   frases fuertes, preguntas, ritmo de palabras) con
   la energía del audio que ya calculaba el motor
   (65% contenido / 35% energía por defecto).

TODO es opcional y con respaldo: si una pieza no está
instalada o falla, las funciones devuelven None/False
y el programa sigue con el comportamiento de la 1.22.
Nada de este módulo lanza errores hacia afuera.

La MISMA IA en la versión web: la página (index.html)
usa los mismos modelos y servicios — ver el comentario
«IA EN LA WEB» dentro de index.html: detección de
caras con el mismo YuNet (ONNX) vía ONNX Runtime Web
y transcripción con el mismo Whisper; lo que el
navegador puede hacer solo (detector de caras nativo
y reconocimiento de voz) ya va implementado en la
propia página como vía inmediata.
"""

import os
import re
import sys
import json
import math
import shutil
import threading
import subprocess
import urllib.request

# ------------------------------------------------------------------
# Modelos: nombres, direcciones y pesos (para avisar al usuario)
# ------------------------------------------------------------------

_URL_YUNET = ("https://github.com/opencv/opencv_zoo/raw/main/"
              "models/face_detection_yunet/"
              "face_detection_yunet_2023mar.onnx")
_NOMBRE_YUNET = "face_detection_yunet_2023mar.onnx"
PESO_YUNET = 232589  # bytes, verificado al descargar

MODELO_WHISPER_DEFECTO = "base"
PESOS_WHISPER = {
    "tiny": "~75 MB",
    "base": "~145 MB",
    "small": "~466 MB",
    "medium": "~1.5 GB",
}

# Umbral de YuNet: con 0.9 la cara de prueba (score real
# 0.89-0.90 en video comprimido) se perdía; con 0.6 la
# detección fue 8/8 siguiendo el movimiento exacto.
UMBRAL_CARAS = 0.6


def carpeta_modelos():
    """Carpeta donde viven los modelos de IA: junto al
    programa si se puede escribir; si no, en la carpeta
    del usuario (~/ChipeoClip/modelos_ia). Se crea."""
    candidatos = []
    try:
        if getattr(sys, "frozen", False):
            candidatos.append(os.path.dirname(
                os.path.abspath(sys.executable)))
        else:
            candidatos.append(os.path.dirname(
                os.path.abspath(__file__)))
    except Exception:
        pass
    candidatos.append(os.path.join(
        os.path.expanduser("~"), "ChipeoClip", "modelos_ia"))
    for base in candidatos:
        try:
            ruta = os.path.join(base, "modelos_ia")
            os.makedirs(ruta, exist_ok=True)
            prueba = os.path.join(ruta, ".escribe")
            with open(prueba, "w") as f:
                f.write("ok")
            os.remove(prueba)
            return ruta
        except Exception:
            continue
    return candidatos[-1]


def _ruta_yunet():
    return os.path.join(carpeta_modelos(), _NOMBRE_YUNET)


def asegurar_modelo_caras(on_evento=None):
    """Deja el modelo de caras listo en disco. Devuelve
    la ruta o None. Descarga 233 KB la primera vez."""
    ruta = _ruta_yunet()
    try:
        if os.path.isfile(ruta) and \
                os.path.getsize(ruta) >= PESO_YUNET * 0.9:
            return ruta
        if on_evento:
            on_evento("Descargando el modelo de caras "
                      "de la IA (233 KB)...")
        tmp = ruta + ".tmp"
        urllib.request.urlretrieve(_URL_YUNET, tmp)
        if os.path.getsize(tmp) < PESO_YUNET * 0.9:
            os.remove(tmp)
            return None
        os.replace(tmp, ruta)
        return ruta
    except Exception:
        return None


def _hay_cv2():
    try:
        import cv2  # noqa: F401
        return True
    except Exception:
        return False


def _hay_whisper():
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def estado_ia():
    """Qué piezas de la IA están listas en ESTA
    computadora, sin descargar nada. Para mostrarlo en
    el programa y en la web con las mismas palabras."""
    yunet = _ruta_yunet()
    return {
        "ojos": _hay_cv2() and os.path.isfile(yunet),
        "ojos_modelo": os.path.isfile(yunet),
        "ojos_motor": _hay_cv2(),
        "oidos": _hay_whisper(),
        "modelo_whisper": MODELO_WHISPER_DEFECTO,
        "carpeta_modelos": carpeta_modelos(),
    }


# ------------------------------------------------------------------
# 1. OJOS — detección y seguimiento de caras (YuNet)
# ------------------------------------------------------------------

_detector = None
_detector_lock = threading.Lock()


def _obtener_detector():
    """El detector YuNet, creado una sola vez por
    proceso (crearlo en cada frame sería lentísimo)."""
    global _detector
    if _detector is not None:
        return _detector
    with _detector_lock:
        if _detector is not None:
            return _detector
        try:
            import cv2
            ruta = asegurar_modelo_caras()
            if not ruta:
                return None
            _detector = cv2.FaceDetectorYN.create(
                ruta, "", (320, 320), UMBRAL_CARAS, 0.3, 5000)
            return _detector
        except Exception:
            return None


def detectar_caras(frame_bgr):
    """Caras en un frame de OpenCV (BGR). Devuelve
    [(x, y, ancho, alto, score), ...] ordenadas por
    score descendente; [] si no hay o si la IA no está."""
    det = _obtener_detector()
    if det is None or frame_bgr is None:
        return []
    try:
        alto, ancho = frame_bgr.shape[:2]
        det.setInputSize((ancho, alto))
        _, caras = det.detect(frame_bgr)
        if caras is None:
            return []
        salida = []
        for f in caras:
            salida.append((float(f[0]), float(f[1]),
                           float(f[2]), float(f[3]),
                           float(f[-1])))
        salida.sort(key=lambda c: -c[4])
        return salida
    except Exception:
        return []


def centro_cara_en_zona(zona_pil):
    """(cx, cy) del centro de la cara MÁS visible dentro
    de una zona (imagen PIL ya recortada, p. ej. el
    recuadro de la facecam), en coordenadas de la zona;
    None si YuNet no ve una cara clara. Es el reemplazo
    con IA del viejo centro por tono de piel: primero
    manda esto; el tono de piel queda de respaldo."""
    try:
        import numpy as np
        import cv2
        rgb = np.array(zona_pil.convert("RGB"))
        if rgb.size == 0:
            return None
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        caras = detectar_caras(bgr)
        if not caras:
            return None
        x, y, w, h, _s = caras[0]
        return (x + w / 2.0, y + h / 2.0)
    except Exception:
        return None


def detectar_caras_en_imagen(ruta_png):
    """Caras en una imagen guardada en disco:
    [(cx, cy, ancho, alto, score), ...]."""
    try:
        import cv2
        img = cv2.imread(ruta_png)
        if img is None:
            return []
        return [(x + w / 2.0, y + h / 2.0, w, h, s)
                for (x, y, w, h, s) in detectar_caras(img)]
    except Exception:
        return []


class SeguidorPersona:
    """Sigue a UNA persona entre frames: en cada paso se
    queda con la cara más cercana a la última posición
    conocida (si se pierde un paso, mantiene la última;
    nunca salta a otra cara lejana de golpe). Pensado
    para la facecam: la ventana de recorte se mueve
    DETRÁS de la persona con el suavizado del motor."""

    def __init__(self, salto_max_frac=0.35):
        self.ultima = None        # (cx, cy)
        self.ultima_caja = None   # (x, y, w, h)
        self.salto_max_frac = salto_max_frac
        self.perdidos = 0

    def paso(self, frame_bgr):
        """Procesa un frame; devuelve (cx, cy) suavizado
        de la persona seguida o None si nunca se la vio."""
        caras = detectar_caras(frame_bgr)
        if not caras:
            self.perdidos += 1
            return self.ultima
        centros = [(x + w / 2.0, y + h / 2.0, x, y, w, h)
                   for (x, y, w, h, _s) in caras]
        if self.ultima is None:
            elegido = centros[0]
        else:
            ux, uy = self.ultima
            elegido = min(
                centros,
                key=lambda c: (c[0] - ux) ** 2 + (c[1] - uy) ** 2)
            # Movimiento suavizado SIN quedarse atrás: si
            # el objetivo está cerca, se va exacto a él; si
            # está lejos (la persona se movió rápido), se
            # cierra el 65% de la distancia en este paso —
            # la ventana se desliza detrás de la persona,
            # sin brincos y sin perderla de vista. (Con un
            # tope fijo chico, probado en la VM, el seguidor
            # se atrasaba más cada segundo.)
            lado = max(8.0, self.salto_max_frac *
                       max(1.0, min(elegido[4], elegido[5])))

            def _acercar(actual, objetivo):
                d = objetivo - actual
                if abs(d) <= lado:
                    return objetivo
                return actual + math.copysign(
                    max(lado, 0.65 * abs(d)), d)

            elegido = (_acercar(ux, elegido[0]),
                       _acercar(uy, elegido[1]),
                       elegido[2], elegido[3],
                       elegido[4], elegido[5])
        self.ultima = (elegido[0], elegido[1])
        self.ultima_caja = (elegido[2], elegido[3],
                            elegido[4], elegido[5])
        self.perdidos = 0
        return self.ultima

    def reiniciar(self):
        self.ultima = None
        self.ultima_caja = None
        self.perdidos = 0


# ------------------------------------------------------------------
# 2. OÍDOS — transcripción real con Whisper local
# ------------------------------------------------------------------

_modelo_whisper = None
_modelo_whisper_nombre = None
_modelo_lock = threading.Lock()


def _ffmpeg():
    """El ffmpeg que usa el programa (el del motor, si
    se puede importar sin círculo; si no, el del PATH)."""
    try:
        import clip_engine
        return clip_engine.FFMPEG
    except Exception:
        return shutil.which("ffmpeg") or "ffmpeg"


def _obtener_modelo_whisper(nombre):
    """El modelo de Whisper, cargado una sola vez.
    GPU (CUDA float16) si la computadora la tiene;
    si no, CPU int8. La primera vez descarga el modelo
    (~145 MB el «base») a la caché del usuario."""
    global _modelo_whisper, _modelo_whisper_nombre
    if _modelo_whisper is not None and \
            _modelo_whisper_nombre == nombre:
        return _modelo_whisper
    with _modelo_lock:
        if _modelo_whisper is not None and \
                _modelo_whisper_nombre == nombre:
            return _modelo_whisper
        try:
            from faster_whisper import WhisperModel
            device, compute = "cpu", "int8"
            try:
                import ctranslate2
                if ctranslate2.get_cuda_device_count() > 0:
                    device, compute = "cuda", "float16"
            except Exception:
                pass
            _modelo_whisper = WhisperModel(
                nombre, device=device, compute_type=compute)
            _modelo_whisper_nombre = nombre
            return _modelo_whisper
        except Exception:
            return None


def _ruta_cache_transcripcion(ruta_media):
    try:
        st = os.stat(ruta_media)
        clave = f"{ruta_media}|{st.st_size}|{int(st.st_mtime)}"
        import hashlib
        h = hashlib.sha256(clave.encode()).hexdigest()[:16]
        return os.path.join(carpeta_modelos(),
                            f"transcripcion_{h}.json")
    except Exception:
        return None


def transcribir(ruta_media, idioma="es", modelo=None,
                con_palabras=False, on_evento=None):
    """Transcribe lo que se habla en un video o audio.

    Devuelve un dict:
      {"ok": True, "segmentos": [{"inicio", "fin",
       "texto"}, ...], "palabras": [{"inicio", "fin",
       "palabra"}, ...] (solo si con_palabras),
       "idioma": "es"}
    o {"ok": False, "error": "..."} si la IA no está o
    algo falla. La transcripción queda guardada en
    caché: repetir el mismo archivo no cuesta otra vez.
    """
    nombre = modelo or MODELO_WHISPER_DEFECTO
    cache = _ruta_cache_transcripcion(ruta_media)
    if cache and os.path.isfile(cache):
        try:
            with open(cache, "r", encoding="utf-8") as f:
                datos = json.load(f)
            if datos.get("ok") and \
                    datos.get("modelo") == nombre and \
                    (datos.get("palabras") or not con_palabras):
                return datos
        except Exception:
            pass
    if not _hay_whisper():
        return {"ok": False,
                "error": "La transcripción con IA no está "
                         "instalada en esta computadora."}
    tmp_wav = None
    try:
        if on_evento:
            on_evento("Escuchando el audio con la IA "
                      "(Whisper)...")
        import tempfile
        fd, tmp_wav = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        r = subprocess.run(
            [_ffmpeg(), "-y", "-v", "error", "-i", ruta_media,
             "-vn", "-ac", "1", "-ar", "16000", tmp_wav],
            capture_output=True, text=True)
        if r.returncode != 0 or \
                not os.path.isfile(tmp_wav) or \
                os.path.getsize(tmp_wav) < 1000:
            return {"ok": False,
                    "error": "No se pudo sacar el audio "
                             "para transcribir."}
        m = _obtener_modelo_whisper(nombre)
        if m is None:
            return {"ok": False,
                    "error": "No se pudo cargar el modelo "
                             "de voz de la IA."}
        # El audio se pasa como ARREGLO (leído con la
        # librería estándar), no como archivo: así la
        # transcripción no depende de PyAV, cuya versión
        # instalada puede no aceptar los argumentos que
        # faster-whisper le pasa (visto en la VM:
        # «open() got an unexpected keyword argument
        # 'metadata_errors'» y la transcripción moría).
        entrada = tmp_wav
        try:
            import wave
            import numpy as np
            with wave.open(tmp_wav, "rb") as w:
                if w.getframerate() == 16000 and \
                        w.getnchannels() == 1 and \
                        w.getsampwidth() == 2:
                    crudo = w.readframes(w.getnframes())
                    entrada = (np.frombuffer(
                        crudo, dtype=np.int16
                    ).astype(np.float32) / 32768.0)
        except Exception:
            entrada = tmp_wav
        segs, info = m.transcribe(
            entrada, language=idioma, beam_size=1,
            word_timestamps=bool(con_palabras),
            vad_filter=True)
        segmentos = []
        palabras = []
        for s in segs:
            segmentos.append({
                "inicio": float(s.start),
                "fin": float(s.end),
                "texto": (s.text or "").strip(),
            })
            if con_palabras and getattr(s, "words", None):
                for p in s.words:
                    palabras.append({
                        "inicio": float(p.start),
                        "fin": float(p.end),
                        "palabra": p.word.strip(),
                    })
        datos = {"ok": True, "segmentos": segmentos,
                 "palabras": palabras,
                 "idioma": getattr(info, "language", idioma),
                 "modelo": nombre}
        if cache:
            try:
                with open(cache, "w", encoding="utf-8") as f:
                    json.dump(datos, f, ensure_ascii=False)
            except Exception:
                pass
        return datos
    except Exception as e:
        return {"ok": False, "error": f"Transcripción: {e}"}
    finally:
        if tmp_wav:
            try:
                os.remove(tmp_wav)
            except OSError:
                pass


def _srt_tiempo(segundos):
    segundos = max(0.0, float(segundos))
    h = int(segundos // 3600)
    m = int((segundos % 3600) // 60)
    s = int(segundos % 60)
    ms = int(round((segundos - int(segundos)) * 1000))
    if ms == 1000:
        s += 1
        ms = 0
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def guardar_srt(segmentos, ruta_srt):
    """Guarda los segmentos como subtítulos .srt: los
    subtítulos DE VERDAD (lo que se dijo, con sus
    tiempos), no textos inventados. True si se pudo."""
    try:
        with open(ruta_srt, "w", encoding="utf-8") as f:
            for i, s in enumerate(segmentos, 1):
                texto = (s.get("texto") or "").strip()
                if not texto:
                    continue
                f.write(f"{i}\n"
                        f"{_srt_tiempo(s['inicio'])} --> "
                        f"{_srt_tiempo(s['fin'])}\n"
                        f"{texto}\n\n")
        return os.path.isfile(ruta_srt) and \
            os.path.getsize(ruta_srt) > 0
    except Exception:
        return False


# ------------------------------------------------------------------
# 3. CEREBRO DE MOMENTOS — contenido + energía
# ------------------------------------------------------------------

# Lo que delata un momento bueno en lo que se DICE
# (español de transmisiones y podcasts):
_RISAS = ("jaja", "jeje", "jiji", "ja ja", "je je",
          "ji ji", "risa", "carcajada",
          "muero de la risa", "no aguanto")
_FUERZA = ("increíble", "increible", "no puede ser",
           "impresionante", "histórico", "historico",
           "brutal", "tremendo", "una locura", "locura",
           "ganamos", "ganó", "gol", "campeón", "campeon",
           "victoria", "récord", "record", "viral",
           "polémica", "polemica", "escándalo",
           "escandalo", "pelea", "discusión", "discusion",
           "mentira", "verdad", "confieso", "secreto",
           "nunca antes", "primera vez", "atención",
           "atencion", "escuchen", "miren esto")
_EMOCION = ("amor", "odio", "llorar", "llorando",
            "feliz", "triste", "miedo", "orgullo",
            "vergüenza", "verguenza", "perdón", "perdon",
            "gracias a dios", "dios mío", "dios mio")


def puntaje_texto(texto):
    """Qué tan «momento» suena un texto, de 0 a ~1+:
    risas escritas, exclamaciones, preguntas, frases
    fuertes y emoción. Sin red ni modelos: reglas
    claras sobre la transcripción real."""
    if not texto:
        return 0.0
    t = " " + texto.lower() + " "
    p = 0.0
    for palabra in _RISAS:
        if palabra in t:
            p += 0.30
    for palabra in _FUERZA:
        if palabra in t:
            p += 0.18
    for palabra in _EMOCION:
        if palabra in t:
            p += 0.12
    p += 0.10 * min(3, texto.count("!") + texto.count("¡"))
    p += 0.06 * min(2, texto.count("?") + texto.count("¿"))
    # Gritos en mayúsculas sostenidas (en vivo se nota):
    mayus = sum(1 for c in texto if c.isupper())
    letras = sum(1 for c in texto if c.isalpha())
    if letras >= 12 and mayus / max(1, letras) > 0.6:
        p += 0.15
    return p


def _normalizar(valores):
    if not valores:
        return []
    mx = max(valores)
    if mx <= 0:
        return [0.0 for _ in valores]
    return [v / mx for v in valores]


def puntuar_momentos(segmentos, energia=None,
                     duracion_total=0.0, ventana=30.0,
                     peso_contenido=0.65):
    """Rankea los inicios de clip combinando CONTENIDO
    (lo que se dijo, de la transcripción) y ENERGÍA
    (el volumen por segundo que ya calcula el motor).

    segmentos: [{"inicio","fin","texto"}]
    energia: [float por segundo] o None.
    Devuelve [(inicio, puntaje, motivo), ...] de mayor
    a menor; motivo explica en español por qué ese
    tramo manda («se ríen y gritan», «frase fuerte»…).
    """
    if not segmentos:
        return []
    if duracion_total <= 0:
        duracion_total = max(
            (s.get("fin", 0.0) for s in segmentos),
            default=0.0)
    if duracion_total <= 0:
        return []
    paso = max(1.0, ventana / 6.0)
    inicios = []
    t = 0.0
    while t <= max(0.0, duracion_total - 1.0):
        inicios.append(t)
        t += paso
    if not inicios:
        inicios = [0.0]
    brutos = []
    motivos = []
    for ini in inicios:
        fin = ini + ventana
        texto = " ".join(
            (s.get("texto") or "")
            for s in segmentos
            if s.get("inicio", 0) < fin
            and s.get("fin", 0) > ini)
        pc = puntaje_texto(texto)
        # Ritmo: muchas palabras en la ventana = momento
        # vivo (discusión, narración emocionada).
        palabras = len(texto.split())
        ritmo = min(1.0, palabras / max(1.0, ventana * 2.2))
        brutos.append(pc + 0.25 * ritmo)
        if any(p in (" " + texto.lower() + " ")
               for p in _RISAS):
            motivos.append("se ríen o hay carcajadas")
        elif pc >= 0.3:
            motivos.append("frase fuerte o emocionante")
        elif ritmo > 0.7:
            motivos.append("conversación muy viva")
        else:
            motivos.append("contenido tranquilo")
    cont = _normalizar(brutos)
    if energia:
        ener = []
        for ini in inicios:
            a = int(ini)
            b = min(len(energia), int(ini + ventana))
            tramo = energia[a:b] if b > a else [0.0]
            # Media + peso a los picos, como el motor 1.21.
            ener.append(sum(tramo) / len(tramo)
                        + 0.75 * sum(sorted(tramo)[-3:]))
        ener = _normalizar(ener)
    else:
        ener = [0.0] * len(inicios)
        peso_contenido = 1.0
    salida = []
    for i, ini in enumerate(inicios):
        total = (peso_contenido * cont[i]
                 + (1 - peso_contenido) * ener[i])
        motivo = motivos[i]
        if energia and ener[i] > 0.85 and cont[i] < 0.4:
            motivo = "pico de audio (gritos o ruido fuerte)"
        salida.append((float(ini), float(total), motivo))
    salida.sort(key=lambda x: -x[1])
    return salida


def mejor_inicio_ia(ruta_media, clip_seconds,
                    energia=None, duracion_total=0.0,
                    on_evento=None):
    """El mejor inicio de clip según la IA: transcribe
    y rankea por contenido (+energía si se la pasan).
    Devuelve (inicio, motivo) o None si la IA no pudo
    (el motor sigue con su método de siempre)."""
    try:
        datos = transcribir(ruta_media, on_evento=on_evento)
        if not datos.get("ok") or not datos.get("segmentos"):
            return None
        ranking = puntuar_momentos(
            datos["segmentos"], energia=energia,
            duracion_total=duracion_total,
            ventana=float(clip_seconds))
        if not ranking:
            return None
        inicio, _p, motivo = ranking[0]
        # El clip debe caber entero en el video:
        if duracion_total > clip_seconds:
            inicio = min(inicio,
                         duracion_total - clip_seconds)
        return (max(0.0, float(inicio)), motivo)
    except Exception:
        return None


if __name__ == "__main__":
    # Autoprueba rápida: qué IA hay en esta computadora.
    print(estado_ia())
