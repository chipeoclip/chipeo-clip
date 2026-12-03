# -*- coding: utf-8 -*-
"""
vc360_engine — Motor del panel «Nuevo live · Clips con IA».

Es el motor que corre EN LA COMPUTADORA del usuario (igual que
la herramienta del video de referencia, que también corre en
local: en el video se ve 127.0.0.1). Recibe un LINK por su
mini-servidor (127.0.0.1:8777), baja el video con yt-dlp, lo
analiza por ciclos (energía del audio) y corta los clips con
ffmpeg en el formato elegido (vertical 9:16 con zoom u
horizontal 16:9). La página (el panel vc360 de index.html)
habla con este motor cuando está disponible; sin motor, la
página analiza archivos ella misma y los links quedan
anotados, como el resto de trabajos de la página.

Sin dependencias nuevas: yt-dlp y ffmpeg se buscan igual que
en clip_engine (rutas del programa o del sistema).
"""
import array
import json
import math
import os
import shutil
import subprocess
import threading
import time
import urllib.parse
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PUERTO = 8777
_BASE = os.path.join(os.path.expanduser("~"), "ChipeoClip", "vc360")
_lock = threading.Lock()
_job = None  # dict del trabajo actual (o el último terminado)
_servidor = None


# ------------------------------------------------------------------
# Herramientas (ffmpeg / yt-dlp / ffprobe)
# ------------------------------------------------------------------
def _bin(nombre):
    try:
        import clip_engine
        r = clip_engine._ruta_bin(nombre)
        if r:
            return r
    except Exception:
        pass
    w = shutil.which(nombre)
    if w:
        return w
    # Ruta de desarrollo (esta máquina), inocua en producción.
    dev = os.path.expanduser(
        "~/workspace/ia_lab/venv/bin/" + nombre)
    return dev if os.path.exists(dev) else nombre


def _run(cmd, timeout=3600):
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    return subprocess.run(cmd, capture_output=True, text=True,
                          timeout=timeout, **kw)


def _duracion(ruta):
    try:
        p = _run([_bin("ffprobe"), "-v", "error", "-show_entries",
                  "format=duration", "-of", "csv=p=0", ruta],
                 timeout=120)
        return float((p.stdout or "0").strip() or 0)
    except Exception:
        return 0.0


def _fmt(s):
    s = max(0, int(s))
    m, ss = divmod(s, 60)
    h, m = divmod(m, 60)
    if h:
        return "%d:%02d:%02d" % (h, m, ss)
    return "%d:%02d" % (m, ss)


# ------------------------------------------------------------------
# Análisis: energía del audio por segundo
# ------------------------------------------------------------------
def _energia_por_segundo(video, carpeta):
    wav = os.path.join(carpeta, "audio.wav")
    _run([_bin("ffmpeg"), "-v", "error", "-y", "-i", video,
          "-vn", "-ac", "1", "-ar", "8000", wav], timeout=3600)
    energia = []
    with wave.open(wav, "rb") as w:
        sr = w.getframerate()
        resto = array.array("h")
        while True:
            frames = w.readframes(sr)  # 1 segundo
            if not frames:
                break
            a = array.array("h")
            a.frombytes(frames)
            if not len(a):
                break
            suma = 0.0
            for v in a:
                suma += (v / 32768.0) ** 2
            energia.append(math.sqrt(suma / len(a)))
    try:
        os.remove(wav)
    except OSError:
        pass
    return energia


def _elegir_clips(energia, w0, w1, por_ciclo, dur_min, dur_max,
                  dur_total):
    tramo = energia[w0:min(w1, len(energia))]
    if not tramo:
        return []
    media = sum(tramo) / len(tramo)
    umbral = max(media * 1.7, 0.03)
    picos = [(w0 + i, e) for i, e in enumerate(tramo) if e >= umbral]
    picos.sort(key=lambda x: -x[1])
    elegidos = []
    for sec, e in picos:
        if len(elegidos) >= por_ciclo:
            break
        if all(abs(sec - s0) >= dur_min for s0, _ in elegidos):
            elegidos.append((sec, e))
    clips = []
    for sec, e in sorted(elegidos):
        inicio = max(w0, sec - 2)
        fin = min(dur_total, inicio + dur_max)
        if fin - inicio < dur_min:
            fin = min(dur_total, inicio + dur_min)
        if fin - inicio < 3:
            continue
        punt = max(40, min(99, int(55 + (e / max(umbral, 1e-4) - 1)
                                   * 30 + e * 40)))
        clips.append({"inicio": round(inicio, 2),
                      "fin": round(fin, 2), "punt": punt})
    return clips


def _cortar(video, inicio, fin, salida, formato):
    if formato == "horizontal":
        vf = ("scale=1920:1080:force_original_aspect_ratio=increase,"
              "crop=1920:1080")
    else:  # vertical 9:16 con zoom (recorte central que llena)
        vf = "crop=ih*9/16:ih,scale=1080:1920"
    p = _run([_bin("ffmpeg"), "-v", "error", "-y",
              "-ss", str(inicio), "-i", video, "-t",
              str(round(fin - inicio, 2)), "-vf", vf,
              "-c:v", "libx264", "-preset", "veryfast",
              "-c:a", "aac", "-b:a", "128k", salida],
             timeout=1800)
    return p.returncode == 0 and os.path.exists(salida)


def _miniatura(video, segundo, salida):
    p = _run([_bin("ffmpeg"), "-v", "error", "-y",
              "-ss", str(segundo), "-i", video,
              "-frames:v", "1", "-vf", "scale=320:-1", salida],
             timeout=300)
    return p.returncode == 0 and os.path.exists(salida)


# ------------------------------------------------------------------
# El trabajo (hilo)
# ------------------------------------------------------------------
def _trabajar(job):
    cfg = job["cfg"]
    carpeta = job["carpeta"]
    os.makedirs(carpeta, exist_ok=True)
    try:
        job["fase"] = "descargando"
        video = os.path.join(carpeta, "fuente.mp4")
        p = _run([_bin("yt-dlp"), "--no-check-certificate",
                  "-f", "best[height<=720]/best", "--merge-output-format",
                  "mp4", "-o", video, job["url"]], timeout=7200)
        if not os.path.exists(video):
            # yt-dlp pudo dejar otro contenedor/extensión.
            cands = [f for f in os.listdir(carpeta)
                     if f.startswith("fuente.")]
            if cands:
                video = os.path.join(carpeta, cands[0])
            else:
                raise RuntimeError(
                    "No pude bajar el video: "
                    + ((p.stderr or "")[-300:] or "sin detalle"))
        dur_total = _duracion(video)
        if dur_total <= 0:
            raise RuntimeError("El video bajó pero no se pudo leer.")
        job["duracion"] = dur_total

        job["fase"] = "analizando"
        energia = _energia_por_segundo(video, carpeta)
        intervalo = max(1, int(cfg.get("intervalo", 5))) * 60
        por_ciclo = max(1, int(cfg.get("clips", 3)))
        dur_min = max(3, int(cfg.get("durmin", 25)))
        dur_max = max(dur_min, int(cfg.get("durmax", 50)))
        formato = cfg.get("formato", "vertical")
        categoria = cfg.get("categoria", "general")

        job["fase"] = "cortando"
        n_ciclos = int(math.ceil(dur_total / intervalo))
        for ci in range(n_ciclos):
            w0, w1 = ci * intervalo, min(dur_total, (ci + 1) * intervalo)
            for c in _elegir_clips(energia, int(w0), int(w1),
                                   por_ciclo, dur_min, dur_max,
                                   dur_total):
                job["seq"] += 1
                nombre = "clip_%03d.mp4" % job["seq"]
                salida = os.path.join(carpeta, nombre)
                if not _cortar(video, c["inicio"], c["fin"],
                               salida, formato):
                    continue
                thumb = "clip_%03d.jpg" % job["seq"]
                _miniatura(video, c["inicio"] + 1,
                           os.path.join(carpeta, thumb))
                job["clips"].append({
                    "id": job["seq"],
                    "titulo": "Momento fuerte · " + _fmt(c["inicio"]),
                    "inicio": c["inicio"], "fin": c["fin"],
                    "dur": round(c["fin"] - c["inicio"], 1),
                    "rango": _fmt(c["inicio"]) + "–" + _fmt(c["fin"]),
                    "punt": c["punt"], "categoria": categoria,
                    "estado": "Automático",
                    "archivo": nombre, "thumb": thumb,
                    "ciclo": ci + 1,
                })
            job["tiempo_procesado"] = w1
            job["contenido_capturado"] = w1
            job["ciclos"] = ci + 1
        job["fase"] = "listo"
    except Exception as e:  # el error se reporta, no se esconde
        job["fase"] = "error"
        job["error"] = str(e)[:400]


def _estado_publico():
    if _job is None:
        return {"activo": False, "fase": "sin-trabajo", "clips": 0,
                "tiempo_procesado": 0, "contenido_capturado": 0,
                "ciclos": 0}
    return {
        "activo": _job["fase"] in ("descargando", "analizando",
                                   "cortando"),
        "fase": _job["fase"],
        "error": _job.get("error", ""),
        "url": _job.get("url", ""),
        "duracion": _job.get("duracion", 0),
        "tiempo_procesado": _job.get("tiempo_procesado", 0),
        "contenido_capturado": _job.get("contenido_capturado", 0),
        "ciclos": _job.get("ciclos", 0),
        "clips": len(_job.get("clips", [])),
    }


# ------------------------------------------------------------------
# Mini-servidor local (127.0.0.1:8777) con CORS para la página
# ------------------------------------------------------------------
class _H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods",
                         "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers",
                         "Content-Type")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def _json(self, obj, code=200):
        cuerpo = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self._cors()
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        ruta = urllib.parse.urlparse(self.path).path
        if ruta == "/vc360/estado":
            self._json(_estado_publico())
            return
        if ruta == "/vc360/clips":
            self._json({"clips": (_job or {}).get("clips", [])})
            return
        if ruta.startswith("/vc360/media/"):
            nombre = os.path.basename(
                urllib.parse.unquote(ruta[len("/vc360/media/"):]))
            if _job is None:
                self.send_error(404)
                return
            archivo = os.path.join(_job["carpeta"], nombre)
            if not os.path.isfile(archivo):
                self.send_error(404)
                return
            tipo = ("video/mp4" if nombre.endswith(".mp4")
                    else "image/jpeg")
            with open(archivo, "rb") as f:
                cuerpo = f.read()
            self.send_response(200)
            self.send_header("Content-Type", tipo)
            self._cors()
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)
            return
        self.send_error(404)

    def do_POST(self):
        global _job
        ruta = urllib.parse.urlparse(self.path).path
        if ruta != "/vc360/start":
            self.send_error(404)
            return
        try:
            largo = int(self.headers.get("Content-Length") or 0)
            datos = json.loads(self.rfile.read(largo) or b"{}")
        except Exception:
            datos = {}
        url = (datos.get("url") or "").strip()
        if not url:
            self._json({"ok": False, "error": "Falta el enlace."})
            return
        with _lock:
            if _job is not None and _job["fase"] in (
                    "descargando", "analizando", "cortando"):
                self._json({"ok": False,
                            "error": "Ya hay un proceso corriendo."})
                return
            carpeta = os.path.join(
                _BASE, time.strftime("trabajo-%Y%m%d-%H%M%S"))
            _job = {"url": url, "cfg": datos.get("cfg") or {},
                    "carpeta": carpeta, "fase": "descargando",
                    "clips": [], "seq": 0, "ciclos": 0,
                    "tiempo_procesado": 0,
                    "contenido_capturado": 0, "error": ""}
            threading.Thread(target=_trabajar, args=(_job,),
                             daemon=True).start()
        self._json({"ok": True})


def iniciar():
    """Arranca el mini-servidor si no está corriendo. Nunca lanza."""
    global _servidor
    if _servidor is not None:
        return True
    try:
        os.makedirs(_BASE, exist_ok=True)
        _servidor = ThreadingHTTPServer(("127.0.0.1", PUERTO), _H)
        threading.Thread(target=_servidor.serve_forever,
                         daemon=True).start()
        return True
    except Exception:
        _servidor = None
        return False


if __name__ == "__main__":
    iniciar()
    print("vc360_engine escuchando en 127.0.0.1:%d" % PUERTO)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
