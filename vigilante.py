# ============================================================
#  ChipeoClip · VIGILANTE (tu PC trabaja sola)
#  ----------------------------------------------------------
#  Este programa se queda corriendo en tu PC mirando la cola
#  de trabajos (carpeta cola/ del repo). Cuando pegas un link
#  en la pagina, el link cae en la cola; el vigilante lo
#  recoge, corre el motor (baja el video y corta los clips)
#  y sube los clips al release nube-<trabajo>, y la pagina
#  los muestra sola en la galeria.
#  La PC tiene que estar prendida y este programa corriendo.
#  Uso: doble clic a vigilante.bat (o python vigilante.py).
#  Para pararlo: Ctrl+C en su ventana.
# ============================================================
import base64
import json
import os
import py_compile
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

REPO = "chipeoclip/chipeo-clip"
# Version del motor (v17 = seguimiento v16 + actualizacion automatica).
# El archivo motor_version.txt en el repo manda: si el numero de
# alla es mayor que el de aqui, el vigilante baja solo los archivos
# nuevos y se reinicia. Asi ya no hay que bajar zips del chat.
VERSION_MOTOR = 17
URL_BASE = "https://raw.githubusercontent.com/chipeoclip/chipeo-clip/main/"
ARCHIVOS_ACTUALIZABLES = ["motor_nube.py", "vigilante.py",
                          "motor_version.txt", "LEEME_PC.txt"]

def log(*a):
    print(time.strftime("[%H:%M:%S]"), *a, flush=True)

def correr(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)

def es_canciones(trabajo):
    c = (trabajo or {}).get("cfg") or {}
    return str(c.get("tipo") or c.get("modo") or "").lower() == "canciones"

# v34: True mientras el hilo de canciones esta procesando; la
# actualizacion automatica espera a que termine pa' no matarlo.
_CANCIONES_OCUPADO = threading.Event()

# v35: el motor sale con este codigo entre tramos del live
# cuando hay version nueva en el repo. El vigilante guarda el
# trabajo en curso, se actualiza, se reinicia solo (el .bat lo
# reabre en 10 s) y al arrancar reanuda el mismo live donde
# iba (el motor lee reanudar.json en la carpeta de salida).
CODIGO_ACTUALIZAR = 75

def _ruta_en_curso():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "trabajo_en_curso.json")

def guardar_en_curso(trabajo):
    tmp = _ruta_en_curso() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(trabajo, f, ensure_ascii=False)
    os.replace(tmp, _ruta_en_curso())

def cargar_en_curso():
    """Trabajo que quedo a mitad por actualizacion entre
    tramos, o None. Se borra al leerlo pa' no reanudarlo dos
    veces; si vuelve a salir por actualizacion se guarda otra
    vez."""
    try:
        with open(_ruta_en_curso(), encoding="utf-8") as f:
            trabajo = json.load(f)
        os.remove(_ruta_en_curso())
        return trabajo
    except Exception:
        return None

# ---------------------------------------------------------------
#  ACTUALIZACION AUTOMATICA DEL MOTOR
#  El vigilante mira el numero de version en el repo (archivo
#  motor_version.txt). Si el numero de alla es mayor que el de
#  aqui, baja solos los archivos nuevos y se reinicia: el .bat
#  lo vuelve a abrir en 10 segundos ya con la version nueva.
#  Se actualiza al principio de cada vuelta y TAMBIEN entre
#  tramos de un live (v35): el motor sale con codigo 75 al
#  cerrar un tramo si hay version nueva, el vigilante guarda
#  el trabajo en curso, se actualiza, se reinicia solo y
#  reanuda el live donde iba. Las canciones corren en un
#  hilo aparte en paralelo, aunque el live siga.
#  Los .bat no se actualizan solos porque Windows los esta
#  leyendo mientras corren; casi nunca cambian.
# ---------------------------------------------------------------
def version_local():
    """Lee motor_version.txt junto al vigilante. Si no existe
    (version vieja), devuelve 0 para que se actualice."""
    base = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(base, "motor_version.txt"),
                  encoding="utf-8") as f:
            return int(f.read().strip())
    except Exception:
        return 0

def bajar_texto_repo(nombre):
    """Baja un archivo de texto del repo. Primero por internet
    directo; si eso falla, con gh (que ya esta conectado)."""
    try:
        req = urllib.request.Request(URL_BASE + nombre,
                                     headers={"User-Agent": "ChipeoClip"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read().decode("utf-8")
    except Exception:
        pass
    try:
        r = correr(["gh", "api",
                    "repos/%s/contents/%s" % (REPO, nombre),
                    "--jq", ".content"], timeout=60)
        if r.returncode == 0 and r.stdout.strip():
            return base64.b64decode("".join(r.stdout.split())).decode("utf-8")
    except Exception:
        pass
    return None

def version_remota():
    txt = bajar_texto_repo("motor_version.txt")
    if txt is None:
        return None
    try:
        return int(txt.strip())
    except Exception:
        return None

def actualizar_motor():
    """Si hay version nueva en el repo, la baja y devuelve True
    para que el vigilante se reinicie. Si no hay nada nuevo o
    algo falla, devuelve False y sigue con la version actual."""
    local = version_local()
    remota = version_remota()
    if remota is None:
        return False
    if remota <= local:
        return False
    log("Hay motor nuevo: v%d -> v%d. Bajandolo solo..." % (local, remota))
    base = os.path.dirname(os.path.abspath(__file__))
    temporales = []
    try:
        for nombre in ARCHIVOS_ACTUALIZABLES:
            txt = bajar_texto_repo(nombre)
            if txt is None or not txt.strip():
                log("no pude bajar", nombre, "- sigo con la version actual")
                raise RuntimeError("bajada incompleta")
            tmp = os.path.join(base, nombre + ".nuevo")
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                f.write(txt)
            if nombre.endswith(".py"):
                py_compile.compile(tmp, doraise=True)
            temporales.append((tmp, os.path.join(base, nombre)))
        for tmp, destino in temporales:
            os.replace(tmp, destino)
    except Exception as e:
        log("la actualizacion fallo:", str(e)[:100], "- sigo con la actual")
        for tmp, _ in temporales:
            try:
                os.remove(tmp)
            except Exception:
                pass
        return False
    log("Motor actualizado a v%d. Reiniciando..." % remota)
    return True

def _actualizar_y_salir():
    """v35: espera a que el hilo de canciones suelte (una
    cancion toma minutos; no se mata a mitad), baja la version
    nueva y devuelve True pa' que main() se cierre y el .bat
    reabra el vigilante ya actualizado, que reanuda el live
    guardado en trabajo_en_curso.json."""
    espera = 0
    while _CANCIONES_OCUPADO.is_set():
        if espera % 60 == 0:
            log("esperando que termine la cancion pa' actualizar...")
        time.sleep(10)
        espera += 10
    actualizar_motor()
    return True

def mostrar_contador():
    """v32: letrero ChipeoClip + total historico de clips sacados
    (contador_clips.json que escribe el motor)."""
    base = os.path.dirname(os.path.abspath(__file__))
    seg = n = 0
    try:
        with open(os.path.join(base, "contador_clips.json"),
                  encoding="utf-8") as f:
            d = json.load(f)
        seg = int(float(d.get("segundos_total", 0)))
        n = int(d.get("clips_total", 0))
    except Exception:
        pass
    h, m = seg // 3600, (seg % 3600) // 60
    log("=" * 52)
    log("   ####  ChipeoClip  ####   (motor v%d)" % version_local())
    log("   Clips sacados en total: %d h %02d min (%d clips)" % (h, m, n))
    log("=" * 52)
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW(
                "ChipeoClip - Clips sacados: %d h %02d min" % (h, m))
        except Exception:
            pass


def preparar():
    """Deja el PATH como lo deja hacer_clips.bat: ffmpeg de la
    carpeta, Scripts de Python, y yt-dlp/OpenCV instalados."""
    base = os.path.dirname(os.path.abspath(__file__))
    ff = os.path.join(base, "ffmpeg", "bin")
    if os.path.isdir(ff):
        os.environ["PATH"] = ff + os.pathsep + os.environ.get("PATH", "")
    try:
        r = correr([sys.executable, "-c",
                    "import sysconfig; print(sysconfig.get_path('scripts'))"])
        scripts = (r.stdout or "").strip()
        if scripts and os.path.isdir(scripts):
            os.environ["PATH"] = scripts + os.pathsep + os.environ.get("PATH", "")
    except Exception:
        pass
    correr([sys.executable, "-m", "pip", "install", "-q",
            "yt-dlp", "opencv-python"], timeout=600)
    # v18: faster-whisper para los subtitulos quemados. Best-effort:
    # si no se instala, el motor lo intenta al cortar el primer clip
    # y si tampoco puede, el clip sale sin subtitulos.
    correr([sys.executable, "-m", "pip", "install", "-q",
            "faster-whisper"], timeout=600)
    if not shutil.which("node"):
        log("AVISO: falta Node.js (nodejs.org, boton verde LTS).")
        log("Sin el, YouTube puede fallar.")
    if not shutil.which("gh"):
        log("AVISO: falta gh (GitHub CLI). Corre hacer_clips.bat")
        log("una vez para que lo instale y lo conecte.")
    if not shutil.which("ffmpeg"):
        log("AVISO: falta ffmpeg. Corre hacer_clips.bat una vez")
        log("para que lo baje a esta carpeta.")

def listar_cola():
    """Lista los trabajos de cola/ (nombre y sha). Si la carpeta
    no existe todavia (nadie mando nada), devuelve []."""
    r = correr(["gh", "api", "repos/%s/contents/cola" % REPO], timeout=60)
    if r.returncode != 0:
        return []
    try:
        datos = json.loads(r.stdout)
    except Exception:
        return []
    if isinstance(datos, dict):
        return []
    return [{"nombre": d["name"], "sha": d["sha"]}
            for d in datos
            if d.get("name", "").startswith("job-")
            and d.get("name", "").endswith(".json")]

def bajar_trabajo(item):
    r = correr(["gh", "api", "repos/%s/contents/cola/%s" % (REPO, item["nombre"])],
               timeout=60)
    if r.returncode != 0:
        return None
    try:
        datos = json.loads(r.stdout)
        txt = base64.b64decode(datos["content"]).decode("utf-8")
        return json.loads(txt)
    except Exception:
        return None

def borrar_trabajo(item):
    """Toma el trabajo (lo borra de la cola para que nadie mas
    lo procese)."""
    r = correr(["gh", "api", "-X", "DELETE",
                "repos/%s/contents/cola/%s" % (REPO, item["nombre"]),
                "-f", "message=tomado %s" % item["nombre"],
                "-f", "sha=%s" % item["sha"]], timeout=60)
    return r.returncode == 0

def subir(salida_dir, job):
    """Sube resultado.json + clips al release nube-<job>
    (lo crea si no existe)."""
    archivos = [os.path.join(salida_dir, n)
                for n in sorted(os.listdir(salida_dir))
                if n == "resultado.json"
                or (n.startswith("clip-")
                    and (n.endswith(".mp4") or n.endswith(".jpg")))]
    if not archivos:
        log("sin clips que subir")
        return False
    r = correr(["gh", "release", "view", "nube-" + job, "--repo", REPO],
               timeout=60)
    if r.returncode != 0:
        r = correr(["gh", "release", "create", "nube-" + job] + archivos +
                   ["--repo", REPO, "--title", "Clips " + job,
                    "--notes", "Clips automaticos hechos en la PC de ChipeoClip"],
                   timeout=600)
    else:
        r = correr(["gh", "release", "upload", "nube-" + job] + archivos +
                   ["--repo", REPO, "--clobber"], timeout=600)
    if r.returncode != 0:
        log("no se pudo subir el release")
        return False
    log("subido a nube-" + job + ":", len(archivos), "archivos")
    return True

def subir_resultado(salida_dir, job):
    """v34: sube SOLO resultado.json al release nube-<job>.
    Pa' canciones el video pesa mucho y no va a GitHub, pero el
    resultado (listo o error) si tiene que verse desde fuera;
    sin esto el resultado daba 404 aunque el trabajo saliera."""
    ruta = os.path.join(salida_dir, "resultado.json")
    if not os.path.exists(ruta):
        log("sin resultado.json que subir de", job)
        return False
    r = correr(["gh", "release", "view", "nube-" + job, "--repo", REPO],
               timeout=60)
    if r.returncode != 0:
        r = correr(["gh", "release", "create", "nube-" + job, ruta,
                    "--repo", REPO, "--title", "Canciones " + job,
                    "--notes", "Resultado del trabajo de canciones"],
                   timeout=300)
    else:
        r = correr(["gh", "release", "upload", "nube-" + job, ruta,
                    "--repo", REPO, "--clobber"], timeout=300)
    if r.returncode != 0:
        log("no se pudo subir resultado.json de", job)
        return False
    log("resultado.json subido a nube-" + job)
    return True

def procesar(trabajo):
    job = trabajo.get("job") or ("manual-%d" % int(time.time()))
    url = trabajo.get("url", "")
    cfg = trabajo.get("cfg") or {}
    log("TRABAJO", job, ":", url[:80])
    base = os.path.dirname(os.path.abspath(__file__))
    salida = os.path.join(base, "salida", job)
    os.makedirs(salida, exist_ok=True)
    cfg_path = os.path.join(salida, "cfg.json")
    cfg_out = {"clips": int(cfg.get("clips", 3)),
               "intervalo": int(cfg.get("intervalo", 5)),
               "durmin": int(cfg.get("durmin", 30)),
               "durmax": int(cfg.get("durmax", 90)),
               "formato": cfg.get("formato", "vertical"),
               "cat": cfg.get("categoria", "general")}
    # Clip manual (marcado en la pagina): el rango va dentro
    # del cfg y el motor lo corta solo (1-2 min). El puente
    # pasa el cfg tal cual, sin tocarlo.
    if "manual_ini" in cfg and "manual_fin" in cfg:
        cfg_out["manual_ini"] = float(cfg["manual_ini"])
        cfg_out["manual_fin"] = float(cfg["manual_fin"])
    # v33: pasar tal cual los campos extra conocidos (modo
    # canciones, subtitulos, desde-ahora, marca...). Sin esto
    # el vigilante los botaba y el motor no los veia.
    for clave in ("tipo", "modo", "cantidad", "carpeta_musica",
                  "carpeta_video", "lista", "subs", "desde_ahora",
                  "desde_seg", "marca", "encuadre"):
        if clave in cfg:
            cfg_out[clave] = cfg[clave]
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg_out, f)
    # El motor sube solos los clips de cada tramo (live); al
    # final se sube todo lo que quede (videos grabados).
    r = subprocess.run([sys.executable, os.path.join(base, "motor_nube.py"),
                        url, cfg_path, salida])
    if r.returncode == CODIGO_ACTUALIZAR:
        # v35: hay motor nuevo y el live quedo guardado entre
        # tramos. Se guarda el trabajo en curso y main() se
        # actualiza y se reinicia; al arrancar, el vigilante
        # nuevo reanuda este mismo live y el hilo de canciones
        # toma la musica en paralelo.
        log("motor nuevo entre tramos: actualizo y reanudo el live")
        guardar_en_curso(trabajo)
        return "actualizar"
    if r.returncode != 0:
        log("EL MOTOR FALLO con", url[:80])
    if es_canciones(trabajo):
        # v33: los videos de canciones pesan mucho y van pa'
        # YouTube, no al release de GitHub. Quedan en salida/.
        # v34: el resultado.json SI se sube (listo o error), y
        # si el motor no dejo ninguno se escribe el error aqui:
        # nunca quedarse callado.
        if not os.path.exists(os.path.join(salida, "resultado.json")):
            try:
                with open(os.path.join(salida, "resultado.json"), "w",
                          encoding="utf-8") as f:
                    json.dump({"ok": False, "tipo": "canciones",
                               "terminado": True,
                               "error": "el motor no entrego resultado "
                                        "(returncode %s)" % r.returncode,
                               "canciones": []}, f, ensure_ascii=False)
            except Exception:
                pass
        subir_resultado(salida, job)
        log("canciones en", salida,
            "- listas pa' subir a YouTube (lista 2k26 rematerizada)")
    else:
        subir(salida, job)
    log("trabajo", job, "terminado")
    mostrar_contador()

def _hilo_canciones():
    """v34: las canciones van PRIMERO y en paralelo. Antes el
    vigilante era secuencial: con un live de horas corriendo, el
    trabajo de canciones se quedaba en la cola sin tomar (paso
    con mxhhjpnf el 2026-12-10) y ni la actualizacion entraba.
    Este hilo mira la cola cada 30 s y procesa solo canciones,
    sin esperar a que el live termine."""
    while True:
        try:
            for item in listar_cola():
                datos = bajar_trabajo(item)
                if not datos or not es_canciones(datos):
                    continue
                log("CANCIONES en paralelo con el live (una a la vez, CPU limitada):", item["nombre"])
                if borrar_trabajo(item):
                    _CANCIONES_OCUPADO.set()
                    try:
                        procesar(datos)
                    finally:
                        _CANCIONES_OCUPADO.clear()
        except Exception as e:
            log("error en hilo de canciones:", str(e)[:150])
        time.sleep(30)

def main():
    preparar()
    threading.Thread(target=_hilo_canciones, daemon=True).start()
    mostrar_contador()
    log("VIGILANTE listo (motor v%d). Mirando la cola cada 30 segundos."
        % version_local())
    log("Pega un link en la pagina y los clips salen solos.")
    log("Si Muse manda un motor nuevo, se actualiza solo.")
    # v35: si el vigilante anterior se cerro pa' actualizar
    # entre tramos, reanudar ese live de una vez. El hilo de
    # canciones ya esta corriendo en paralelo, asi que la
    # musica entra aunque el live siga horas.
    en_curso = cargar_en_curso()
    if en_curso:
        log("reanudando trabajo en curso:", en_curso.get("job"))
        if procesar(en_curso) == "actualizar":
            _actualizar_y_salir()
            return
    while True:
        try:
            # Actualizacion automatica: solo cuando no hay trabajo
            # corriendo. Si bajo algo nuevo, se cierra y el .bat
            # lo reabre en 10 segundos ya actualizado.
            if not _CANCIONES_OCUPADO.is_set() and actualizar_motor():
                return
            trabajos = []
            for item in listar_cola():
                datos = bajar_trabajo(item)
                if not datos:
                    log("no pude leer", item["nombre"])
                    continue
                trabajos.append((item, datos))
            # Los manuales primero: son un solo corte (1-2 min) y
            # el usuario los esta esperando; los automaticos del
            # live pueden tardar horas.
            def _prioridad(t):
                # v34: canciones primero (las coge el hilo en
                # paralelo; aqui se saltan pa' no duplicar).
                if es_canciones(t[1]):
                    return 0
                c = t[1].get("cfg") or {}
                if c.get("manual_ini") is not None:
                    return 1
                return 2
            trabajos.sort(key=_prioridad)
            for item, trabajo in trabajos:
                if es_canciones(trabajo):
                    continue  # lo procesa el hilo de canciones
                log("encontre", item["nombre"])
                if borrar_trabajo(item):
                    if procesar(trabajo) == "actualizar":
                        # v35: bajar la version nueva y cerrarse;
                        # el .bat reabre el vigilante en 10 s y
                        # reanuda el live (trabajo_en_curso.json).
                        _actualizar_y_salir()
                        return
                else:
                    log("no pude tomar", item["nombre"], "- lo intento luego")
        except Exception as e:
            log("error mirando la cola:", str(e)[:150])
        time.sleep(30)

if __name__ == "__main__":
    main()
