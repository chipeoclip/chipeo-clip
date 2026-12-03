"""Visor con motor Chromium incrustado (1.26).

El dueño lo dictó claro: «la página está trabajando mejor
que el programa… tú no me quieres poner un programa que
pueda visualizar el video ahí mismo». Tenía razón en el
diagnóstico: la página se ve fluida porque reproduce con
el motor del navegador (Chromium, con la gráfica), y el
visor de fotogramas del programa — un frame extraído cada
~350 ms — nunca iba a igualar eso.

Este módulo es la VENTANA fluida del programa:

- La ventana del visor es un Chromium de verdad, incrustado
  con pywebview (en Windows usa Edge WebView2, que ya viene
  con Windows 10/11): el video se reproduce a su velocidad
  natural, con sonido, como en la página.
- Lo que se ve es la señal DIRECTA que el programa ya jala
  con yt-dlp (la URL del stream, sin pasar por la página de
  nadie): si es HLS (.m3u8) lo reproduce hls.js (incluido
  en el programa, sin internet extra); si es un archivo de
  la computadora o un clip, lo sirve este mismo módulo por
  http://127.0.0.1 con soporte de Range (se puede saltar
  dentro del video).
- El ANÁLISIS no cambia: la IA, los clips automáticos, las
  letras y el seguimiento siguen corriendo por debajo
  sobre la señal directa (clip_engine.monitor_live). El
  visor web es solo la ventana; los botones de clip de la
  página del visor le hablan al programa por una cola
  local (POST /api) y el programa hace el clip como
  siempre, sin detener el en vivo.
- Si en una computadora no se puede abrir el motor
  (pywebview/WebView2 ausente), el programa cae al visor
  de fotogramas de siempre: nunca se queda sin visor.

La ventana web corre en un PROCESO aparte (el exe se
relanza con --visor-web, o este archivo como script en
desarrollo) porque pywebview y Tkinter no pueden compartir
el hilo principal.
"""

import json
import os
import queue
import subprocess
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Motor del panel «Nuevo live · Clips con IA» (vc360_engine.py):
# se importa ARRIBA y protegido — si el módulo no está, el visor
# sigue igual; y al estar aquí, el empaquetador (PyInstaller) lo
# mete dentro del .exe sin tocar el workflow de compilación.
try:
    import vc360_engine
except Exception:
    vc360_engine = None

# ---------- Registro de visores (lo llena la app) ----------
_VISORES = {}
_LOCK = threading.Lock()
_SERVIDOR = {"httpd": None, "puerto": None}


def _ruta_hls():
    """hls.min.js viaja con el programa (en el exe, en la
    carpeta de datos de PyInstaller; en desarrollo, junto
    a este archivo)."""
    for base in (getattr(sys, "_MEIPASS", None),
                 os.path.dirname(os.path.abspath(__file__))):
        if base:
            ruta = os.path.join(base, "hls.min.js")
            if os.path.isfile(ruta):
                return ruta
    return None


def disponible():
    """¿Se puede abrir el motor Chromium incrustado aquí?
    En Windows, pywebview usa WebView2 (viene con el
    sistema). Si falta algo, False y manda el visor de
    fotogramas de siempre."""
    try:
        import webview  # noqa: F401
        return True
    except Exception:
        return False


# ---------- La página del visor (HTML) ----------
_HTML = """<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ChipeoClip · Visor</title>
<style>
 html,body{margin:0;padding:0;background:#0a1230;color:#e8eefc;
  font-family:'Segoe UI',Arial,sans-serif;height:100%}
 #caja{display:flex;flex-direction:column;height:100%}
 #zona{position:relative;flex:1;background:#000;min-height:0}
 video{width:100%;height:100%;object-fit:contain;background:#000;
  position:absolute;inset:0}
 #v2{visibility:hidden}
 #insignia{position:absolute;top:10px;left:10px;background:#dc2626;
  color:#fff;font-weight:700;font-size:13px;padding:4px 10px;
  border-radius:999px;letter-spacing:.4px;transition:opacity .6s}
 #sonido{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);
  background:#1d4ed8;color:#fff;border:0;border-radius:14px;
  font-size:19px;font-weight:700;padding:16px 22px;cursor:pointer;
  box-shadow:0 8px 30px rgba(0,0,0,.5)}
 #msg{position:absolute;left:0;right:0;top:44%;text-align:center;
  color:#bcd0ff;font-size:16px;padding:0 20px}
 #barra{padding:10px 12px;background:#0a1230}
 #estado{font-size:13.5px;color:#9db8e8;min-height:18px;margin-bottom:8px}
 .fila{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
 .lbl{font-size:13px;color:#9db8e8;margin-right:2px}
 button.num{background:#38bdf8;color:#06122e;border:0;border-radius:10px;
  font-size:17px;font-weight:800;min-width:44px;padding:9px 0;cursor:pointer}
 button.acc{background:#12204a;color:#e8eefc;border:1px solid #27407c;
  border-radius:10px;font-size:14px;font-weight:700;padding:9px 12px;
  cursor:pointer}
 .mins{font-size:11px;color:#7e97c9;margin-top:3px}
</style></head><body>
<div id="caja">
 <div id="zona">
  <video id="v" autoplay muted playsinline controls></video>
  <video id="v2" muted playsinline preload="auto"></video>
  <div id="insignia" style="display:none">🔴 EN VIVO</div>
  <button id="sonido" style="display:none">🔊 Toca para oír</button>
  <div id="msg">Conectando con el video…</div>
 </div>
 <div id="barra">
  <div id="estado">Cargando…</div>
  <div class="fila" id="filaNums" style="display:none">
   <span class="lbl">Sacar clip de lo que ya pasó:</span>
  </div>
  <div class="mins" id="mins" style="display:none">minutos para atrás · el clip dura los segundos elegidos en el modo</div>
  <div class="fila" id="chips" style="display:none;margin-top:8px"></div>
  <div class="mins" id="retraso"></div>
 </div>
</div>
<script src="/hls.min.js"></script>
<script>
var vid = new URLSearchParams(location.search).get("id");
var v = document.getElementById("v");
var v2 = document.getElementById("v2");
var msg = document.getElementById("msg");
var ins = document.getElementById("insignia");
var btnS = document.getElementById("sonido");
var cargada = false, esVivo = false;

function api(accion, datos){
  fetch("/api?id="+vid, {method:"POST",
    headers:{"Content-Type":"application/json"},
    body: JSON.stringify({accion:accion, datos:datos||{}})});
}
[1,2,3,4,5,10,30].forEach(function(n){
  var b = document.createElement("button");
  b.className = "num"; b.textContent = n;
  b.onclick = function(){ api("clip_ultimos", {minutos:n}); };
  document.getElementById("filaNums").appendChild(b);
});
var bDet = document.createElement("button");
bDet.className = "acc"; bDet.textContent = "⏹ Detener el en vivo";
bDet.onclick = function(){ api("detener", {}); };
document.getElementById("filaNums").appendChild(bDet);

btnS.onclick = function(){
  v.muted = false; v.play(); btnS.style.display = "none";
};
function alReproducir(){
  msg.style.display = "none";
  if (esVivo) setTimeout(function(){ ins.style.opacity = "0"; }, 1200);
  if (v.muted) btnS.style.display = "block";
}
function alError(){
  msg.style.display = "block";
  msg.textContent = "El video no cargó aquí. El programa sigue "
    + "trabajando; cierra y abre el visor de nuevo.";
}
// Los avisos se escuchan en LOS DOS reproductores (1.31:
// el oculto precarga el pedazo siguiente), pero solo
// cuentan los del que se está viendo (el === v).
[v, v2].forEach(function(el){
  el.addEventListener("playing", function(){
    if (el === v) alReproducir();
  });
  el.addEventListener("error", function(){
    if (el === v) alError();
  }, true);
});

var pedazoViendo = 0, pedazosUltimo = 0, modoPedazos = false;
var ultimoProgreso = "";
var precargado = 0;

function cargarPedazo(n){
  pedazoViendo = n;
  v.src = "/media?id="+vid+"&pedazo="+n;
  v.play().catch(function(){});
  msg.style.display = "none";
  pintarChips();
  precargado = 0;
  if (n < pedazosUltimo) precargar(n + 1);
}
// 1.31: el pedazo siguiente se baja EN EL REPRODUCTOR
// OCULTO mientras el actual se ve; al terminar el actual,
// el cambio es enseñar el que ya está listo — sin el
// hueco negro de cargar el siguiente desde cero.
function precargar(n){
  if (precargado === n || n < 1) return;
  precargado = n;
  v2.src = "/media?id="+vid+"&pedazo="+n;
  v2.load();
}
function seguirSinCorte(){
  var sig = pedazoViendo + 1;
  if (precargado !== sig || v2.readyState < 3){
    // El siguiente no está listo: el cambio de siempre.
    cargarPedazo(sig);
    return;
  }
  var viejo = v, estabaMute = v.muted;
  v = v2; v2 = viejo;
  pedazoViendo = sig;
  v.muted = estabaMute;
  v.controls = true;
  v.style.visibility = "visible";
  v.play().catch(function(){});
  viejo.pause();
  viejo.removeAttribute("src");
  viejo.load();
  viejo.controls = false;
  viejo.style.visibility = "hidden";
  precargado = 0;
  msg.style.display = "none";
  pintarChips();
  if (sig < pedazosUltimo) precargar(sig + 1);
}
function pintarChips(){
  var c = document.getElementById("chips");
  c.innerHTML = "";
  for (var i = 1; i <= pedazosUltimo; i++){
    (function(n){
      var b = document.createElement("button");
      b.className = "acc"; b.textContent = "Pedazo "+n;
      if (n === pedazoViendo)
        b.style.borderColor = "#a3e635";
      b.onclick = function(){ cargarPedazo(n); };
      c.appendChild(b);
    })(i);
  }
  document.getElementById("retraso").textContent =
    "⏱ Viendo con el retraso del pedazo · Pedazo "
    + (pedazoViendo || "—") + " de " + (pedazosUltimo || "—");
}
function vigilarPedazos(){
  fetch("/pedazos?id="+vid).then(function(r){ return r.json(); })
  .then(function(p){
    pedazosUltimo = p.ultimo || 0;
    if (pedazosUltimo >= 1 && pedazoViendo === 0){
      // El primer pedazo que se ve es el último que
      // cerró: el menor retraso posible.
      cargarPedazo(pedazosUltimo);
    } else {
      if (pedazosUltimo >= 1) pintarChips();
      if (pedazoViendo === 0)
        // La espera NUNCA va muda ni con texto fijo: si
        // el motor ya mide la descarga, se enseña su
        // progreso real (porciento, tiempo y megas).
        msg.textContent = ultimoProgreso
          ? "Bajando el primer pedazo · " + ultimoProgreso
          : "Bajando el en vivo en pedazos… "
            + "el primer pedazo se ve aquí en cuanto cierre.";
    }
    if (modoPedazos && pedazoViendo > 0
        && pedazoViendo < pedazosUltimo){
      // 1.31: mientras el pedazo actual se ve, el
      // siguiente se precarga en el reproductor oculto.
      if (v.ended) cargarPedazo(pedazoViendo + 1);
      else precargar(pedazoViendo + 1);
    }
  }).catch(function(){});
  setTimeout(vigilarPedazos, 3000);
}
function alTerminar(){
  if (!modoPedazos) return;
  if (pedazoViendo < pedazosUltimo)
    seguirSinCorte();
  else
    msg.style.display = "block",
    msg.textContent = "Vas al día con los pedazos. "
      + "El siguiente se ve aquí en cuanto cierre.";
}
[v, v2].forEach(function(el){
  el.addEventListener("ended", function(){
    if (el === v) alTerminar();
  });
});

function cargarFuente(){
  fetch("/fuente?id="+vid).then(function(r){ return r.json(); })
  .then(function(f){
    if (f.tipo === "pendiente"){
      msg.textContent = "Buscando la señal del en vivo…";
      setTimeout(cargarFuente, 1500); return;
    }
    if (f.tipo === "error"){
      msg.textContent = f.texto || "No se pudo traer la señal.";
      return;
    }
    esVivo = !!f.en_vivo;
    if (esVivo){
      ins.style.display = "block";
      document.getElementById("filaNums").style.display = "flex";
      document.getElementById("mins").style.display = "block";
    }
    cargada = true;
    if (f.tipo === "pedazos"){
      // El en vivo se ve por PEDAZOS locales (1.26): el
      // programa los baja, los cierra y aquí se ven como
      // un video normal, fluidos, con su retraso.
      modoPedazos = true;
      document.getElementById("chips").style.display = "flex";
      vigilarPedazos();
      return;
    }
    if (f.tipo === "hls" || (f.src && f.src.indexOf(".m3u8") >= 0)){
      if (window.Hls && Hls.isSupported()){
        var h = new Hls({liveSyncDurationCount: 2});
        h.loadSource(f.src); h.attachMedia(v);
      } else { v.src = f.src; }
    } else { v.src = f.src; }
    v.play().catch(function(){});
  }).catch(function(){ setTimeout(cargarFuente, 2000); });
}
cargarFuente();

setInterval(function(){
  fetch("/estado?id="+vid).then(function(r){ return r.json(); })
  .then(function(e){
    if (e.estado)
      document.getElementById("estado").textContent = e.estado;
    if (e.progreso !== undefined)
      ultimoProgreso = e.progreso || "";
    if (modoPedazos && pedazoViendo === 0 && ultimoProgreso)
      msg.textContent = "Bajando el primer pedazo · "
        + ultimoProgreso;
  }).catch(function(){});
}, 2000);
</script></body></html>"""


# ---------- Servidor local (hilo de la app) ----------
class _Manejador(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _visor(self):
        q = urllib.parse.parse_qs(
            urllib.parse.urlparse(self.path).query)
        vid = (q.get("id") or [""])[0]
        with _LOCK:
            return _VISORES.get(vid)

    def _json(self, obj, code=200):
        cuerpo = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        ruta = urllib.parse.urlparse(self.path).path
        if ruta == "/vc360/estado":
            try:
                import vc360_trabajo
                e = vc360_trabajo.estado()
                self._json({"texto": e["texto"],
                            "terminado": e["terminado"]})
            except Exception:
                self._json({"texto": "El trabajo de links no está "
                                     "disponible en este programa.",
                            "terminado": True})
            return
        if ruta == "/vc360/clips":
            try:
                import vc360_trabajo
                self._json(vc360_trabajo.estado()["clips"])
            except Exception:
                self._json([])
            return
        if ruta.startswith("/vc360/clip/"):
            nombre = os.path.basename(urllib.parse.unquote(
                ruta[len("/vc360/clip/"):]))
            ruta_f = ""
            try:
                import vc360_trabajo
                ruta_f = os.path.join(
                    vc360_trabajo.carpeta_clips(), nombre)
            except Exception:
                ruta_f = ""
            if ruta_f and os.path.isfile(ruta_f):
                with open(ruta_f, "rb") as f:
                    cuerpo = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(cuerpo)))
                self.end_headers()
                self.wfile.write(cuerpo)
            else:
                self.send_error(404)
            return
        if ruta == "/visor":
            cuerpo = _HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type",
                             "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)
            return
        if ruta == "/hls.min.js":
            asset = _ruta_hls()
            if not asset:
                self.send_error(404)
                return
            with open(asset, "rb") as f:
                cuerpo = f.read()
            self.send_response(200)
            self.send_header("Content-Type",
                             "application/javascript")
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)
            return
        if ruta == "/fuente":
            vis = self._visor()
            if vis is None:
                self._json({"tipo": "error",
                            "texto": "Este visor ya se cerró."})
                return
            self._json(vis.get("fuente")
                       or {"tipo": "pendiente"})
            return
        if ruta == "/estado":
            vis = self._visor()
            if vis is None:
                self._json({"estado": ""})
                return
            self._json({"estado": vis.get("estado", ""),
                        "clips": vis.get("clips", 0),
                        "progreso": vis.get("progreso", "")})
            return
        if ruta == "/pedazos":
            vis = self._visor()
            pedazos = _pedazos_actuales(vis)
            self._json({
                "ultimo": max(pedazos) if pedazos else 0,
                "lista": sorted(pedazos),
                "retraso_min": (vis or {}).get(
                    "pedazo_min", 10)})
            return
        if ruta == "/media":
            vis = self._visor()
            q = urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query)
            archivo = None
            ped = (q.get("pedazo") or [""])[0]
            if ped and vis:
                # Pedazo pedido y no está (lo borró el
                # buffer rodante): 404 honesto, sin servir
                # otro por la libre.
                archivo = _pedazos_actuales(vis).get(
                    int(ped) if ped.isdigit() else -1)
            elif vis:
                archivo = vis.get("archivo")
                if not archivo:
                    _mapa_m = _pedazos_actuales(vis)
                    if _mapa_m:
                        archivo = _mapa_m[max(_mapa_m)]
            if not archivo or not os.path.isfile(archivo):
                self.send_error(404)
                return
            self._servir_archivo(archivo)
            return
        self.send_error(404)

    def _servir_archivo(self, archivo):
        """Sirve el archivo del visor con Range: el <video>
        de Chromium puede saltar dentro del video sin
        bajarlo entero."""
        tam = os.path.getsize(archivo)
        rango = self.headers.get("Range")
        inicio, fin = 0, tam - 1
        code = 200
        if rango and rango.startswith("bytes="):
            try:
                a, _, b = rango[6:].partition("-")
                if a:
                    inicio = int(a)
                if b:
                    fin = min(int(b), tam - 1)
                code = 206
            except ValueError:
                inicio, fin, code = 0, tam - 1, 200
        largo = max(0, fin - inicio + 1)
        self.send_response(code)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(largo))
        if code == 206:
            self.send_header(
                "Content-Range",
                f"bytes {inicio}-{fin}/{tam}")
        self.end_headers()
        with open(archivo, "rb") as f:
            f.seek(inicio)
            quedan = largo
            while quedan > 0:
                trozo = f.read(min(262144, quedan))
                if not trozo:
                    break
                try:
                    self.wfile.write(trozo)
                except (BrokenPipeError, ConnectionResetError):
                    break
                quedan -= len(trozo)

    def do_POST(self):
        ruta = urllib.parse.urlparse(self.path).path
        if ruta == "/vc360/start":
            try:
                largo = int(self.headers.get("Content-Length") or 0)
                datos = json.loads(self.rfile.read(largo) or b"{}")
            except Exception:
                datos = {}
            try:
                import vc360_trabajo
                ok = vc360_trabajo.iniciar(datos.get("url", ""),
                                            datos.get("cfg") or {})
                self._json({"ok": bool(ok)})
            except Exception:
                self._json({"ok": False})
            return
        if ruta != "/api":
            self.send_error(404)
            return
        vis = self._visor()
        if vis is None:
            self._json({"ok": False})
            return
        try:
            largo = int(self.headers.get("Content-Length") or 0)
            datos = json.loads(
                self.rfile.read(largo) or b"{}")
        except Exception:
            datos = {}
        cola = vis.get("cola")
        if cola is not None:
            cola.put((datos.get("accion", ""),
                      datos.get("datos") or {}))
        self._json({"ok": True})


def asegurar_servidor():
    """Arranca (una sola vez) el servidor local del visor
    y devuelve la base http://127.0.0.1:PUERTO."""
    # Motor del panel «Nuevo live · Clips con IA» (vc360): si el
    # módulo está, se arranca su mini-servidor (127.0.0.1:8777)
    # para que el panel pueda mandarle links y ver los clips.
    # Si algo falla, el visor sigue como si nada.
    try:
        if vc360_engine is not None:
            vc360_engine.iniciar()
    except Exception:
        pass
    with _LOCK:
        if _SERVIDOR["httpd"] is not None:
            return f"http://127.0.0.1:{_SERVIDOR['puerto']}"
        httpd = ThreadingHTTPServer(("127.0.0.1", 0),
                                    _Manejador)
        _SERVIDOR["httpd"] = httpd
        _SERVIDOR["puerto"] = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever,
                         daemon=True).start()
        return f"http://127.0.0.1:{_SERVIDOR['puerto']}"


def registrar_visor(vid, fuente=None, archivo=None,
                    pedazo_min=10, dir_pedazos=None):
    """Registra un visor: su fuente (dict para /fuente), su
    archivo local si es un video de la computadora, y su
    cola de acciones (los botones de la página)."""
    with _LOCK:
        _VISORES[vid] = {
            "fuente": fuente or {"tipo": "pendiente"},
            "archivo": archivo,
            "estado": "",
            "progreso": "",
            "clips": 0,
            "cola": queue.Queue(),
            "pedazos": {},
            "pedazo_min": pedazo_min,
            "dir_pedazos": dir_pedazos,
        }
    asegurar_servidor()
    return _VISORES[vid]["cola"]


def _pedazos_actuales(vis):
    """Los pedazos que la página puede ver: los anotados
    por el programa MÁS los que haya en la carpeta de
    pedazos en disco (1.28, falla EN VIVO del dueño: el
    visor se quedó esperando para siempre aunque los
    pedazos SÍ cerraban — si un aviso se pierde por el
    camino, la página igual adopta el pedazo desde el
    disco en su siguiente ronda de 3 s; y los borrados
    por el buffer rodante dejan de ofrecerse)."""
    mapa = {}
    for n, r in ((vis or {}).get("pedazos") or {}).items():
        if r and os.path.isfile(r):
            mapa[int(n)] = r
    carpeta = (vis or {}).get("dir_pedazos")
    if carpeta and os.path.isdir(carpeta):
        for nombre in os.listdir(carpeta):
            if nombre.startswith("pedazo_") \
                    and nombre.endswith(".mp4"):
                try:
                    mapa[int(nombre[7:10])] = os.path.join(
                        carpeta, nombre)
                except ValueError:
                    pass
    return mapa


def poner_pedazo(vid, numero, ruta):
    """Anota un pedazo cerrado del en vivo: la página del
    visor lo empieza a ofrecer al momento."""
    with _LOCK:
        if vid in _VISORES:
            _VISORES[vid]["pedazos"][int(numero)] = ruta


def poner_pedazos(vid, pedazos):
    """Reemplaza el mapa de pedazos del visor por el que
    hay EN DISCO (los viejos borrados por el buffer
    rodante dejan de ofrecerse)."""
    with _LOCK:
        if vid in _VISORES:
            _VISORES[vid]["pedazos"] = {
                int(n): r for n, r in pedazos.items()}


def poner_fuente(vid, fuente):
    with _LOCK:
        if vid in _VISORES:
            _VISORES[vid]["fuente"] = fuente


def poner_estado(vid, texto, clips=None, progreso=None):
    with _LOCK:
        if vid in _VISORES:
            _VISORES[vid]["estado"] = texto or ""
            if clips is not None:
                _VISORES[vid]["clips"] = clips
            if progreso is not None:
                _VISORES[vid]["progreso"] = progreso


def desregistrar_visor(vid):
    with _LOCK:
        _VISORES.pop(vid, None)


def url_visor(vid):
    base = asegurar_servidor()
    return f"{base}/visor?id={urllib.parse.quote(vid)}"


# ---------- La ventana (proceso aparte) ----------
def ejecutar_ventana(url, titulo="ChipeoClip · Visor"):
    """Abre la ventana Chromium. Corre en el proceso del
    visor (bloquea hasta que se cierra la ventana)."""
    import webview
    webview.create_window(titulo, url, width=780, height=900,
                          background_color="#0a1230")
    webview.start(debug=False)


def lanzar_ventana(vid, titulo="ChipeoClip · Visor"):
    """Lanza el proceso de la ventana del visor y lo
    devuelve (Popen). En el programa congelado se relanza
    el propio exe con --visor-web; en desarrollo, este
    mismo archivo como script."""
    url = url_visor(vid)
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--visor-web", url, titulo]
    else:
        cmd = [sys.executable,
               os.path.abspath(__file__), url, titulo]
    return subprocess.Popen(
        cmd, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    ejecutar_ventana(sys.argv[1],
                     sys.argv[2] if len(sys.argv) > 2
                     else "ChipeoClip · Visor")
