# ============================================================
#  ChipeoClip · MOTOR EN LA NUBE (GitHub Actions)
#  ----------------------------------------------------------
#  Este script corre en los servidores de GitHub (gratis para
#  repos publicos), NO en la computadora de nadie. La pagina le
#  manda el link y los ajustes; el baja el video con yt-dlp,
#  analiza la energia del audio por ciclos (igual que el panel
#  «Nuevo live · Clips con IA»), corta los mejores momentos y
#  deja los clips + un resultado.json que la pagina lee para
#  enseñarlos en la galeria, listos para bajar.
#
#  Uso: python3 motor_nube.py <url> <cfg.json> <carpeta-salida>
# ============================================================
import json
import math
import os
import struct
import subprocess
import sys
import wave

# --- v21: audio sin mover + subtitulos letra por letra ---
# Audio: NO se mueve. El usuario comprobo que adelantar la voz
# (0.2 s y tambien 0.1 s) la despega de la boca: la voz queda
# adelante. Orden suya: bajar el video con el audio pegado y
# no moverlo. Con 0, la cadena de corte no aplica atrim y el
# audio sale intacto, tal cual viene con el video.
AUDIO_ADELANTO_S = 0
# Brutos: tope de disco para los tramos de 10 min guardados.
BRUTOS_MAX_GB = 150
# Marca de agua (imagen DEL USUARIO, nunca el logo de ChipeoClip):
# ancho en pixeles en el clip, y margen a la esquina.
MARCA_ANCHO_V = 200
MARCA_ANCHO_H = 150
MARCA_MARGEN = 30
# Subtitulos quemados: tamano de letra y margen inferior.
# v21 MAQUINA DE ESCRIBIR + KARAOKE: el texto sale LETRA POR
# LETRA segun hablan; la palabra activa se escribe en AMARILLO
# y con leve zoom (112%), las ya dichas quedan en blanco/100%
# y las futuras invisibles. Se hace con UN evento por LETRA
# (toda la linea presente, sufijo/futuras con \alpha), NO con
# \k (deja la palabra cantada amarilla para siempre) ni con
# \t (libass lo aplica a toda la linea). Estilo probado en el
# re-proceso de clips (subs_pipeline.py).
SUBS_FUENTE_V = 64
SUBS_FUENTE_H = 44
SUBS_MARGEN_V = 340
SUBS_MARGEN_H = 50

# --- v32: progreso en por ciento + contador de clips sacados ---
# Pedido del usuario 2026-12-10: ver en la ventana «Va 55%» y
# cuanto video ha sacado en clips («Clips sacados: 2 h 57 min»).
# El contador total se guarda en contador_clips.json junto al
# motor, asi suma entre trabajos y entre reinicios. Nada de
# esto puede romper un corte: todo va con try/except.
_CLIPS_SEG_TRABAJO = 0.0
_CLIPS_N_TRABAJO = 0
_CONTADOR = None

def _fmt_hm(seg):
    seg = int(max(0, seg))
    h, m = seg // 3600, (seg % 3600) // 60
    if h:
        return "%d h %02d min" % (h, m)
    if m:
        return "%d min %02d s" % (m, seg % 60)
    return "%d s" % seg

def _contador_ruta():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "contador_clips.json")

def _contador_cargar():
    global _CONTADOR
    if _CONTADOR is None:
        _CONTADOR = {"segundos_total": 0.0, "clips_total": 0}
        try:
            with open(_contador_ruta(), encoding="utf-8") as f:
                d = json.load(f)
            _CONTADOR["segundos_total"] = float(d.get("segundos_total", 0))
            _CONTADOR["clips_total"] = int(d.get("clips_total", 0))
        except Exception:
            pass
    return _CONTADOR

def _registrar_clip(duracion):
    """Suma un clip sacado al contador del trabajo y al total
    persistente. Nunca rompe el flujo."""
    global _CLIPS_SEG_TRABAJO, _CLIPS_N_TRABAJO
    try:
        dur = float(duracion or 0)
        if dur <= 0:
            return
        _CLIPS_SEG_TRABAJO += dur
        _CLIPS_N_TRABAJO += 1
        c = _contador_cargar()
        c["segundos_total"] += dur
        c["clips_total"] += 1
        tmp = _contador_ruta() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(c, f)
        os.replace(tmp, _contador_ruta())
    except Exception:
        pass

def progreso(pct, etiqueta=""):
    """Linea visible en la ventana: por ciento + clips sacados.
    En Windows tambien pone el por ciento en el titulo de la
    ventana, pa' verlo sin abrirla."""
    try:
        pct = max(0, min(100, int(round(pct))))
        c = _contador_cargar()
        linea = (">>> Va %d%% | Clips sacados: %s (%d clips) | "
                 "total historico: %s (%d clips)%s"
                 % (pct, _fmt_hm(_CLIPS_SEG_TRABAJO), _CLIPS_N_TRABAJO,
                    _fmt_hm(c["segundos_total"]), c["clips_total"],
                    (" | " + etiqueta) if etiqueta else ""))
        print(linea, flush=True)
        if os.name == "nt":
            try:
                import ctypes
                ctypes.windll.kernel32.SetConsoleTitleW(
                    "ChipeoClip motor - Va %d%% - Clips sacados: %s"
                    % (pct, _fmt_hm(_CLIPS_SEG_TRABAJO)))
            except Exception:
                pass
    except Exception:
        pass

def correr(cmd, **kw):
    # vivo=True: no se captura la salida, se ve en vivo en la
    # ventana (barra de progreso de yt-dlp). Sin el, todo queda
    # guardado y la pantalla se ve parada aunque este bajando.
    vivo = kw.pop("vivo", False)
    if vivo:
        return subprocess.run(cmd, text=True, **kw)
    return subprocess.run(cmd, capture_output=True, text=True, **kw)

def _cobalt(url, carpeta):
    """Plan B para bajar el video: cobalt (un servicio público
    que lo baja en sus servidores y te da el archivo). Si
    YouTube no le da nada a yt-dlp desde GitHub, cobalt puede
    que sí, porque la descarga la hace él, no el runner.
    Devuelve la ruta del archivo o None."""
    import json as _json
    import socket
    import urllib.request
    socket.setdefaulttimeout(90)
    for base in ("https://co.evolved.ws/",):
        try:
            datos = _json.dumps({"url": url, "videoQuality": "720",
                                 "downloadMode": "auto",
                                 "filenameStyle": "basic"}).encode()
            req = urllib.request.Request(base, data=datos, headers={
                "Accept": "application/json",
                "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=45) as r:
                d = _json.loads(r.read().decode())
            link = d.get("url")
            if d.get("status") in ("tunnel", "redirect") and link:
                print("cobalt OK:", d.get("status"))
                out = os.path.join(carpeta, "fuente.mp4")
                urllib.request.urlretrieve(link, out)
                if os.path.exists(out) and os.path.getsize(out) > 0:
                    return out
                print("cobalt: el archivo llego vacio")
            else:
                print("cobalt", base, "dio:", d.get("status"),
                      str(d.get("text", ""))[:200])
        except Exception as e:
            print("cobalt fallo:", base, str(e)[:200])
    return None

def _grabar_prueba(url, carpeta, segundos=60):
    """Plan C: grabar el video mientras suena en el navegador del
    servidor, por si YouTube deja VERLO aunque no deje BAJARLO.
    Abre el video en Chrome (pantalla virtual + audio virtual) y
    lo graba con ffmpeg, 60 s de prueba. Devuelve la ruta del
    archivo si tiene video Y audio, o None."""
    import shutil, subprocess, time
    def sh(cmd, timeout=120):
        try:
            r = subprocess.run(cmd, shell=True, capture_output=True,
                               text=True, timeout=timeout)
            return r.returncode, (r.stdout + r.stderr)[-300:]
        except Exception as e:
            return -1, str(e)[:200]
    def _faltan():
        faltan = []
        if not any(shutil.which(b) for b in ("google-chrome", "chromium",
                    "chromium-browser", "google-chrome-stable")):
            faltan.append("chrome")
        if not shutil.which("Xvfb"):
            faltan.append("xvfb")
        if not shutil.which("ffmpeg"):
            faltan.append("ffmpeg")
        return faltan
    chrome = (shutil.which("google-chrome") or shutil.which("chromium")
              or shutil.which("chromium-browser")
              or shutil.which("google-chrome-stable"))
    faltan = _faltan()
    print("grabacion: faltan al inicio:", faltan if faltan else "ninguna")
    if faltan:
        pkgs = ["pulseaudio"]
        if "xvfb" in faltan:
            pkgs.append("xvfb")
        if "ffmpeg" in faltan:
            pkgs.append("ffmpeg")
        sh("sudo apt-get update -qq && sudo apt-get install -y -qq "
           + " ".join(pkgs), 300)
        if "chrome" in faltan:
            sh("curl -sL -o /tmp/chrome.deb "
               "https://dl.google.com/linux/direct/"
               "google-chrome-stable_current_amd64.deb "
               "&& sudo apt-get install -y /tmp/chrome.deb", 300)
        faltan = _faltan()
        print("grabacion: faltan despues de instalar:",
              faltan if faltan else "ninguna")
        if faltan:
            return None
        chrome = (shutil.which("google-chrome") or shutil.which("chromium")
                  or shutil.which("chromium-browser")
                  or shutil.which("google-chrome-stable"))
    if not chrome or not shutil.which("Xvfb") or not shutil.which("ffmpeg"):
        print("grabacion: falta chrome/xvfb/ffmpeg")
        return None
    # para YouTube, el embed con autoplay arranca solo y sin distracciones
    ver = url
    if "youtube.com/watch" in url and "v=" in url:
        vid = url.split("v=")[1].split("&")[0].split("#")[0]
        ver = "https://www.youtube.com/embed/%s?autoplay=1&mute=0" % vid
    sh("pkill -f 'Xvfb :99' || true", 10)
    sh("pulseaudio -D --exit-idle-time=-1 || true", 30)
    sh("pactl load-module module-null-sink sink_name=virt || true", 30)
    sh("pactl set-default-sink virt || true", 30)
    subprocess.Popen("Xvfb :99 -screen 0 1280x720x24", shell=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2)
    def _cdp_revisar():
        """Pregunta al navegador si el video existe y si suena; si esta
        en pausa, le da play. Imprime lo que ve."""
        try:
            import sys as _sys
            import json as _json
            import urllib.request
            subprocess.run([_sys.executable, "-m", "pip", "install", "-q",
                            "websocket-client"], capture_output=True,
                           timeout=120)
            import websocket
            with urllib.request.urlopen(
                    "http://localhost:9222/json", timeout=15) as r:
                paginas = _json.loads(r.read().decode())
            pag = None
            for p in paginas:
                if p.get("type") == "page" and p.get("url", "").startswith("http"):
                    pag = p
                    break
            if not pag:
                print("grabacion: CDP no ve la pagina del video")
                return
            ws = websocket.create_connection(
                pag["webSocketDebuggerUrl"], timeout=15)
            expr = ("(function(){var v=document.querySelector('video');"
                    "var tit=document.title;"
                    "var txt=document.body.innerText.slice(0,200);"
                    "if(!v) return JSON.stringify({video:'no hay',"
                    "titulo:tit,texto:txt});"
                    "var err=v.error?{codigo:v.error.code,"
                    "mensaje:v.error.message}:null;"
                    "var r={pausa:v.paused,t:v.currentTime,dur:v.duration,"
                    "w:v.videoWidth,red:v.networkState, listo:v.readyState,"
                    "fuente:(v.currentSrc||'').slice(0,120),error:err,"
                    "titulo:tit,texto:txt};"
                    "if(v.paused){v.muted=false; v.volume=1; v.play();"
                    " r.play=true;}"
                    "return JSON.stringify(r);})()")
            ws.send(_json.dumps({"id": 1, "method": "Runtime.evaluate",
                                 "params": {"expression": expr,
                                            "returnByValue": True}}))
            resp = _json.loads(ws.recv())
            ws.close()
            print("grabacion: CDP dice:",
                  str(resp.get("result", {}).get("result", {})
                      .get("value", "?"))[:700])
        except Exception as e:
            print("grabacion: CDP no pudo revisar:", str(e)[:200])
    env = dict(os.environ, DISPLAY=":99")
    nav = subprocess.Popen([chrome, "--no-sandbox", "--disable-dev-shm-usage",
        "--no-first-run", "--no-default-browser-check",
        "--disable-popup-blocking",
        "--user-data-dir=/tmp/chrome-perfil",
        "--autoplay-policy=no-user-gesture-required",
        "--remote-debugging-port=9222",
        "--remote-allow-origins=*",
        "--window-size=1280,720", "--kiosk", ver],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(20)
    rc, sal = sh("pactl list sink-inputs short", 30)
    print("grabacion: entradas de audio:", sal.strip()[:200] or "ninguna")
    _cdp_revisar()
    out = os.path.join(carpeta, "fuente.mp4")
    sh("DISPLAY=:99 ffmpeg -y -f x11grab -video_size 1280x720 -framerate 30 "
       "-i :99 -f pulse -i virt.monitor -t %d -c:v libx264 -preset veryfast "
       "-crf 23 -c:a aac -b:a 128k %s" % (segundos, out),
       timeout=segundos + 90)
    try:
        nav.terminate()
    except Exception:
        pass
    sh("pkill -f 'Xvfb :99' || true; pkill pulseaudio || true", 30)
    if not os.path.exists(out) or os.path.getsize(out) < 100000:
        print("grabacion: el archivo salio vacio o no existe")
        return None
    rc, sal = sh("ffprobe -v error -show_entries stream=codec_type "
                 "-of csv %s" % out, 60)
    tiene_video = "video" in sal
    tiene_audio = "audio" in sal
    print("grabacion: video=", tiene_video, "audio=", tiene_audio,
          "tamano=", os.path.getsize(out))
    if not (tiene_video and tiene_audio):
        print("grabacion: falta video o audio")
        return None
    rc3, sal3 = sh("ffmpeg -i %s -af volumedetect -f null -" % out, 90)
    import re
    m = re.search(r"mean_volume:\s*(-?[\d.]+)", sal3)
    vol = float(m.group(1)) if m else -91.0
    print("grabacion: volumen medio=", vol, "dB")
    # la pantalla se mueve o quedo congelada?
    import hashlib
    f1 = os.path.join(carpeta, "cuadro-a.jpg")
    f2 = os.path.join(carpeta, "cuadro-b.jpg")
    sh("ffmpeg -y -v error -ss 5 -i %s -frames:v 1 %s" % (out, f1), 60)
    sh("ffmpeg -y -v error -ss 55 -i %s -frames:v 1 %s" % (out, f2), 60)
    def _md5(p):
        try:
            return hashlib.md5(open(p, "rb").read()).hexdigest()
        except Exception:
            return ""
    estatica = bool(_md5(f1)) and _md5(f1) == _md5(f2)
    print("grabacion: pantalla estatica:", "SI" if estatica else "NO")
    if vol < -60:
        print("grabacion: sin audio de verdad (silencio)")
        return None
    if estatica:
        print("grabacion: la pantalla no se movio (dialogo o video en pausa)")
        return None
    return out

_POT_PROC = None

def _pot(carpeta):
    """Servidor de PO token (prueba de origen de YouTube):
    YouTube ahora pide un token que solo sale de resolver el
    reto BotGuard en un navegador de verdad; sin el, aunque
    las cookies sean buenas, solo devuelve las miniaturas
    (storyboards) y ningun formato de video. Se levanta el
    servidor bgutil (Node) en el puerto 4416 y se instala el
    plugin de yt-dlp, que pide el token solo. Todo es
    best-effort: si algo falla, se sigue sin POT y se anota.
    Devuelve True si el servidor responde."""
    global _POT_PROC
    import shutil, subprocess, time, urllib.request
    try:
        # Si el servidor ya esta arriba (otra corrida lo levanto),
        # no se levanta otro.
        try:
            with urllib.request.urlopen(
                    "http://127.0.0.1:4416/ping", timeout=5) as resp:
                print("POT: servidor ya arriba:", resp.read()[:80])
                return True
        except Exception:
            pass
        node = shutil.which("node") or shutil.which("nodejs")
        if not node:
            print("POT: no hay node, se sigue sin POT")
            return False
        try:
            v = subprocess.run([node, "--version"], capture_output=True,
                               text=True, timeout=15).stdout.strip()
            print("POT: node", v)
        except Exception:
            pass
        base = os.path.join(carpeta, "bgutil")
        srv = os.path.join(base, "server")
        if not os.path.exists(os.path.join(srv, "build", "main.js")):
            if os.path.exists(base):
                shutil.rmtree(base, ignore_errors=True)
            # Copia incluida en el paquete (sin git) si existe:
            incluido = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bgutil")
            if os.path.exists(os.path.join(incluido, "server", "package.json")):
                print("POT: usando copia incluida del servidor")
                shutil.copytree(incluido, base)
            else:
                r = correr(["git", "clone", "--single-branch", "--branch",
                            "1.3.1", "--depth", "1",
                            "https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git",
                            base], timeout=180)
                if r.returncode != 0:
                    print("POT: no se pudo clonar el servidor:",
                          (r.stderr or "")[-200:])
                    return False
            # En Windows npm/npx son .cmd y no arrancan directo:
            # hay que llamarlos por cmd /c (si no, WinError 2).
            _pref = ["cmd", "/c"] if os.name == "nt" else []
            r = correr(_pref + ["npm", "ci"], cwd=srv, timeout=600)
            if r.returncode != 0:
                print("POT: npm ci fallo:", (r.stderr or "")[-300:])
                return False
            r = correr(_pref + ["npx", "tsc"], cwd=srv, timeout=300)
            if r.returncode != 0:
                print("POT: tsc fallo:", (r.stderr or "")[-300:])
                return False
        try:
            r = correr([sys.executable, "-m", "pip", "install", "-q",
                        "bgutil-ytdlp-pot-provider"], timeout=240)
            print("POT: plugin pip rc=", r.returncode)
            r2 = correr([sys.executable, "-m", "pip", "show",
                         "bgutil-ytdlp-pot-provider"], timeout=60)
            for ln in (r2.stdout or "").splitlines():
                if ln.startswith("Version:"):
                    print("POT: plugin", ln.strip())
        except Exception as e:
            print("POT: no se pudo instalar el plugin:", str(e)[:150])
            return False
        log = open(os.path.join(carpeta, "pot.log"), "wb")
        _POT_PROC = subprocess.Popen(
            [node, "build/main.js", "--port", "4416"], cwd=srv,
            stdout=log, stderr=subprocess.STDOUT)
        for _ in range(30):
            time.sleep(2)
            try:
                with urllib.request.urlopen(
                        "http://127.0.0.1:4416/ping", timeout=5) as resp:
                    print("POT: servidor arriba:", resp.read()[:80])
                    return True
            except Exception:
                if _POT_PROC.poll() is not None:
                    print("POT: el servidor se murio al arrancar")
                    return False
                continue
        print("POT: el servidor no respondio a tiempo")
        return False
    except Exception as e:
        print("POT: fallo general:", str(e)[:200])
        return False

def descargar(url, carpeta):
    # Un archivo de video directo (.mp4, .webm...) se baja tal cual,
    # sin yt-dlp: a un enlace directo yt-dlp le manda las cookies de
    # YouTube y Google lo rechaza con 403, y ademas no hace falta.
    import re as _re
    _m = _re.search(r"\.(mp4|webm|mov|mkv)(\?|#|$)", url, _re.I)
    if _m:
        try:
            import urllib.request
            _ext = _m.group(1).lower()
            _dest = os.path.join(carpeta, "fuente." + _ext)
            _req = urllib.request.Request(url, headers={
                "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                               "AppleWebKit/537.36 (KHTML, like Gecko) "
                               "Chrome/120.0 Safari/537.36")})
            with urllib.request.urlopen(_req, timeout=120) as _r, \
                    open(_dest, "wb") as _f:
                while True:
                    _trozo = _r.read(1024 * 1024)
                    if not _trozo:
                        break
                    _f.write(_trozo)
            if os.path.getsize(_dest) > 100000:
                print("descarga directa OK:", _dest,
                      os.path.getsize(_dest), "bytes")
                return _dest
            print("descarga directa salio chica, se sigue con yt-dlp")
        except Exception as _e:
            print("descarga directa fallo:", str(_e)[:200])
    salida = os.path.join(carpeta, "fuente.%(ext)s")
    extra = ["--no-check-certificate"] if os.environ.get("MOTOR_NUBE_SIN_SSL") else []
    resto = ["-f", "bv*[height<=2160]+ba/b[height<=2160]/b",
             "--merge-output-format", "mp4",
             "-o", salida, url]
def _cookies():
    """Cookies de YouTube (sesión iniciada) para que no pida
    verificar que no es un bot. El workflow las escribe en
    cookies.txt desde el secreto YT_COOKIES; nunca van en el
    repo. Devuelve la ruta o None."""
    for ruta in (os.environ.get("YT_COOKIES_FILE", ""),
                 os.path.join(os.getcwd(), "cookies.txt"),
                 os.path.join(os.path.dirname(os.path.abspath(__file__)), "cookies.txt")):
        if ruta and os.path.exists(ruta) and os.path.getsize(ruta) > 0:
            return ruta
    return None

def _con_impersonate():
    """¿Se puede fingir ser Chrome real (curl_cffi)? Eso burla
    el bloqueo de YouTube a servidores. Si falta, instalarlo."""
    try:
        import curl_cffi  # noqa: F401
        return True
    except Exception:
        pass
    try:
        r = correr([sys.executable, "-m", "pip", "install", "-q", "curl_cffi"],
                   timeout=300)
        import curl_cffi  # noqa: F401
        return r.returncode == 0
    except Exception:
        return False

def _deno():
    """Deno (motor JavaScript) para que yt-dlp resuelva el
    reto de YouTube y saque los formatos buenos: sin el,
    YouTube no entrega las direcciones de descarga y todo
    formato sale «not available». Si no esta instalado, se
    baja el binario oficial una vez. Devuelve la ruta o None."""
    import shutil
    import urllib.request
    import zipfile
    p = shutil.which("deno")
    if p:
        return p
    base = os.path.dirname(os.path.abspath(__file__))
    if os.name == "nt":
        nombre_bin, asset = "deno.exe", "deno-x86_64-pc-windows-msvc.zip"
    else:
        nombre_bin, asset = "deno", "deno-x86_64-unknown-linux-gnu.zip"
    destino = os.path.join(base, nombre_bin)
    if os.path.exists(destino):
        return destino
    url = ("https://github.com/denoland/deno/releases/latest/download/"
           + asset)
    z = os.path.join(base, "deno.zip")
    try:
        print("bajando deno...")
        urllib.request.urlretrieve(url, z)
        with zipfile.ZipFile(z) as zh:
            zh.extract(nombre_bin, base)
        if os.name != "nt":
            os.chmod(destino, 0o755)
        os.remove(z)
        return destino
    except Exception as e:
        print("no se pudo bajar deno:", e)
        return None

def descargar(url, carpeta):
    # Un archivo de video directo (.mp4, .webm...) se baja tal cual,
    # sin yt-dlp: a un enlace directo yt-dlp le manda las cookies de
    # YouTube y Google lo rechaza con 403, y ademas no hace falta.
    import re as _re
    _m = _re.search(r"\.(mp4|webm|mov|mkv)(\?|#|$)", url, _re.I)
    if _m:
        try:
            import urllib.request
            _ext = _m.group(1).lower()
            _dest = os.path.join(carpeta, "fuente." + _ext)
            _req = urllib.request.Request(url, headers={
                "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                               "AppleWebKit/537.36 (KHTML, like Gecko) "
                               "Chrome/120.0 Safari/537.36")})
            with urllib.request.urlopen(_req, timeout=120) as _r, \
                    open(_dest, "wb") as _f:
                while True:
                    _trozo = _r.read(1024 * 1024)
                    if not _trozo:
                        break
                    _f.write(_trozo)
            if os.path.getsize(_dest) > 100000:
                print("descarga directa OK:", _dest,
                      os.path.getsize(_dest), "bytes")
                return _dest
            print("descarga directa salio chica, se sigue con yt-dlp")
        except Exception as _e:
            print("descarga directa fallo:", str(_e)[:200])
    salida = os.path.join(carpeta, "fuente.%(ext)s")
    extra = ["--no-check-certificate"] if os.environ.get("MOTOR_NUBE_SIN_SSL") else []
    if _con_impersonate():
        extra = extra + ["--impersonate", "chrome"]
    cookies = _cookies()
    if cookies:
        extra = extra + ["--cookies", cookies]
        print("usando cookies de YouTube:", cookies)
    d = _deno()
    if d:
        os.environ["PATH"] = os.path.dirname(d) + os.pathsep + os.environ.get("PATH", "")
        print("deno listo:", d)
    pot = _pot(carpeta)
    print("POT activo:", pot)
    # Se intenta en dos pasadas: primero CON las cookies de
    # la sesión y después SIN ellas (solo deno). En la #9 se
    # vio que con las cookies YouTube solo devolvía las
    # miniaturas de la historia (storyboards), cero formatos
    # de video/audio; puede que la sesión sea el problema y
    # que anónimo con deno sí sirva. Cada pasada lista los
    # formatos en el registro para ver qué dio YouTube.
    def intentar(extra_pasada, etiqueta):
        try:
            lf = correr(["yt-dlp", "--no-playlist", "--no-warnings"] + extra_pasada +
                        ["--list-formats", url], timeout=180)
            print("FORMATOS " + etiqueta + ":\n" + ((lf.stdout or "")[:2500]))
        except Exception as e:
            print("no se pudo listar formatos " + etiqueta + ":", e)
        ultimo = ""
        for cliente in clientes:
            args = (["--extractor-args", "youtube:player_client=" + cliente]
                    if cliente else [])
            for formato in formatos:
                resto = ["-f", formato,
                         "--merge-output-format", "mp4",
                         "-o", salida, url]
                try:
                    r = correr(["yt-dlp", "--no-playlist", "--no-warnings"] + extra_pasada + args + resto,
                               timeout=1800, vivo=True)
                except Exception as e:
                    print("intento", etiqueta, "cliente", cliente or "defecto", "formato",
                          formato[:30], "se quedo pegado:",
                          str(e)[:100])
                    continue
                for n in os.listdir(carpeta):
                    # Solo vale el archivo final (fuente.mp4): los
                    # pedazos (fuente.f398.mp4) y los .part no cuentan.
                    if n.startswith("fuente.") and n.count(".") == 1 and not n.endswith(".part"):
                        print("descarga OK", etiqueta, "con cliente:", cliente or "defecto",
                              "formato:", formato)
                        return os.path.join(carpeta, n), ""
                ultimo = (r.stderr or "")[-400:]
                print("intento", etiqueta, "cliente", cliente or "defecto", "formato",
                      formato[:30], "fallo:",
                      ultimo[-200:].replace("\n", " "))
        return None, ultimo
    # Formatos en fila: el primero es el de siempre; los
    # demás son respaldos porque YouTube a veces sirve el
    # audio en un codec nuevo (iamf Opus) que yt-dlp no
    # reconoce y entonces «bv+ba» no encuentra nada. El
    # segundo fuerza audio m4a (el 140 de siempre), el
    # tercero audio webm, el cuarto un solo archivo
    # combinado y el quinto cualquier cosa que sirva.
    formatos = ("bv*[height<=2160]+ba/b[height<=2160]/b",
                "bv*[height<=2160]+ba[ext=m4a]/b[height<=2160]/b",
                "bv*[height<=2160]+ba[ext=webm]/b[height<=2160]/b",
                "b[height<=2160]/b",
                "bestvideo[height<=2160]+bestaudio/best[height<=2160]/best")
    # YouTube bloquea la descarga desde servidores (GitHub
    # Actions: «Sign in to confirm you're not a bot»). Ningún
    # cliente solo basta siempre, así que se prueban varios en
    # fila (Android, iOS, TV, web embebido, TV embebido y el
    # de defecto) y se anota qué dio cada uno en el registro,
    # para no adivinar a ciegas si vuelve a fallar.
    clientes = ("android", "ios", "tv", "web_embedded", "tv_embedded", None)
    extra_sin_cookies = [x for x in extra if x != "--cookies" and (not x.endswith("cookies.txt"))]
    # NUEVO (PC): probar las cookies del NAVEGADOR instalado
    # (Brave, Chrome, Edge...). La sesion viva del navegador
    # suele ser mas valida que el archivo exportado, y YouTube
    # la acepta aunque el cookies.txt ya este quemado. Se sondea
    # con --list-formats (rapido) y solo el navegador que
    # devuelva formatos reales pasa al intento completo.
    import re as _re2
    navegador_ok = None
    for _nav in ("brave", "chrome", "edge", "chromium", "firefox", "opera", "vivaldi"):
        try:
            _lf = correr(["yt-dlp", "--no-playlist", "--no-warnings",
                          "--cookies-from-browser", _nav,
                          "--list-formats", url], timeout=90)
            _out = _lf.stdout or ""
            if _re2.search(r"(?m)^\d+\s+(mp4|webm|m4a|opus)\b", _out):
                navegador_ok = _nav
                print("navegador con formatos reales:", _nav)
                break
            print("navegador", _nav, "sin formatos reales")
        except Exception as _e:
            print("navegador", _nav, "no disponible:", str(_e)[:80])
    if navegador_ok:
        ruta, err = intentar(extra_sin_cookies + ["--cookies-from-browser", navegador_ok],
                            "NAVEGADOR " + navegador_ok.upper())
        if ruta:
            return ruta
    ruta, err = intentar(extra, "CON COOKIES")
    if ruta:
        return ruta
    ruta, err2 = intentar(extra_sin_cookies, "SIN COOKIES")
    if ruta:
        return ruta
    ruta = _cobalt(url, carpeta)
    if ruta:
        return ruta
    ruta = _grabar_prueba(url, carpeta)
    if ruta:
        print("grabacion OK: usando el video grabado con audio")
        return ruta
    raise RuntimeError("yt-dlp no descargo: " + (err2 or err))

def energia_por_segundo(fuente, carpeta):
    wavp = os.path.join(carpeta, "audio.wav")
    correr(["ffmpeg", "-y", "-v", "error", "-i", fuente,
            "-vn", "-ac", "1", "-ar", "8000", wavp], timeout=1800)
    w = wave.open(wavp, "rb")
    n = w.getnframes(); sr = w.getframerate()
    crudos = w.readframes(n); w.close()
    muestras = struct.unpack("<%dh" % (len(crudos) // 2), crudos)
    energia = []
    for s in range(n // sr):
        trozo = muestras[s * sr:(s + 1) * sr]
        if not trozo:
            break
        rms = math.sqrt(sum(x * x for x in trozo) / len(trozo)) / 32768.0
        energia.append(round(rms, 4))
    return energia

_detector = None
def detector_caras():
    """Detector de caras YuNet (OpenCV). El modelo lo baja el
    workflow junto al script; si no está, devuelve None y los
    clips salen con el recorte al centro de respaldo."""
    global _detector
    if _detector is not None:
        return _detector or None
    try:
        import cv2
        rutas = [os.environ.get("MOTOR_YUNET", ""),
                 os.path.join(os.path.dirname(os.path.abspath(__file__)), "yunet.onnx"),
                 os.path.join(os.getcwd(), "yunet.onnx")]
        for r in rutas:
            if r and os.path.exists(r):
                _detector = cv2.FaceDetectorYN.create(r, "", (640, 360), 0.6)
                return _detector
    except Exception:
        pass
    _detector = False
    return None

def crop_x_persona(fuente, ini, fin, carpeta):
    """Muestrea 5 cuadros del tramo, detecta las caras y devuelve
    el recorte vertical (x, y, ancho, alto, centro_x_frac) en
    pixeles del video original, que ENCUADRA SOLO A LA PERSONA,
    de cuerpo entero y llenando la pantalla: la altura del
    recorte es la altura de la persona (cara x ~7.5) con un poco
    de aire, NO la altura entera del video. La cara queda cerca
    del borde de arriba (cabeza arriba, pies abajo). Si hay dos
    personas separadas, el recorte se abre para abarcarlas.
    Devuelve None si no se detecta a nadie (respaldo: recorte
    9:16 al centro, altura completa)."""
    det = detector_caras()
    if det is None:
        return None
    try:
        import cv2
        pr = correr(["ffprobe", "-v", "error", "-select_streams", "v:0",
                     "-show_entries", "stream=width,height",
                     "-of", "json", fuente])
        st = json.loads(pr.stdout)["streams"][0]
        w, h = int(st["width"]), int(st["height"])
        caras = []  # (cx_frac, cy_frac, alto_cara_frac, ancho_cara_frac)
        dur = max(1, fin - ini)
        for k in range(5):
            t = ini + dur * (k + 0.5) / 5
            fot = os.path.join(carpeta, "det-%d.jpg" % k)
            correr(["ffmpeg", "-y", "-v", "error", "-ss", str(t),
                    "-i", fuente, "-frames:v", "1",
                    "-vf", "scale=960:-2", "-q:v", "4", fot], timeout=120)
            img = cv2.imread(fot)
            if img is None:
                continue
            hh, ww = img.shape[:2]
            det.setInputSize((ww, hh))
            _, det_car = det.detect(img)
            if det_car is None:
                continue
            for f in det_car:
                caras.append(((float(f[0]) + float(f[2]) / 2) / ww,
                              (float(f[1]) + float(f[3]) / 2) / hh,
                              float(f[3]) / hh,
                              float(f[2]) / ww))
        if not caras:
            return None
        # Tamaño de cara típico (mediana, para que un falso
        # positivo no dispare el zoom) y centro de la persona.
        caras_ord = sorted(caras, key=lambda c: c[2])
        cara_h = caras_ord[len(caras_ord) // 2][2]
        cx = sum(c[0] for c in caras) / len(caras)
        cy = sum(c[1] for c in caras) / len(caras)
        # Ancho que abarcan todas las caras (2 personas juntas).
        x0 = min(c[0] - c[3] / 2 for c in caras)
        x1 = max(c[0] + c[3] / 2 for c in caras)
        # Altura de la persona ~ cara x 7.5, con 15% de aire.
        # Nunca más alta que el video ni más chica que la mitad
        # (para no ampliar de más y que se vea borroso).
        alto = cara_h * 7.5 * 1.15
        alto = max(0.5, min(1.0, alto))
        # Si hay dos personas separadas, el recorte debe
        # abarcarlas a lo ancho: alto >= ancho_span * 16/9.
        alto = max(alto, (x1 - x0) * 16 / 9)
        alto = min(1.0, alto)
        alto_px = int(alto * h) & ~1
        ancho_px = int(alto_px * 9 / 16) & ~1
        # La cara queda cerca del borde de arriba del recorte.
        y = int(cy * h - alto_px * 0.19) & ~1
        y = max(0, min(y, h - alto_px))
        x = int(cx * w - ancho_px / 2) & ~1
        x = max(0, min(x, w - ancho_px))
        return (x, y, ancho_px, alto_px, round(cx, 3))
    except Exception:
        return None

def seguir_persona(fuente, ini, fin, carpeta):
    """Seguimiento DE VERDAD (v19: GRUPO persistente): detecta las
    caras cada 2 s durante el clip y devuelve el recorte vertical
    con su posicion (x, y) en cada momento, para que el recorte
    SIGA al GRUPO en vez de quedarse con una sola persona.
    Cuando hay DOS O MAS personas hablando, el recorte se abre
    para incluirlas a TODAS y se QUEDA con el grupo aunque una
    cara se pierda unos segundos (gafas de sol, perfil, de
    espaldas, se da la vuelta): una cara que se deja de detectar
    no significa que la persona se fue. Cuando solo hay una
    persona, se mantiene el zoom con seguimiento de esa cara,
    como antes. Devuelve (ancho, alto, puntos, cx_med) donde
    puntos es [(t, x, y), ...] con t en segundos desde el
    inicio del clip, o None si no se detecta a nadie
    (respaldo: recorte 9:16 al centro, altura completa).
    Si en un cuadro no se ve cara, se mantiene la caja del
    grupo del cuadro mas cercano que si lo tenia completo;
    si el clip empieza sin cara, se usa la primera que aparece
    (nunca se salta al centro). Las posiciones se suavizan con
    promedio de 3 muestras para que el recorte no brinque con
    un falso positivo ni con un cambio de plano."""
    det = detector_caras()
    if det is None:
        return None
    try:
        import cv2
        pr = correr(["ffprobe", "-v", "error", "-select_streams", "v:0",
                     "-show_entries", "stream=width,height",
                     "-of", "json", fuente])
        st = json.loads(pr.stdout)["streams"][0]
        w, h = int(st["width"]), int(st["height"])
        dur = max(1, fin - ini)
        # Una sola llamada a ffmpeg saca un cuadro cada 2 s.
        for n in os.listdir(carpeta):
            if n.startswith("seg-") and n.endswith(".jpg"):
                try:
                    os.remove(os.path.join(carpeta, n))
                except Exception:
                    pass
        correr(["ffmpeg", "-y", "-v", "error", "-ss", str(ini),
                "-i", fuente, "-t", str(dur),
                "-vf", "fps=1/2,scale=960:-2", "-q:v", "4",
                os.path.join(carpeta, "seg-%03d.jpg")], timeout=300)
        fotos = sorted(n for n in os.listdir(carpeta)
                       if n.startswith("seg-") and n.endswith(".jpg"))
        # Por cuadro: (n_caras, gx0, gx1, cy, cara_h, cara_w) en
        # fracciones del cuadro. [gx0, gx1] es la caja del GRUPO:
        # de la cara de mas a la izquierda a la de mas a la
        # derecha (bordes de cara, no centros).
        muestras = []
        for n in fotos:
            img = cv2.imread(os.path.join(carpeta, n))
            if img is None:
                muestras.append(None)
                continue
            hh, ww = img.shape[:2]
            det.setInputSize((ww, hh))
            _, det_car = det.detect(img)
            if det_car is None or len(det_car) == 0:
                muestras.append(None)
                continue
            caras = [((float(f[0]) + float(f[2]) / 2) / ww,
                      (float(f[1]) + float(f[3]) / 2) / hh,
                      float(f[3]) / hh,
                      float(f[2]) / ww) for f in det_car]
            gx0 = min(c[0] - c[3] / 2 for c in caras)
            gx1 = max(c[0] + c[3] / 2 for c in caras)
            cy = sum(c[1] for c in caras) / len(caras)
            cara_h = sorted(c[2] for c in caras)[len(caras) // 2]
            cara_w = sorted(c[3] for c in caras)[len(caras) // 2]
            muestras.append((len(caras), gx0, gx1, cy, cara_h, cara_w))
        # Limpieza de los cuadros de muestra.
        for n in fotos:
            try:
                os.remove(os.path.join(carpeta, n))
            except Exception:
                pass
        validas = [m for m in muestras if m is not None]
        if not validas:
            return None
        # --- v19: GRUPO persistente ---
        # El grupo es la mayor cantidad de caras que se ve en el
        # clip. Si en un cuadro se ven menos caras (una se pierde
        # por gafas, perfil o porque se da la vuelta), NO se
        # achica el recorte ni se mueve a la cara que quedo: se
        # mantiene la caja del grupo del cuadro con el grupo
        # completo mas cercano en el tiempo. Asi las dos personas
        # que hablan se quedan en cuadro todo el clip. Con una
        # sola persona esto no cambia nada (n_max = 1).
        n_max = max(m[0] for m in validas)
        ref_idx = [k for k, m in enumerate(muestras)
                   if m is not None and m[0] == n_max]

        def caja_grupo(k):
            m = muestras[k]
            if m is not None and m[0] >= n_max:
                return m
            mejor = min(ref_idx, key=lambda j: abs(j - k))
            return muestras[mejor]

        efectivas = [caja_grupo(k) for k in range(len(muestras))]
        # Tamano del recorte (fijo en todo el clip): cara
        # mediana x 7.5 con 15% de aire, como antes; y el ancho
        # que pide el grupo (caja + media cara de margen de
        # cuerpo a cada lado, los hombros pasan de la cara).
        cara_h = sorted(m[4] for m in validas)[len(validas) // 2]
        cara_w_med = sorted(m[5] for m in validas)[len(validas) // 2]
        span_max = max((m[2] - m[1]) + cara_w_med for m in efectivas)
        alto = cara_h * 7.5 * 1.15
        alto = max(0.5, min(1.0, alto))
        # v19: el alto que cubre un ancho dado es
        # span * (ancho/alto de la fuente) * 16/9. En 16:9 eso es
        # span * 3.16, NO span * 16/9: el 16/9 solo vale si la
        # fuente fuera cuadrada. Con el factor viejo el recorte
        # salia casi la mitad de angosto de lo que pide el grupo
        # y la segunda persona quedaba fuera del cuadro.
        alto = max(alto, span_max * (w / h) * (16 / 9))
        alto = min(1.0, alto)
        alto_px = int(alto * h) & ~1
        ancho_px = int(alto_px * 9 / 16) & ~1
        # Posicion por cuadro, con suavizado (promedio de 3
        # muestras) para que el recorte no brinque. El centro es
        # el centro de la CAJA DEL GRUPO, no la media de las
        # caras detectadas en ese cuadro (que se mueve cuando
        # una cara se pierde).
        puntos = []
        n_m = len(efectivas)
        for k in range(n_m):
            vec = efectivas[max(0, k - 1):min(n_m, k + 2)]
            cx = sum((m[1] + m[2]) / 2 for m in vec) / len(vec)
            cy = sum(m[3] for m in vec) / len(vec)
            x = int(cx * w - ancho_px / 2) & ~1
            x = max(0, min(x, w - ancho_px))
            y = int(cy * h - alto_px * 0.19) & ~1
            y = max(0, min(y, h - alto_px))
            puntos.append((min(k * 2, dur), x, y))
        # El ultimo punto cubre hasta el final del clip.
        if puntos[-1][0] < dur:
            puntos.append((dur, puntos[-1][1], puntos[-1][2]))
        cx_med = sum((m[1] + m[2]) / 2 for m in efectivas) / len(efectivas)
        return (ancho_px, alto_px, puntos, round(cx_med, 3))
    except Exception:
        return None

def _expr_interp(puntos, idx):
    """Expresion ffmpeg que interpola linealmente entre los
    puntos [(t, x, y), ...] segun el tiempo t del clip.
    idx=1 para x, idx=2 para y. Se construye como una cadena
    de if() anidados: if(lt(t,t1), tramo0, if(lt(t,t2),
    tramo1, ... ultimo_valor))."""
    n = len(puntos)
    if n == 1:
        return str(puntos[0][idx])
    expr = str(puntos[-1][idx])
    for i in range(n - 2, -1, -1):
        t0, t1 = puntos[i][0], puntos[i + 1][0]
        v0, v1 = puntos[i][idx], puntos[i + 1][idx]
        if t1 <= t0:
            seg = str(v1)
        else:
            seg = "%d+(%d-%d)*(t-%d)/%d" % (v0, v1, v0, t0, t1 - t0)
        expr = "if(lt(t,%d),%s,%s)" % (t1, seg, expr)
    return expr

def puntuar(energia, a, b):
    trozo = energia[a:b]
    if not trozo:
        return 0
    media = sum(energia) / max(1, len(energia))
    pico = max(trozo)
    return max(5, min(99, round(45 + (pico - media) * 260)))

def fmt(s):
    s = int(s)
    return "%d:%02d" % (s // 60, s % 60)

def _hms(seg):
    seg = int(seg)
    return "%02d:%02d:%02d" % (seg // 3600, (seg // 60) % 60, seg % 60)

def _ssl():
    """En la VM de Muse el proxy rompe el certificado de YouTube;
    en la PC del usuario no hace falta (y no se pone)."""
    return ["--no-check-certificate"] if os.environ.get("MOTOR_NUBE_SIN_SSL") else []

def _duracion(url):
    """Duracion del video en segundos (numero), "LIVE" si es un
    en vivo sin duracion, o None si no se pudo averiguar."""
    for extra in (["--cookies-from-browser", "brave"], []):
        try:
            r = correr(["yt-dlp", "--no-playlist", "--no-warnings"] + _ssl() + extra +
                       ["--print", "%(duration)s", url], timeout=120)
            txt = (r.stdout or "").strip()
            if txt == "NA":
                return "LIVE"
            if txt:
                return float(txt)
        except Exception:
            pass
    return None

def _es_live(url):
    return _duracion(url) == "LIVE"

def _punto_actual_live(url):
    """En que segundo va el live AHORA (segundos desde que
    empezo el ingest), o None. v31: NO se usa release_timestamp
    (en este live es la fecha programada, ~16 dias antes, y
    daba sq_ini negativo). La escala buena es la de la
    playlist HLS: el ultimo segmento sq_ultimo es ~ahora y
    cada sq dura seg_dur, asi que el punto actual es
    (sq_ultimo+1)*seg_dur, la misma escala que usa la bajada
    paralela pa mapear ini_s a sq."""
    dur = _duracion(url)
    if dur is not None and dur != "LIVE":
        try:
            if float(dur) > 0:
                return int(float(dur))
        except (TypeError, ValueError):
            pass
    for extra in ([], ["--cookies-from-browser", "brave"]):
        try:
            r = correr(["yt-dlp", "--no-playlist", "--no-warnings"] +
                       _ssl() + extra +
                       ["-g", "-f", "bv*[height<=1080]+ba", url],
                       timeout=180)
            urls = [l.strip() for l in (r.stdout or "").splitlines()
                    if l.strip().startswith("http")]
            if not urls:
                continue
            pl = _playlist_hls(urls[0])
            if pl:
                return int((pl["sq_ultimo"] + 1) *
                           (pl["seg_dur"] or 5.0))
        except Exception:
            pass
    return None

def _inicio_desde_ahora(url, cfg):
    """v22: desde que segundo del live se corta. La pagina manda
    desde_seg (punto exacto al darle a Empezar) o desde_ahora
    (el motor pregunta en que segundo va el live y empieza
    660 s atras: asi el primer tramo de 600 s ya paso completo
    y baja en paralelo de una vez, sin esperar 9 min en tiempo
    real a que salgan los segmentos futuros). Sin marca,
    desde 0 como siempre."""
    try:
        desde = int(float(cfg.get("desde_seg") or 0))
    except (TypeError, ValueError):
        desde = 0
    if desde > 0:
        print("CORTANDO DESDE AHORA: desde el segundo %d (%s), "
              "lo de antes se salta" % (desde, fmt(desde)))
        return desde
    if cfg.get("desde_ahora"):
        punto = _punto_actual_live(url)
        if punto:
            desde = max(0, punto - 660)
            print("CORTANDO DESDE AHORA: el live va por %s, se "
                  "empieza en %s (tramo completo ya pasado, "
                  "baja de una vez)"
                  % (fmt(punto), fmt(desde)))
            return desde
        print("CORTANDO DESDE AHORA: no se pudo saber en que "
              "segundo va el live; se empieza desde el principio")
    return 0

def _bajar_url_bytes(u, timeout=60):
    """GET simple con reintentos. En la VM el proxy rompe el
    certificado (MOTOR_NUBE_SIN_SSL); en la PC se verifica."""
    import ssl
    import urllib.request
    ctx = (ssl._create_unverified_context()
           if os.environ.get("MOTOR_NUBE_SIN_SSL") else None)
    ultimo = None
    for intento in range(3):
        try:
            req = urllib.request.Request(u, headers={
                "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; "
                               "Win64; x64) AppleWebKit/537.36 "
                               "(KHTML, like Gecko) "
                               "Chrome/131.0.0.0 Safari/537.36"),
                "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout,
                                        context=ctx) as r:
                return r.read()
        except Exception as e:
            ultimo = e
    raise ultimo

def _playlist_hls(u):
    """Lee una playlist HLS del live: devuelve dict con la hora
    del primer segmento (epoch), su sq, duracion de segmento,
    ultimo sq visible y la URL plantilla de segmento."""
    import datetime
    import re
    txt = _bajar_url_bytes(u, timeout=30).decode("utf-8", "ignore")
    pdt = None
    seg_dur = 5.0
    plantilla = None
    sqs = []
    for linea in txt.splitlines():
        linea = linea.strip()
        if linea.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            crudo = linea.split(":", 1)[1].strip()
            try:
                pdt = datetime.datetime.fromisoformat(
                    crudo.replace("Z", "+00:00")).timestamp()
            except ValueError:
                pass
        elif linea.startswith("#EXTINF:"):
            try:
                seg_dur = float(linea[8:].split(",")[0]) or 5.0
            except ValueError:
                pass
        elif linea.startswith("http"):
            m = re.search(r"/sq/(\d+)/", linea)
            if m:
                sqs.append(int(m.group(1)))
                if plantilla is None:
                    plantilla = linea
    if pdt is None or not sqs or plantilla is None:
        return None
    return {"pdt": pdt, "sq0": sqs[0], "sq_ultimo": sqs[-1],
            "seg_dur": seg_dur, "plantilla": plantilla}

def _segmento_existe(plantilla, sq):
    """True si el segmento sq todavia esta en la ventana DVR
    (200), False si ya salio (404). Lee solo un pedacito y
    cierra: no baja el segmento entero."""
    import re
    import ssl
    import urllib.request
    u = re.sub(r"/sq/\d+/", "/sq/%d/" % sq, plantilla)
    ctx = (ssl._create_unverified_context()
           if os.environ.get("MOTOR_NUBE_SIN_SSL") else None)
    try:
        req = urllib.request.Request(u, headers={
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; "
                           "Win64; x64) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) "
                           "Chrome/131.0.0.0 Safari/537.36"),
            "Accept": "*/*"})
        with urllib.request.urlopen(req, timeout=30,
                                    context=ctx) as r:
            r.read(2048)
            return r.status == 200
    except Exception:
        return False

def _sq_mas_viejo_dvr(plantilla, sq_buscado, sq_ultimo):
    """El sq mas viejo que todavia existe en DVR, buscando
    entre sq_buscado y sq_ultimo (binaria). Si sq_buscado
    existe, devuelve sq_buscado."""
    if _segmento_existe(plantilla, sq_buscado):
        return sq_buscado
    lo, hi = sq_buscado, sq_ultimo  # lo no existe, hi si
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if _segmento_existe(plantilla, mid):
            hi = mid
        else:
            lo = mid
    return hi

def _descargar_tramo_paralelo(url, trabajo, ini_s, fin_s, i):
    """v27/v31: baja el tramo en PARALELO de verdad. La via
    vieja (--download-sections) baja con ffmpeg en UNA
    conexion y el --concurrent-fragments no aplica ahi:
    230 MiB en 9:53 a 397 KiB/s en la PC. Aqui se piden las
    URL HLS a yt-dlp y se bajan los segmentos (sq=, 5 s cada
    uno) 64 a la vez.
    v31: el mapeo ini_s->sq NO usa release_timestamp (fecha
    programada, daba sq_ini=-160277 en la PC). Se ancla en el
    borde de la playlist: sq_ultimo es ~ahora, la duracion
    corrida en la escala sq es (sq_ultimo+1)*seg_dur, y
    sq_ini = sq_ultimo - (dur_actual-ini_s)/seg_dur. La
    playlist solo lista los ultimos ~6 segmentos; la ventana
    DVR real (lo que todavia se puede bajar) es de pocas
    horas y se sondea. Si el tramo pedido ya salio del DVR
    (ej. tramo 0 de un live de dias), se baja el tramo
    completo mas fresco (los ultimos fin-ini segundos), que
    es lo que la via vieja terminaba dando igual, y los
    tramos siguientes siguen contiguos desde ahi sin repetir
    (estado en trabajo/.paralelo_ultimo_sq). Si el fin del
    tramo aun no paso, se baja lo que existe y se espera el
    resto segun sale. Devuelve la ruta o None (cae a la
    via vieja)."""
    import re
    import shutil
    import time
    from concurrent.futures import ThreadPoolExecutor
    bases = [("sin-cookies", []),
             ("brave", ["--cookies-from-browser", "brave"])]
    c = _cookies()
    if c:
        bases.append(("cookies.txt", ["--cookies", c]))
    for nb, (etiqueta, extra) in enumerate(bases):
        # Carpeta POR BASE: segmentos de una base fallida no
        # deben envenenar la siguiente (sq distinto por cookies).
        carpeta = os.path.join(trabajo, "segs-%03d-%d" % (i, nb))
        shutil.rmtree(carpeta, ignore_errors=True)
        try:
            r = correr(["yt-dlp", "--no-playlist", "--no-warnings"] +
                       _ssl() + extra +
                       ["-g", "-f", "bv*[height<=1080]+ba", url],
                       timeout=180)
            urls = [l.strip() for l in (r.stdout or "").splitlines()
                    if l.strip().startswith("http")]
            if len(urls) < 2:
                print("tramo %d paralelo [%s]: sin urls "
                      "rc=%s urls=%d stderr=%s"
                      % (i, etiqueta, r.returncode, len(urls),
                         (r.stderr or "")[-160:].strip()))
                continue
            pls = [_playlist_hls(u) for u in urls[:2]]
            if not all(pls):
                print("tramo %d paralelo [%s]: playlist ilegible"
                      % (i, etiqueta))
                continue
            seg_dur = pls[0]["seg_dur"] or 5.0
            n = max(1, int(math.ceil((fin_s - ini_s) / seg_dur)))
            sq0 = pls[0]["sq0"]
            sq_ult = min(p["sq_ultimo"] for p in pls)
            # Ancla en el borde: sq_ultimo es ~ahora.
            dur_actual = (sq_ult + 1) * seg_dur
            sq_ini = sq_ult - int(round(
                (dur_actual - ini_s) / seg_dur))
            print("tramo %d paralelo [%s]: ini_s=%s fin_s=%s "
                  "sq_ini_calc=%d sq0=%d sq_ultimo=%d "
                  "dur_actual=%.0fs"
                  % (i, etiqueta, ini_s, fin_s, sq_ini, sq0,
                     sq_ult, dur_actual))
            if sq_ini > sq_ult + n + 24:
                print("tramo %d paralelo [%s]: sq_ini=%d muy por "
                      "delante del ultimo visible %d; "
                      "base descartada"
                      % (i, etiqueta, sq_ini, sq_ult))
                continue
            if sq_ini < sq_ult:
                # ¿El tramo pedido sigue en la ventana DVR?
                viejo = _sq_mas_viejo_dvr(
                    pls[0]["plantilla"], max(0, sq_ini), sq_ult)
                if sq_ini < viejo:
                    # Ya salio del DVR (o es de antes del
                    # ingest): tramo completo mas fresco.
                    sq_ini = max(viejo, sq_ult - n + 1)
                    print("tramo %d paralelo [%s]: el tramo "
                          "pedido ya salio del DVR (mas viejo "
                          "disponible sq=%d); se baja el tramo "
                          "completo mas fresco desde sq=%d"
                          % (i, etiqueta, viejo, sq_ini))
            sq_ini = max(0, sq_ini)
            # Contiguidad entre tramos del mismo trabajo: si
            # el remapeo (o un ini_s repetido) cae sobre lo ya
            # bajado, seguir desde el segmento siguiente y
            # esperar lo futuro, sin repetir momentos.
            ruta_estado = os.path.join(trabajo,
                                       ".paralelo_ultimo_sq")
            try:
                with open(ruta_estado, encoding="utf-8") as f:
                    ultimo_bajado = int(f.read().strip())
            except Exception:
                ultimo_bajado = -1
            if sq_ini <= ultimo_bajado:
                sq_ini = ultimo_bajado + 1
                print("tramo %d paralelo [%s]: siguiendo "
                      "contiguo desde sq=%d (sin repetir)"
                      % (i, etiqueta, sq_ini))
            print("tramo %d paralelo [%s]: %d segmentos x2 desde "
                  "sq=%d (64 conexiones)"
                  % (i, etiqueta, n, sq_ini))
            os.makedirs(carpeta, exist_ok=True)
            total_bytes = [0]
            t0 = time.time()

            def bajar(tarea):
                pista, k = tarea
                destino = os.path.join(
                    carpeta, "%s-%05d.ts" % (pista, k))
                if os.path.exists(destino) and os.path.getsize(destino) > 0:
                    return os.path.getsize(destino)
                plantilla = pls[0 if pista == "v" else 1]["plantilla"]
                u = re.sub(r"/sq/\d+/", "/sq/%d/" % (sq_ini + k),
                           plantilla)
                datos = _bajar_url_bytes(u, timeout=90)
                if not datos:
                    raise IOError("segmento vacio %s-%d" % (pista, k))
                with open(destino, "wb") as f:
                    f.write(datos)
                return len(datos)

            pendientes = [(p, k) for k in range(n) for p in ("v", "a")]
            # Lo que ya paso se baja en paralelo; lo que falta por
            # salir en el live se espera y se baja segun aparece.
            while pendientes:
                sq_ultimo = min(p["sq_ultimo"] for p in pls)
                listos = [t for t in pendientes
                          if sq_ini + t[1] <= sq_ultimo]
                if listos:
                    with ThreadPoolExecutor(max_workers=64) as ex:
                        for nb in ex.map(bajar, listos):
                            total_bytes[0] += nb
                    pendientes = [t for t in pendientes
                                  if t not in listos]
                    mb = total_bytes[0] / 1048576.0
                    print("tramo %d paralelo: %.1f MiB en %.0fs "
                          "(%.2f MiB/s), faltan %d segmentos"
                          % (i, mb, time.time() - t0,
                             mb / max(1, time.time() - t0),
                             len(pendientes) // 2))
                if pendientes:
                    if time.time() - t0 > 1500:
                        raise IOError("espera de segmentos agotada")
                    time.sleep(5)
                    pls = [_playlist_hls(u) for u in urls[:2]]
                    if not all(pls):
                        raise IOError("playlist se perdio esperando")
            # Remuxear directo desde la lista de segmentos (sin
            # concatenar copias en disco: ocuparia el triple).
            listas = {}
            for pista in ("v", "a"):
                ruta_lista = os.path.join(carpeta, pista + ".txt")
                with open(ruta_lista, "w", encoding="utf-8") as f:
                    for k in range(n):
                        ruta_seg = os.path.join(
                            carpeta, "%s-%05d.ts" % (pista, k))
                        # En Windows las rutas llevan \ y el
                        # demuxer concat de ffmpeg las lee como
                        # escapes: el remux falla y se caia a la
                        # via vieja. Con / funciona en ambos.
                        ruta_seg = ruta_seg.replace("\\", "/")
                        ruta_seg = ruta_seg.replace("'", "'\\''")
                        f.write("file '%s'\n" % ruta_seg)
                listas[pista] = ruta_lista
            dest = os.path.join(trabajo, "chunk-%03d.mp4" % i)
            r = correr(["ffmpeg", "-y", "-v", "error",
                        "-fflags", "+genpts",
                        "-f", "concat", "-safe", "0",
                        "-i", listas["v"],
                        "-f", "concat", "-safe", "0",
                        "-i", listas["a"],
                        "-map", "0:v:0", "-map", "1:a:0",
                        "-c", "copy", "-movflags", "+faststart",
                        dest], timeout=600)
            if r.returncode != 0 or not os.path.exists(dest):
                print("tramo %d paralelo [%s]: remux fallo rc=%s: %s"
                      % (i, etiqueta, r.returncode,
                         (r.stderr or "")[-300:].strip()))
                continue
            # Verificar duracion y pistas antes de darlo por bueno.
            pr = correr(["ffprobe", "-v", "error", "-show_entries",
                         "format=duration:stream=codec_type",
                         "-of", "json", dest], timeout=120)
            info = json.loads(pr.stdout or "{}")
            dur = float(info.get("format", {}).get("duration") or 0)
            tipos = [s.get("codec_type")
                     for s in info.get("streams", [])]
            esperado = fin_s - ini_s
            if dur < esperado * 0.85 or "video" not in tipos \
                    or "audio" not in tipos:
                print("tramo %d paralelo [%s]: verificacion mala "
                      "(dur=%.0fs esperado=%ds pistas=%s)"
                      % (i, etiqueta, dur, esperado, tipos))
                continue
            mb = os.path.getsize(dest) / 1048576.0
            print("tramo %d bajado EN PARALELO: %.1f MiB en %.0fs "
                  "(%.2f MiB/s), duracion %.0fs"
                  % (i, mb, time.time() - t0,
                     mb / max(1, time.time() - t0), dur))
            shutil.rmtree(carpeta, ignore_errors=True)
            try:
                with open(ruta_estado, "w", encoding="utf-8") as f:
                    f.write(str(sq_ini + n - 1))
            except Exception:
                pass
            return dest
        except Exception as e:
            codigo = getattr(e, "code", None)
            print("tramo %d paralelo [%s] fallo: %s%s"
                  % (i, etiqueta,
                     ("HTTP %s " % codigo) if codigo else "",
                     str(e)[:200]))
            shutil.rmtree(carpeta, ignore_errors=True)
            continue
    return None

def descargar_tramo(url, trabajo, ini_s, fin_s, i):
    """Baja UN tramo de un live (de ini_s a fin_s, en segundos).
    v27: primero la via paralela (64 conexiones); si falla, la
    via vieja de yt-dlp --download-sections como respaldo."""
    ruta = _descargar_tramo_paralelo(url, trabajo, ini_s, fin_s, i)
    if ruta:
        return ruta
    print("tramo %d: cayendo a la via vieja (una conexion)" % i)
    return _descargar_tramo_viejo(url, trabajo, ini_s, fin_s, i)

def _descargar_tramo_viejo(url, trabajo, ini_s, fin_s, i):
    """Baja UN tramo de un live (de ini_s a fin_s, en segundos).
    Devuelve la ruta del archivo o None si el tramo aun no existe.
    La descarga se ve en vivo (barra de progreso)."""
    sec = "*%s-%s" % (_hms(ini_s), _hms(fin_s))
    dest = os.path.join(trabajo, "chunk-%03d.%%(ext)s" % i)
    bases = [["--cookies-from-browser", "brave"]]
    c = _cookies()
    if c:
        bases.append(["--cookies", c])
    bases.append([])
    for extra in bases:
        try:
            correr(["yt-dlp", "--no-playlist", "--no-warnings"] + _ssl() + extra +
                   ["--download-sections", sec,
                    "-f", "bv*[height<=1080]+ba/b[height<=1080]/b",
                    "--concurrent-fragments", "64",
                    "--merge-output-format", "mp4",
                    "-o", dest, url], timeout=1500, vivo=True)
        except Exception as e:
            print("tramo %d se quedo pegado: %s" % (i, str(e)[:80]))
            continue
        for n in os.listdir(trabajo):
            if n.startswith("chunk-%03d." % i) and n.count(".") == 1 and not n.endswith(".part"):
                ruta = os.path.join(trabajo, n)
                print("tramo %d bajado: %s (%d bytes)" % (i, n, os.path.getsize(ruta)))
                return ruta
        print("tramo %d: sin archivo" % i)
    return None

def guardar_resultado(salida_dir, url, clips, dur_total, terminado=False):
    resultado = {"ok": True, "url": url, "terminado": terminado,
                 "duracion_total": int(dur_total) if dur_total else 0,
                 "clips": clips}
    with open(os.path.join(salida_dir, "resultado.json"), "w",
              encoding="utf-8") as f:
        json.dump(resultado, f, ensure_ascii=False, indent=1)

def subir_a_github(salida_dir, job, subidos):
    """Sube el resultado.json y los clips NUEVOS al release
    nube-<job> (lo crea si no existe). Best-effort: si gh no
    esta o falla, solo avisa y el .bat lo intenta al final."""
    import shutil
    if not shutil.which("gh"):
        print("sin gh, no se sube nada todavia")
        return
    nuevos = []
    for n in sorted(os.listdir(salida_dir)):
        if n == "resultado.json" or (n.startswith("clip-") and (n.endswith(".mp4") or n.endswith(".jpg"))):
            if n == "resultado.json" or n not in subidos:
                nuevos.append(os.path.join(salida_dir, n))
    if not nuevos:
        return
    try:
        r = correr(["gh", "release", "view", "nube-" + job,
                    "--repo", "chipeoclip/chipeo-clip"], timeout=60)
        if r.returncode != 0:
            correr(["gh", "release", "create", "nube-" + job] + nuevos +
                   ["--repo", "chipeoclip/chipeo-clip",
                    "--title", "Clips " + job,
                    "--notes", "Clips automaticos del live, de 10 en 10 minutos"],
                   timeout=600)
        else:
            correr(["gh", "release", "upload", "nube-" + job] + nuevos +
                   ["--repo", "chipeoclip/chipeo-clip", "--clobber"],
                   timeout=600)
        for n in nuevos:
            subidos.add(os.path.basename(n))
        print("subido a nube-" + job + ":", len(nuevos), "archivos")
    except Exception as e:
        print("no se pudo subir a GitHub:", str(e)[:150])

_WHISPER = None
_WHISPER_FALLO = False

def _modelo_whisper():
    """Carga faster-whisper (modelo base) una sola vez por corrida.
    Si no esta instalado, intenta instalarlo con pip; si no se
    puede (o no baja el modelo), devuelve None: el clip sale sin
    subtitulos, nunca se pierde el clip."""
    global _WHISPER, _WHISPER_FALLO
    if _WHISPER is not None:
        return _WHISPER
    if _WHISPER_FALLO:
        return None
    try:
        from faster_whisper import WhisperModel
    except Exception:
        # v19: dos intentos de instalacion (el segundo sin cache,
        # que a veces falla en Windows). Si ninguno funciona, los
        # clips salen sin subtitulos pero nunca se pierden.
        instalado = False
        for args_extra in ([], ["--no-cache-dir"]):
            try:
                print("instalando faster-whisper para los subtitulos...")
                correr([sys.executable, "-m", "pip", "install", "-q",
                        "--disable-pip-version-check"] + args_extra +
                       ["faster-whisper"], timeout=600)
                from faster_whisper import WhisperModel
                instalado = True
                break
            except Exception as e:
                print("intento de instalar faster-whisper fallo:",
                      str(e)[:120])
        if not instalado:
            print("AVISO: sin faster-whisper los clips saldran SIN "
                  "subtitulos. Revisar la conexion o instalar a mano: "
                  "pip install faster-whisper")
            _WHISPER_FALLO = True
            return None
    try:
        print("cargando modelo Whisper base (solo la primera vez)...")
        _WHISPER = WhisperModel("base", device="cpu",
                                compute_type="int8", cpu_threads=2,
                                num_workers=1)
    except Exception as e:
        print("no se pudo cargar Whisper:", str(e)[:150])
        _WHISPER_FALLO = True
        return None
    return _WHISPER

def _ass_tiempo(s):
    s = max(0.0, float(s))
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    sec = s % 60
    return "%d:%02d:%05.2f" % (h, m, sec)

def _agrupar_palabras(palabras, max_chars=80, max_dur=4.0, max_gap=0.8):
    """Agrupa las palabras en eventos de subtitulo: se corta cuando
    hay una pausa, cuando el texto pasa de max_chars o cuando el
    evento pasa de max_dur segundos."""
    eventos = []
    cur = []
    for w in palabras:
        if cur:
            gap = w["start"] - cur[-1]["end"]
            texto = " ".join(x["text"] for x in cur)
            dur = w["end"] - cur[0]["start"]
            if (gap > max_gap or len(texto) + 1 + len(w["text"]) > max_chars
                    or dur > max_dur):
                eventos.append(cur)
                cur = []
        cur.append(w)
    if cur:
        eventos.append(cur)
    return eventos

def transcribir_ass(fuente, ini, fin, trabajo, numero, formato):
    """Transcribe el audio de [ini, fin] con faster-whisper y
    escribe un .ass MAQUINA DE ESCRIBIR + KARAOKE (v21) con los
    tiempos relativos al clip (0 = inicio del clip). El audio
    no se mueve (AUDIO_ADELANTO_S = 0), asi que los tiempos van
    tal cual salen de la transcripcion. Un evento por LETRA:
    el texto sale letra por letra segun hablan, la palabra
    activa se escribe en amarillo y con leve zoom a 112%, las
    ya dichas quedan en blanco/100% y las futuras invisibles.
    Devuelve la ruta del .ass o None si no se pudo (sin
    subtitulos, el clip sale igual)."""
    modelo = _modelo_whisper()
    if modelo is None:
        return None
    try:
        import numpy as np
        wavp = os.path.join(trabajo, "subs-%03d.wav" % numero)
        correr(["ffmpeg", "-y", "-v", "error", "-ss", str(ini),
                "-i", fuente, "-t", str(fin - ini),
                "-vn", "-ac", "1", "-ar", "16000", wavp], timeout=300)
        import wave as _wave
        w = _wave.open(wavp, "rb")
        n = w.getnframes()
        crudo = w.readframes(n)
        w.close()
        try:
            os.remove(wavp)
        except Exception:
            pass
        audio = np.frombuffer(crudo, dtype="<i2").astype(np.float32) / 32768.0
        if len(audio) < 1600:
            return None
        segmentos, _ = modelo.transcribe(audio, language="es", beam_size=5,
                                        vad_filter=True, word_timestamps=True)
        palabras = []
        for seg in segmentos:
            for w in (seg.words or []):
                if not w.word.strip():
                    continue
                t0 = max(0.0, w.start - AUDIO_ADELANTO_S)
                t1 = max(t0 + 0.05, w.end - AUDIO_ADELANTO_S)
                palabras.append({"start": t0, "end": t1,
                                 "text": w.word.strip()})
        if not palabras:
            return None
        if formato == "horizontal":
            ancho, alto = 1280, 720
            fuente_px, margen_v = SUBS_FUENTE_H, SUBS_MARGEN_H
        else:
            ancho, alto = 1080, 1920
            fuente_px, margen_v = SUBS_FUENTE_V, SUBS_MARGEN_V
        eventos = _agrupar_palabras(palabras)
        lineas = []
        lineas.append("[Script Info]")
        lineas.append("ScriptType: v4.00+")
        lineas.append("PlayResX: %d" % ancho)
        lineas.append("PlayResY: %d" % alto)
        lineas.append("WrapStyle: 0")
        lineas.append("ScaledBorderAndShadow: yes")
        lineas.append("")
        lineas.append("[V4+ Styles]")
        lineas.append("Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding")
        lineas.append("Style: Default,Arial,%d,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,3,2,2,40,40,%d,1"
                      % (fuente_px, margen_v))
        lineas.append("")
        lineas.append("[Events]")
        lineas.append("Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text")
        n_ev = 0
        for ev in eventos:
            t0 = ev[0]["start"]
            t1 = ev[-1]["end"]
            if t1 - t0 < 0.6:
                t1 = t0 + 0.6
            # v21 MAQUINA DE ESCRIBIR + KARAOKE: UN evento por
            # LETRA (logica portada del pipeline probado en el
            # re-proceso de clips). Cada evento muestra toda la
            # linea del grupo: las palabras ya dichas en blanco,
            # la palabra activa escribiendose letra por letra en
            # amarillo + 112% (letras tecleadas en amarillo, las
            # que faltan invisibles con \alpha) y las palabras
            # futuras invisibles. Cada evento dura de su letra a
            # la siguiente (la ultima, hasta fin del grupo). Al
            # pasar a la siguiente palabra, la anterior queda en
            # blanco/normal. El tiempo de cada palabra se reparte
            # entre sus letras por interpolacion lineal. \k no
            # sirve (deja la palabra amarilla para siempre) ni
            # \t (libass lo aplica a toda la linea).
            letras = []
            for wi, w in enumerate(ev):
                txt = w["text"]
                n = len(txt)
                if n == 0:
                    continue
                dur = (w["end"] - w["start"]) / n
                for k in range(n):
                    letras.append((wi, k, w["start"] + k * dur,
                                   w["start"] + (k + 1) * dur))
            for pos, (wi, k, ini, _fin) in enumerate(letras):
                fin = letras[pos + 1][2] if pos + 1 < len(letras) else t1
                if fin <= ini:
                    fin = ini + 0.05
                partes = []
                for j, w in enumerate(ev):
                    txt = w["text"]
                    esc = (txt.replace("\\", "\\\\")
                              .replace("{", "\\{")
                              .replace("}", "\\}"))
                    if j < wi:
                        partes.append(esc)
                    elif j == wi:
                        pre = txt[:k + 1]
                        suf = txt[k + 1:]
                        pre_e = (pre.replace("\\", "\\\\")
                                    .replace("{", "\\{")
                                    .replace("}", "\\}"))
                        suf_e = (suf.replace("\\", "\\\\")
                                    .replace("{", "\\{")
                                    .replace("}", "\\}"))
                        parte = ("{\\1c&H0000FFFF&\\fscx112\\fscy112}%s"
                                 "{\\1c&H00FFFFFF&\\fscx100\\fscy100}"
                                 % pre_e)
                        if suf_e:
                            parte += "{\\alpha&HFF&}%s{\\alpha&H00&}" % suf_e
                        partes.append(parte)
                    else:
                        partes.append("{\\alpha&HFF&}%s{\\alpha&H00&}" % esc)
                texto = " ".join(partes)
                lineas.append("Dialogue: 0,%s,%s,Default,,0,0,0,,%s"
                              % (_ass_tiempo(ini), _ass_tiempo(fin), texto))
                n_ev += 1
        ruta = os.path.join(trabajo, "subs-%03d.ass" % numero)
        with open(ruta, "w", encoding="utf-8") as f:
            f.write("\n".join(lineas) + "\n")
        print("subtitulos listos: %d palabras, %d grupos, %d eventos"
              % (len(palabras), len(eventos), n_ev))
        return ruta
    except Exception as e:
        print("transcripcion fallo:", str(e)[:150])
        return None

def ruta_marca(cfg, trabajo):
    """La imagen de la marca de agua DEL USUARIO: (1) la que venga
    en el cfg (campo marca: ruta de archivo o data URL PNG), o
    (2) un marca.png junto al motor. Si no hay ninguna, None
    (el clip sale sin marca). NUNCA el logo de ChipeoClip."""
    import base64
    m = (cfg or {}).get("marca")
    if m:
        m = str(m).strip()
        if m.startswith("data:image"):
            try:
                b64 = m.split(",", 1)[1]
                ruta = os.path.join(trabajo, "marca.png")
                with open(ruta, "wb") as f:
                    f.write(base64.b64decode(b64))
                if os.path.getsize(ruta) > 100:
                    return ruta
            except Exception:
                pass
        elif os.path.isfile(m):
            return m
    base = os.path.dirname(os.path.abspath(__file__))
    cand = os.path.join(base, "marca.png")
    if os.path.isfile(cand):
        return cand
    return None

def _quemar_extras(clip, subs_ass, marca, marca_ancho):
    """Pasa 2: quema la marca de agua y/o los subtitulos en un clip
    ya cortado. El clip ya arranca en tiempo 0, asi los subtitulos
    caen donde deben (con la doble busqueda del corte, el filtro
    subtitles se desfasa, por eso va en esta segunda pasada).
    Re-codifica el video (CRF 18) y copia el audio sin tocarlo.
    Si algo falla, devuelve False y el clip original sigue intacto
    (sale sin extras, nunca se pierde el clip)."""
    tmp = clip + ".tmp.mp4"
    entradas = ["ffmpeg", "-y", "-v", "error", "-i", clip]
    if marca:
        entradas += ["-i", marca]
    partes = []
    v = "0:v"
    if marca:
        partes.append("[1:v]scale=%d:-1[wm]" % marca_ancho)
        partes.append("[%s][wm]overlay=W-w-%d:H-h-%d[v1]"
                      % (v, MARCA_MARGEN, MARCA_MARGEN))
        v = "v1"
    if subs_ass:
        nombre = os.path.basename(subs_ass)
        partes.append("[%s]subtitles='%s'[vout]" % (v, nombre))
        v = "vout"
    else:
        partes.append("[%s]null[vout]" % v)
    fc = ";".join(partes)
    kw = {}
    if subs_ass:
        kw["cwd"] = os.path.dirname(os.path.abspath(subs_ass))
    cmd = entradas + ["-filter_complex", fc,
                      "-map", "[vout]", "-map", "0:a",
                      "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                      "-c:a", "copy", "-movflags", "+faststart", tmp]
    r = correr(cmd, timeout=1200, **kw)
    if r.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp) > 1000:
        try:
            os.replace(tmp, clip)
        except Exception:
            try:
                os.remove(tmp)
            except Exception:
                pass
            return False
        return True
    try:
        os.remove(tmp)
    except Exception:
        pass
    return False

def guardar_bruto(chunk, trabajo, job, i, ini_s, fin_s):
    """Mueve un tramo ya procesado a la carpeta de brutos (junto a
    _trabajo, dentro de la carpeta del trabajo) y limpia los tramos
    mas viejos si se pasa del tope. Nunca rompe el flujo: si el
    movimiento falla, avisa y borra el tramo para no llenar el
    disco."""
    import shutil, time
    brutos = os.path.join(os.path.dirname(os.path.abspath(trabajo)), "brutos")
    try:
        os.makedirs(brutos, exist_ok=True)
    except Exception:
        pass
    fecha = time.strftime("%Y%m%d")
    nombre = "%s_%s_tramo%03d_min%d-%d.mp4" % (job, fecha, i,
                                              ini_s // 60, fin_s // 60)
    destino = os.path.join(brutos, nombre)
    try:
        shutil.move(chunk, destino)
        print("bruto guardado:", destino)
    except Exception as e:
        print("no se pudo guardar el bruto:", str(e)[:120])
        try:
            os.remove(chunk)
        except Exception:
            pass
        return
    limpiar_brutos(brutos)

def limpiar_brutos(brutos):
    """Borra los tramos mas viejos hasta volver bajo BRUTOS_MAX_GB."""
    try:
        tope = BRUTOS_MAX_GB * 1024 ** 3
        archivos = []
        total = 0
        for n in os.listdir(brutos):
            p = os.path.join(brutos, n)
            if os.path.isfile(p):
                try:
                    st = os.stat(p)
                    archivos.append((st.st_mtime, p, st.st_size))
                    total += st.st_size
                except Exception:
                    pass
        if total <= tope:
            return
        archivos.sort()
        for _, p, tam in archivos:
            if total <= tope:
                break
            try:
                os.remove(p)
                total -= tam
                print("bruto viejo borrado (tope):", os.path.basename(p))
            except Exception:
                pass
    except Exception as e:
        print("limpieza de brutos fallo:", str(e)[:120])

def _cortar_ffmpeg(fuente, ini, fin, vf, destino):
    """Un corte con ffmpeg: doble busqueda (rapida hasta 5 s
    antes y exacta desde ahi, el corte directo por keyframe
    desincroniza el audio en fuentes HLS/live) y re-muestreo
    que alinea el audio. Calidad: CRF 18, lanczos, audio
    AAC 192k. El audio NO se mueve (v21, AUDIO_ADELANTO_S = 0:
    sin atrim, sale pegado tal cual viene con el video; el
    atrim solo se aplicaria si el adelanto fuera mayor que 0).
    Devuelve True si el archivo quedo bien."""
    pre = max(0, ini - 5)
    af = "aresample=async=1:min_hard_comp=0.1"
    if AUDIO_ADELANTO_S > 0:
        af = ("atrim=start=%s,asetpts=PTS-STARTPTS,%s"
              % (AUDIO_ADELANTO_S, af))
    r = correr(["ffmpeg", "-y", "-v", "error",
                "-ss", str(pre), "-i", fuente,
                "-ss", str(ini - pre), "-t", str(fin - ini),
                "-vf", vf, "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "18", "-c:a", "aac", "-b:a", "192k",
                "-af", af,
                "-movflags", "+faststart", destino], timeout=1200)
    return r.returncode == 0 and os.path.exists(destino)

def cortar_un_clip(fuente, ini, fin, trabajo, formato, salida_dir, numero, base, punt, cat, subs="si", marca=None):
    """Corta UN clip (vertical u horizontal) de [ini, fin] de un
    archivo ya bajado, con el zoom en la persona, calidad de
    fuente hasta 4K y audio sincronizado. En vertical el
    recorte SIGUE a la persona durante todo el clip
    (seguir_persona); si el seguimiento no se puede aplicar,
    cae al recorte fijo de siempre. v18: si subs no es "no",
    transcribe el audio y quema los subtitulos; si hay marca
    (imagen del usuario), la quema abajo a la derecha; ambas
    cosas en una segunda pasada para que los subtitulos caigan
    en su tiempo. Devuelve la ficha del
    clip o None si el corte fallo."""
    nombre = "clip-%03d.mp4" % numero
    destino = os.path.join(salida_dir, nombre)
    crop_x = None
    crop_caja = None
    seguimiento = False
    vf = None
    vf_estatico = None
    if formato == "horizontal":
        vf = "scale=1280:720:flags=lanczos:force_original_aspect_ratio=increase,crop=1280:720"
    else:
        seg = seguir_persona(fuente, ini, fin, trabajo)
        if seg is None:
            vf = ("scale=1080:1920:flags=lanczos:force_original_aspect_ratio=increase,"
                  "crop=1080:1920")
        else:
            cw, ch, puntos, cx_med = seg
            crop_x = cx_med
            crop_caja = [puntos[0][1], puntos[0][2], cw, ch]
            if len(puntos) < 2:
                vf = "crop=%d:%d:%d:%d,scale=1080:1920:flags=lanczos" % (cw, ch, puntos[0][1], puntos[0][2])
            else:
                x_expr = _expr_interp(puntos, 1)
                y_expr = _expr_interp(puntos, 2)
                vf = "crop=%d:%d:'%s':'%s',scale=1080:1920:flags=lanczos" % (cw, ch, x_expr, y_expr)
                vf_estatico = "crop=%d:%d:%d:%d,scale=1080:1920:flags=lanczos" % (cw, ch, puntos[0][1], puntos[0][2])
                seguimiento = True
    ok = _cortar_ffmpeg(fuente, ini, fin, vf, destino)
    if not ok and vf_estatico:
        # El recorte con seguimiento fallo (expresion muy larga
        # o ffmpeg viejo): reintento con el recorte fijo en la
        # posicion inicial, para que el clip salga igual.
        print("seguimiento fallo en clip %d, reintentando fijo" % numero)
        ok = _cortar_ffmpeg(fuente, ini, fin, vf_estatico, destino)
        seguimiento = False
    if not ok:
        print("el corte del clip %d fallo" % numero)
        return None
    # --- v18: subtitulos y marca de agua (segunda pasada) ---
    subs_ass = None
    if str(subs).lower() not in ("no", "0", "false", ""):
        subs_ass = transcribir_ass(fuente, ini, fin, trabajo, numero, formato)
    if subs_ass or marca:
        ancho_marca = MARCA_ANCHO_V if formato != "horizontal" else MARCA_ANCHO_H
        if _quemar_extras(destino, subs_ass, marca, ancho_marca):
            print("clip %d: extras quemados (subs=%s, marca=%s)"
                  % (numero, bool(subs_ass), bool(marca)))
        else:
            print("clip %d: no se pudieron quemar los extras, sale sin ellos"
                  % numero)
    if subs_ass:
        try:
            os.remove(subs_ass)
        except Exception:
            pass
    correr(["ffmpeg", "-y", "-v", "error", "-ss", "1", "-i", destino,
            "-frames:v", "1", "-q:v", "3",
            os.path.join(salida_dir, "clip-%03d.jpg" % numero)],
           timeout=120)
    return {
        "archivo": nombre,
        "foto": "clip-%03d.jpg" % numero,
        "inicio": base + ini, "fin": base + fin,
        "duracion": fin - ini,
        "rango": "%s–%s" % (fmt(base + ini), fmt(base + fin)),
        "punt": punt,
        "crop_x": crop_x,
        "crop": crop_caja,
        "seguimiento": seguimiento,
        "categoria": cat,
    }

def inicio_preciso(energia, centro, a, dur_total, dur):
    """El clip arranca donde EMPIEZA el momento fuerte (no 30 s
    antes): se camina hacia atras desde el pico mientras la
    energia siga alta, y se arranca 5 s antes de ese inicio.
    Asi el momento cae al principio del clip, no a la mitad."""
    n = len(energia)
    if n == 0:
        return max(a, centro - dur // 3)
    centro = max(0, min(centro, n - 1))
    pico = max(energia)
    media = sum(energia) / n
    umbral = media + 0.25 * max(0.0, pico - media)
    i = centro
    while i > 0 and i > centro - 60 and energia[i - 1] > umbral:
        i -= 1
    ini = max(a, i - 5)
    ini = max(ini, centro - dur + 10)
    ini = min(ini, centro)
    ini = min(ini, max(a, int(dur_total) - dur))
    return max(a, ini)

def procesar_tramo(fuente, trabajo, salida_dir, cfg, clips, numero, base, etiqueta=""):
    """Corta los clips de UN tramo (archivo ya bajado) y los agrega
    a `clips`. `base` es el segundo del live donde empieza este
    tramo: los tiempos del clip en el resultado son globales
    (base + local), y el corte con ffmpeg usa el tiempo local.
    Devuelve (numero, duracion_del_tramo).
    v32: va cantando el por ciento del tramo/video y suma cada
    clip al contador de clips sacados."""
    por_ciclo = int(cfg.get("clips", 3))
    intervalo = int(cfg.get("intervalo", 5)) * 60
    dur_min = int(cfg.get("durmin", 25))
    dur_max = int(cfg.get("durmax", 50))
    formato = cfg.get("formato", "vertical")
    marca = ruta_marca(cfg, trabajo)
    subs = cfg.get("subs", "si")
    # v19: si en el tramo anterior fallo instalar/cargar Whisper
    # (sin internet, pip roto...), reintentarlo en este tramo en
    # vez de dejar los subtitulos apagados todo el live.
    global _WHISPER_FALLO
    _WHISPER_FALLO = False
    pr = correr(["ffprobe", "-v", "error", "-show_entries",
                 "format=duration", "-of", "json", fuente])
    dur_total = float(json.loads(pr.stdout)["format"]["duration"])
    energia = energia_por_segundo(fuente, trabajo)
    t = 0
    while t < dur_total:
        a, b = t, min(t + intervalo, int(dur_total))
        if b - a >= max(10, dur_min // 2):
            centros = []
            s = a
            while s < b:
                e = min(s + 10, b)
                centros.append((sum(energia[s:e]) / max(1, e - s), s))
                s = e
            centros.sort(reverse=True)
            hechos = []
            for _, centro in centros:
                if len(hechos) >= por_ciclo:
                    break
                dur = min(dur_max, max(dur_min, 90))
                ini = inicio_preciso(energia, centro, a, dur_total, dur)
                fin = ini + dur
                if any(not (fin <= h[0] - 5 or ini >= h[1] + 5) for h in hechos):
                    continue
                hechos.append((ini, fin))
                numero += 1
                clip = cortar_un_clip(fuente, ini, fin, trabajo, formato,
                                      salida_dir, numero, base,
                                      puntuar(energia, ini, fin),
                                      cfg.get("cat", "general"),
                                      subs=subs, marca=marca)
                if clip:
                    clips.append(clip)
                    _registrar_clip(clip.get("duracion"))
                    progreso(min(99, 100.0 * b / max(1, dur_total)),
                             etiqueta or ("minuto %d de %d"
                                          % (b // 60, int(dur_total) // 60)))
        t += intervalo
    progreso(100, etiqueta)
    return numero, dur_total

def main_manual(url, cfg, salida_dir, trabajo):
    """Un clip MANUAL: baja SOLO el pedazo [ini, fin] que el
    usuario marco en la pagina y lo corta como un solo clip
    vertical. Es rapido (1-2 minutos) y el vigilante lo
    procesa antes que los automaticos."""
    ini = float(cfg.get("manual_ini", 0))
    fin = float(cfg.get("manual_fin", 0))
    if fin - ini < 3:
        fin = ini + 3
    if fin - ini > 300:
        fin = ini + 300
    print("CLIP MANUAL: %s-%s" % (fmt(ini), fmt(fin)))
    progreso(5, "clip manual: bajando el pedazo")
    fuente = descargar_tramo(url, trabajo, ini, fin, 0)
    if not fuente:
        raise RuntimeError("no se pudo bajar el pedazo manual")
    clip = cortar_un_clip(fuente, 0, fin - ini, trabajo,
                          cfg.get("formato", "vertical"),
                          salida_dir, 1, ini, 95,
                          cfg.get("cat", "general"),
                          subs=cfg.get("subs", "si"),
                          marca=ruta_marca(cfg, trabajo))
    clips = [clip] if clip else []
    if clip:
        _registrar_clip(clip.get("duracion"))
    progreso(100, "clip manual listo")
    guardar_resultado(salida_dir, url, clips, fin - ini, True)
    print("LISTO MANUAL: %d clips" % len(clips))

# ============================================================
#  v35: ACTUALIZACION ENTRE TRAMOS DEL LIVE
#  ----------------------------------------------------------
#  Antes la actualizacion solo entraba ENTRE TRABAJOS: con un
#  live de horas corriendo, el vigilante quedaba bloqueado
#  dentro del motor y una version nueva (ej. v34 canciones en
#  paralelo) nunca entraba y la musica nunca empezaba.
#  Ahora, al cerrar CADA tramo de 10 min, el motor mira si hay
#  version nueva en el repo. Si la hay, guarda el estado en
#  reanudar.json (tramo siguiente, base, clips ya sacados) y
#  sale con codigo 75. El vigilante ve el 75, baja la version
#  nueva, se reinicia solo (el .bat lo reabre) y reanuda el
#  mismo live donde iba: los clips ya subidos no se repiten
#  (resultado.json + contiguidad .paralelo_ultimo_sq) y el
#  hilo de canciones del vigilante nuevo toma la musica en
#  paralelo aunque el live siga.
# ============================================================
CODIGO_ACTUALIZAR = 75
_URL_VERSION = ("https://raw.githubusercontent.com/"
                "chipeoclip/chipeo-clip/main/motor_version.txt")

def _version_local_motor():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "motor_version.txt"), encoding="utf-8") as f:
            return int(f.read().strip())
    except Exception:
        return 0

def _version_remota_motor():
    """Numero de version en el repo, o None si no se pudo ver.
    Nunca rompe el live: cualquier fallo devuelve None."""
    try:
        import urllib.request
        req = urllib.request.Request(_URL_VERSION,
                                     headers={"User-Agent": "ChipeoClip"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return int(r.read().decode("utf-8").strip())
    except Exception:
        return None

def _guardar_reanudar(salida_dir, url, base_s, tramo_i, numero,
                      version_intentada):
    estado = {"url": url, "base_s": int(base_s),
              "tramo_i": int(tramo_i), "numero": int(numero),
              "actualizacion_intentada": version_intentada}
    tmp = os.path.join(salida_dir, "reanudar.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(estado, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(salida_dir, "reanudar.json"))

def _cargar_reanudar(salida_dir, url):
    """Estado guardado al salir por actualizacion, o None.
    Solo vale si es del mismo live (misma url)."""
    try:
        with open(os.path.join(salida_dir, "reanudar.json"),
                  encoding="utf-8") as f:
            estado = json.load(f)
        if estado.get("url") != url:
            return None
        return estado
    except Exception:
        return None

def _borrar_reanudar(salida_dir):
    try:
        os.remove(os.path.join(salida_dir, "reanudar.json"))
    except Exception:
        pass

def _salir_por_actualizacion(salida_dir, url, base_s, tramo_i,
                             numero, intentada_previa):
    """Si hay motor nuevo en el repo, guarda el estado y sale
    con CODIGO_ACTUALIZAR pa' que el vigilante se actualice y
    reanude. Si esa misma version ya se intento y no entro
    (fallo la bajada), no vuelve a salir por ella: el live
    sigue con la version actual, sin bucle de reinicios."""
    remota = _version_remota_motor()
    if remota is None or remota <= _version_local_motor():
        return
    if intentada_previa == remota:
        print("hay motor v%d pero ya se intento y no entro; "
              "sigo con v%d" % (remota, _version_local_motor()))
        return
    print("HAY MOTOR NUEVO v%d (estoy en v%d): guardo el live "
          "en el tramo %d y salgo pa' actualizar entre tramos"
          % (remota, _version_local_motor(), tramo_i))
    _guardar_reanudar(salida_dir, url, base_s, tramo_i, numero, remota)
    sys.exit(CODIGO_ACTUALIZAR)

def main_live(url, cfg, salida_dir, trabajo):
    """Un live se guarda de 10 en 10 minutos: se baja cada tramo,
    se le sacan sus clips en cuanto sale, se suben al release y
    el tramo se GUARDA en la carpeta de brutos (para no llenar el
    disco, los mas viejos se borran solos al pasar el tope).
    Sigue hasta que el live termina o lo paran con Ctrl+C."""
    import time
    job = os.path.basename(os.path.normpath(salida_dir))
    clips = []
    numero = 0
    subidos = set()
    # v22: primer tramo desde el momento en que el usuario le
    # dio a Empezar (desde_seg/desde_ahora); sin marca, desde 0.
    base_s = _inicio_desde_ahora(url, cfg)
    i = 0
    reintentos = 0
    # v35: reanudar tras actualizar entre tramos. Los clips ya
    # sacados se leen de resultado.json y los archivos que ya
    # estan en la carpeta se marcan subidos (se subieron al
    # cerrar cada tramo): nada se repite.
    intentada_previa = None
    estado = _cargar_reanudar(salida_dir, url)
    if estado:
        base_s = int(estado.get("base_s", base_s))
        i = int(estado.get("tramo_i", 0))
        numero = int(estado.get("numero", 0))
        intentada_previa = estado.get("actualizacion_intentada")
        try:
            with open(os.path.join(salida_dir, "resultado.json"),
                      encoding="utf-8") as f:
                clips = json.load(f).get("clips") or []
        except Exception:
            clips = []
        for n in os.listdir(salida_dir):
            if n.startswith("clip-") and (n.endswith(".mp4")
                                          or n.endswith(".jpg")):
                subidos.add(n)
                try:
                    numero = max(numero, int(n[5:8]))
                except Exception:
                    pass
        print("REANUDANDO live tras actualizacion: tramo %d, "
              "%d clips ya sacados, base %ds" % (i, len(clips), base_s))
    while True:
        ini_s = base_s + i * 600
        fin_s = ini_s + 600
        dur = _duracion(url)
        if dur is not None and dur != "LIVE":
            if ini_s >= int(dur):
                print("LIVE TERMINADO: %d clips" % len(clips))
                _borrar_reanudar(salida_dir)
                return
            chunk = descargar_tramo(url, trabajo, ini_s, int(dur), i)
            if chunk:
                numero, _ = procesar_tramo(chunk, trabajo, salida_dir, cfg, clips, numero, ini_s, etiqueta="live, tramo %d (min %d-%d)" % (i, ini_s // 60, fin_s // 60))
                guardar_resultado(salida_dir, url, clips, dur, True)
                subir_a_github(salida_dir, job, subidos)
                guardar_bruto(chunk, trabajo, job, i, ini_s, int(dur))
            print("LIVE TERMINADO: %d clips" % len(clips))
            _borrar_reanudar(salida_dir)
            return
        chunk = descargar_tramo(url, trabajo, ini_s, fin_s, i)
        if chunk is None:
            reintentos += 1
            if reintentos >= 5:
                print("sin mas tramos, cerrando con %d clips" % len(clips))
                guardar_resultado(salida_dir, url, clips, fin_s, True)
                _borrar_reanudar(salida_dir)
                return
            _salir_por_actualizacion(salida_dir, url, base_s, i,
                                     numero, intentada_previa)
            print("tramo %d aun no listo, esperando 120s..." % i)
            time.sleep(120)
            continue
        d = 0
        try:
            pr = correr(["ffprobe", "-v", "error", "-show_entries",
                         "format=duration", "-of", "json", chunk])
            d = float(json.loads(pr.stdout)["format"]["duration"])
        except Exception:
            pass
        if d < 540:
            reintentos += 1
            if reintentos >= 5:
                print("tramo %d corto (%.0fs), se procesa igual" % (i, d))
                numero, _ = procesar_tramo(chunk, trabajo, salida_dir, cfg, clips, numero, ini_s, etiqueta="live, tramo %d (min %d-%d)" % (i, ini_s // 60, fin_s // 60))
                guardar_resultado(salida_dir, url, clips, fin_s)
                subir_a_github(salida_dir, job, subidos)
                guardar_bruto(chunk, trabajo, job, i, ini_s, fin_s)
                i += 1
                reintentos = 0
                _salir_por_actualizacion(salida_dir, url, base_s, i,
                                         numero, intentada_previa)
                continue
            _salir_por_actualizacion(salida_dir, url, base_s, i,
                                     numero, intentada_previa)
            print("tramo %d corto (%.0fs), esperando 120s..." % (i, d))
            time.sleep(120)
            continue
        reintentos = 0
        numero, _ = procesar_tramo(chunk, trabajo, salida_dir, cfg, clips, numero, ini_s, etiqueta="live, tramo %d (min %d-%d)" % (i, ini_s // 60, fin_s // 60))
        guardar_resultado(salida_dir, url, clips, fin_s)
        subir_a_github(salida_dir, job, subidos)
        guardar_bruto(chunk, trabajo, job, i, ini_s, fin_s)
        print("TRAMO %d LISTO: %d clips en total" % (i, len(clips)))
        i += 1
        # v35: entre tramos, si hay motor nuevo se actualiza solo.
        _salir_por_actualizacion(salida_dir, url, base_s, i,
                                 numero, intentada_previa)

# ============================================================
#  v33: MODO CANCIONES (video + cancion -> listo pa' YouTube)
#  ----------------------------------------------------------
#  Trabajo tipo «canciones»: en la PC del usuario coge las
#  canciones de la carpeta Drive sincronizada «musica» y el
#  video de «video para canciones», pega el video DESDE EL
#  PRINCIPIO hasta el final de cada cancion (bucle si el video
#  queda corto, corta lo que sobre), audio en calidad maxima
#  (copia si ya es AAC; si no, AAC 320k) y video SIN
#  recomprimir (copia directa: calidad original y rapidisimo;
#  solo se recomprime si la copia falla). Titulo:
#  «REMATERIZADA» + nombre de la cancion, recortando el final
#  si pasa de 100 caracteres. El video listo queda en la
#  carpeta de salida con su titulo en resultado.json, pa'
#  subirlo a YouTube a la lista «2k26 rematerizada».
#  Por defecto SOLO 1 de prueba (cfg cantidad); el usuario
#  decide si se sigue. La cancion NO se borra de Drive aqui:
#  eso va despues de confirmar la subida.
#  Activacion: trabajo en la cola con cfg {"tipo":"canciones"}
#  (url puede ir vacia) o cfg {"tipo":"canciones","cantidad":5,
#  "carpeta_musica":"...","carpeta_video":"..."}.
# ============================================================
_CANCION_AUDIO_EXT = (".mp3", ".m4a", ".aac", ".wav", ".flac",
                      ".ogg", ".opus", ".wma")
_CANCION_VIDEO_EXT = (".mp4", ".mov", ".mkv", ".webm", ".m4v")

def _buscar_carpeta_drive(nombre, cfg_ruta=None):
    """Encuentra una carpeta por nombre en el Drive sincronizado
    de la PC (o la ruta exacta que venga en el cfg)."""
    if cfg_ruta and os.path.isdir(cfg_ruta):
        return cfg_ruta
    env = os.environ.get("CHIPEO_" + nombre.upper().replace(" ", "_"))
    if env and os.path.isdir(env):
        return env
    base = os.path.dirname(os.path.abspath(__file__))
    casa = os.path.expanduser("~")
    raices = [base, casa,
              os.path.join(casa, "Google Drive"),
              os.path.join(casa, "Google Drive", "Mi unidad"),
              os.path.join(casa, "Mi unidad")]
    if os.name == "nt":
        for letra in "GHIJKLMNOPQRSTUVWXYZ":
            raices.append(letra + ":\\Mi unidad")
            raices.append(letra + ":\\Google Drive\\Mi unidad")
            raices.append(letra + ":\\")
    buscado = nombre.strip().lower()
    for raiz in raices:
        if not os.path.isdir(raiz):
            continue
        directa = os.path.join(raiz, nombre)
        if os.path.isdir(directa):
            return directa
        # Busqueda corta (2 niveles) pa' no barrer todo el disco.
        try:
            for n1 in os.listdir(raiz):
                p1 = os.path.join(raiz, n1)
                if not os.path.isdir(p1):
                    continue
                if n1.strip().lower() == buscado:
                    return p1
                try:
                    for n2 in os.listdir(p1):
                        if n2.strip().lower() == buscado and \
                                os.path.isdir(os.path.join(p1, n2)):
                            return os.path.join(p1, n2)
                except Exception:
                    continue
        except Exception:
            continue
    return None

def _duracion_archivo(ruta):
    try:
        pr = correr(["ffprobe", "-v", "error", "-show_entries",
                     "format=duration", "-of", "json", ruta])
        return float(json.loads(pr.stdout)["format"]["duration"])
    except Exception:
        return None

def _codec_audio(ruta):
    try:
        pr = correr(["ffprobe", "-v", "error", "-select_streams",
                     "a:0", "-show_entries", "stream=codec_name",
                     "-of", "json", ruta])
        return json.loads(pr.stdout)["streams"][0]["codec_name"]
    except Exception:
        return ""

def titulo_cancion(nombre_archivo):
    """«REMATERIZADA» + nombre sin extension; si pasa de 100
    caracteres (tope de YouTube) se recorta el FINAL."""
    base = os.path.splitext(os.path.basename(nombre_archivo))[0].strip()
    titulo = "REMATERIZADA " + base
    if len(titulo) > 100:
        titulo = titulo[:100].rstrip()
    return titulo

def _nombre_seguro(titulo):
    malos = '<>:"/\\|?*'
    return "".join("_" if c in malos else c for c in titulo).strip()

def _dims_video(ruta):
    try:
        pr = correr(["ffprobe", "-v", "error", "-select_streams",
                     "v:0", "-show_entries", "stream=width,height",
                     "-of", "json", ruta])
        s = json.loads(pr.stdout)["streams"][0]
        return int(s["width"]), int(s["height"])
    except Exception:
        return (0, 0)

def _pegar_cancion(video, cancion, destino, dur):
    """v37: salida 1080p SIEMPRE (nada de 4K pesado): si el
    video fuente pasa de 1080p se escala a 1080 de alto con
    libx264 CRF 20; si ya es <=1080p, copia directa. Audio
    calidad maxima. Video desde el principio, bucle si corto,
    cortado al final de la cancion."""
    audio_args = (["-c:a", "copy"] if _codec_audio(cancion) == "aac"
                  else ["-c:a", "aac", "-b:a", "320k"])
    w, h = _dims_video(video)
    if w > 1920 or h > 1080:
        intentos = [
            ["-vf", "scale=-2:1080", "-c:v", "libx264",
             "-preset", "fast", "-crf", "20", "-threads", "4",
             "-pix_fmt", "yuv420p"],
            ["-vf", "scale=-2:720", "-c:v", "libx264",
             "-preset", "fast", "-crf", "20", "-threads", "4",
             "-pix_fmt", "yuv420p"],
        ]
        modos = ["1080p", "720p"]
    else:
        intentos = [
            ["-c:v", "copy"],
            ["-vf", "scale=-2:min(1080\\,ih)", "-c:v", "libx264",
             "-preset", "fast", "-crf", "18", "-threads", "4",
             "-pix_fmt", "yuv420p"],
        ]
        modos = ["copia", "recomprimido"]
    for i, vargs in enumerate(intentos):
        cmd = (["ffmpeg", "-y", "-v", "error", "-threads", "4",  # v36: limite CPU, el live manda
                "-stream_loop", "-1", "-i", video,
                "-i", cancion,
                "-map", "0:v:0", "-map", "1:a:0",
                "-t", "%.3f" % dur] + vargs + audio_args +
               ["-movflags", "+faststart", destino])
        r = correr(cmd, timeout=3600)
        if r.returncode == 0 and os.path.exists(destino) \
                and os.path.getsize(destino) > 0:
            d = _duracion_archivo(destino)
            if d and abs(d - dur) <= 3.0:
                return modos[i]
            print("canciones: duracion salida %.1fs vs cancion %.1fs"
                  % (d or -1, dur))
        else:
            print("canciones: intento %d fallo: %s"
                  % (i + 1, (r.stderr or "")[-200:]))
    return None

def _error_canciones(salida_dir, lista, mensaje):
    """v34: nunca quedarse callado: el error va en resultado.json
    (el vigilante lo sube al release) pa' saber que paso."""
    print("CANCIONES ERROR:", mensaje)
    try:
        os.makedirs(salida_dir, exist_ok=True)
        with open(os.path.join(salida_dir, "resultado.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"ok": False, "tipo": "canciones",
                       "terminado": True, "lista": lista,
                       "error": mensaje, "canciones": []},
                      f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    return []

def main_canciones(cfg, salida_dir):
    import time as _time
    cantidad = max(1, int(cfg.get("cantidad", 1)))
    lista = cfg.get("lista") or "2k26 rematerizada"
    carpeta_musica = _buscar_carpeta_drive(
        "musica", cfg.get("carpeta_musica"))
    carpeta_video = _buscar_carpeta_drive(
        "video para canciones", cfg.get("carpeta_video"))
    print("MODO CANCIONES: %d de prueba, lista «%s»"
          % (cantidad, lista))
    print("  musica:", carpeta_musica or "NO ENCONTRADA")
    print("  video :", carpeta_video or "NO ENCONTRADO")
    if not carpeta_musica or not carpeta_video:
        faltan = []
        if not carpeta_musica:
            faltan.append("musica")
        if not carpeta_video:
            faltan.append("video para canciones")
        return _error_canciones(
            salida_dir, lista,
            "no encontre en esta PC la(s) carpeta(s) de Drive "
            "sincronizadas: " + ", ".join(faltan) +
            "; revisa que Google Drive este sincronizando")
    videos = sorted(os.path.join(carpeta_video, n)
                    for n in os.listdir(carpeta_video)
                    if n.lower().endswith(_CANCION_VIDEO_EXT))
    if not videos:
        return _error_canciones(
            salida_dir, lista,
            "la carpeta «video para canciones» no tiene video "
            "todavia en esta PC")
    video = videos[0]
    canciones = sorted(os.path.join(carpeta_musica, n)
                       for n in os.listdir(carpeta_musica)
                       if n.lower().endswith(_CANCION_AUDIO_EXT))
    if not canciones:
        return _error_canciones(
            salida_dir, lista,
            "la carpeta «musica» no tiene canciones en esta PC")
    try:
        with open(os.path.join(salida_dir, "resultado.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"ok": False, "tipo": "canciones",
                       "terminado": False, "lista": lista,
                       "error": None, "canciones": []},
                      f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    print("  video usado:", os.path.basename(video))
    print("  canciones en carpeta:", len(canciones))
    # v38: carpeta «canciones listas» DENTRO de «musica» (la
    # carpeta que hizo el usuario y que Drive ya sincroniza;
    # al lado, como en la v37, no sincronizaba y no se veia
    # en el telefono). Se crea si no existe: ahi queda cada
    # video listo pa' que Muse lo baje de Drive y lo suba
    # solo a YouTube, sin que el usuario este en la PC.
    carpeta_listas = cfg.get("carpeta_listas") or os.path.join(
        carpeta_musica, "canciones listas")
    try:
        os.makedirs(carpeta_listas, exist_ok=True)
    except Exception as e:
        print("  AVISO: no pude crear «canciones listas»:", e)
        carpeta_listas = None
    print("  canciones listas:", carpeta_listas or "NO DISPONIBLE")
    hechas = []
    for idx, cancion in enumerate(canciones[:cantidad]):
        dur = _duracion_archivo(cancion)
        if not dur:
            print("  salto (sin duracion):", os.path.basename(cancion))
            continue
        titulo = titulo_cancion(cancion)
        destino = os.path.join(salida_dir,
                               _nombre_seguro(titulo) + ".mp4")
        progreso(int(100.0 * idx / cantidad),
                 "cancion %d de %d: %s" % (idx + 1, cantidad, titulo[:50]))
        t0 = _time.time()
        modo = _pegar_cancion(video, cancion, destino, dur)
        if not modo:
            print("  FALLO:", titulo)
            continue
        seg = _time.time() - t0
        print("  LISTA (%s, %.1f s): %s" % (modo, seg, destino))
        # v38: copia atomica a Drive «musica/canciones listas»
        # (.tmp y renombrar al final: Drive no sincroniza un
        # archivo a medias).
        en_drive = None
        error_drive = None
        if carpeta_listas:
            try:
                import shutil as _sh
                destino_drive = os.path.join(
                    carpeta_listas, os.path.basename(destino))
                tmp_drive = destino_drive + ".tmp"
                _sh.copyfile(destino, tmp_drive)
                os.replace(tmp_drive, destino_drive)
                if os.path.getsize(destino_drive) == \
                        os.path.getsize(destino):
                    en_drive = os.path.basename(destino_drive)
                    print("  EN DRIVE «musica/canciones listas»:", en_drive)
                else:
                    error_drive = "copia a Drive incompleta"
            except Exception as e:
                error_drive = "copia a Drive fallo: %s" % e
                print("  AVISO Drive:", error_drive)
        hechas.append({"archivo": os.path.basename(destino),
                       "titulo": titulo, "lista": lista,
                       "duracion": round(dur, 1),
                       "cancion_origen": os.path.basename(cancion),
                       "modo": modo, "segundos_proceso": round(seg, 1),
                       "carpeta_drive": "musica/canciones listas",
                       "archivo_drive": en_drive,
                       "error_drive": error_drive})
    resultado = {"ok": bool(hechas), "tipo": "canciones",
                 "terminado": True, "lista": lista,
                 "canciones": hechas}
    with open(os.path.join(salida_dir, "resultado.json"), "w",
              encoding="utf-8") as f:
        json.dump(resultado, f, ensure_ascii=False, indent=1)
    progreso(100, "canciones listas: %d" % len(hechas))
    print("LISTO CANCIONES: %d video(s) en %s"
          % (len(hechas), salida_dir))
    return hechas

def main():
    import shutil
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        if os.name == "nt":
            raise RuntimeError("falta ffmpeg/ffprobe: lo baja hacer_clips.bat")
        print("falta ffmpeg/ffprobe en el servidor, instalando...")
        correr(["sudo", "apt-get", "update", "-qq"], timeout=300)
        correr(["sudo", "apt-get", "install", "-y", "-qq", "ffmpeg"],
               timeout=300)
        print("ffmpeg ahora:", shutil.which("ffmpeg"),
              "ffprobe:", shutil.which("ffprobe"))
        if not shutil.which("ffprobe"):
            raise RuntimeError("no se pudo instalar ffmpeg/ffprobe")
    url, cfg_path, salida_dir = sys.argv[1], sys.argv[2], sys.argv[3]
    cfg = json.load(open(cfg_path, encoding="utf-8"))
    por_ciclo = int(cfg.get("clips", 3))
    intervalo = int(cfg.get("intervalo", 5)) * 60
    dur_min = int(cfg.get("durmin", 25))
    dur_max = int(cfg.get("durmax", 50))
    formato = cfg.get("formato", "vertical")
    os.makedirs(salida_dir, exist_ok=True)
    trabajo = os.path.join(salida_dir, "_trabajo")
    os.makedirs(trabajo, exist_ok=True)

    # v19: avisar en voz alta que va a pasar con los subtitulos,
    # para que se vea en la ventana del vigilante si la PC los
    # esta quemando o no (los clips de la v17 salian sin ellos).
    subs_cfg = cfg.get("subs", "si")
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "motor_version.txt"), encoding="utf-8") as _f:
            _ver = _f.read().strip()
    except Exception:
        _ver = "?"
    print("=" * 56)
    print("   ####  ChipeoClip  ####   MOTOR v%s" % _ver)
    print("=" * 56)
    progreso(0, "arrancando")
    # v33: modo canciones (video + cancion de Drive local).
    if str(cfg.get("tipo") or cfg.get("modo") or "").lower() == "canciones":
        try:
            main_canciones(cfg, salida_dir)
        except Exception as e:
            _error_canciones(salida_dir,
                             cfg.get("lista") or "2k26 rematerizada",
                             "fallo inesperado: %s" % str(e)[:300])
        return
    print("MOTOR v%s - subtitulos cfg=%s" % (_ver, subs_cfg))
    if str(subs_cfg).lower() not in ("no", "0", "false", ""):
        try:
            import faster_whisper  # noqa: F401  (solo comprobar)
            print("SUBTITULOS: faster-whisper instalado; el modelo "
                  "base se carga al cortar el primer clip")
        except Exception:
            print("SUBTITULOS: faster-whisper NO instalado; se "
                  "intentara instalar al cortar el primer clip "
                  "(si falla, los clips saldran SIN subtitulos)")
    else:
        print("SUBTITULOS: apagados por cfg (subs=no)")

    # ¿Es un live? Se detecta por la duracion (NA = en vivo) y se
    # procesa de 10 en 10 minutos, subiendo los clips de cada
    # tramo en cuanto salen. Si no es live, se baja entero.
    # (Un archivo .mp4 directo nunca es un live: va directo.)
    _pot(trabajo)
    _deno()
    # Clip manual (marcado en la pagina): solo ese pedazo, sin
    # ciclos ni espera a que el live termine.
    if "manual_ini" in cfg and "manual_fin" in cfg:
        main_manual(url, cfg, salida_dir, trabajo)
        return
    es_archivo = url.lower().split("?")[0].endswith((".mp4", ".webm", ".mov", ".mkv"))
    if not es_archivo and _es_live(url):
        print("ES UN LIVE: se guarda de 10 en 10 minutos")
        main_live(url, cfg, salida_dir, trabajo)
        return
    fuente = descargar(url, trabajo)
    clips = []
    numero, dur_total = procesar_tramo(fuente, trabajo, salida_dir, cfg, clips, 0, 0)
    guardar_resultado(salida_dir, url, clips, dur_total, True)
    print("LISTO: %d clips" % len(clips))

if __name__ == "__main__":
    main()
