# -*- coding: utf-8 -*-
"""
ChipeoClip - Motor de clips (Fase 1)
Descarga un video por link (con yt-dlp) o usa un archivo local,
y saca clips cortos en vertical (1080x1920) u horizontal (1920x1080),
con marca de agua de texto, usando FFmpeg.

Todo gratis y de codigo abierto: yt-dlp + FFmpeg.
"""
import os
import re
import shutil
import subprocess
import sys
import threading
import time


def _ruta_bin(nombre):
    """Busca ffmpeg/ffprobe: primero dentro del programa (.exe), luego en el sistema."""
    import shutil
    exe = nombre + (".exe" if os.name == "nt" else "")
    bases = []
    if getattr(sys, "_MEIPASS", None):
        bases.append(sys._MEIPASS)
    bases.append(os.path.dirname(os.path.abspath(sys.executable)))
    bases.append(os.path.dirname(os.path.abspath(__file__)))
    for base in bases:
        cand = os.path.join(base, exe)
        if os.path.isfile(cand):
            return cand
    encontrado = shutil.which(exe) or shutil.which(nombre)
    return encontrado or exe


FFMPEG = _ruta_bin("ffmpeg")
FFPROBE = _ruta_bin("ffprobe")


def hay_ffmpeg():
    import shutil
    return os.path.isfile(FFMPEG) or shutil.which(FFMPEG) is not None


def ubicacion_ffmpeg_ytdlp():
    """La CARPETA del ffmpeg INCLUIDO en el programa, para
    pasársela a yt-dlp como ffmpeg_location.

    Falla real de la 1.16 en la PC del dueño: yt-dlp busca
    ffmpeg en el PATH del sistema y NO lo encuentra aunque
    el .exe lo trae dentro (_MEIPASS); al unir el video y
    el audio por separado, la descarga moría con "ffmpeg is
    not installed. Aborting due to --abort-on-error".
    Búsqueda: primero el FFMPEG ya resuelto por _ruta_bin;
    si no aparece como archivo, se busca ffmpeg junto al
    ejecutable, en _MEIPASS y en la carpeta del programa.
    Devuelve la carpeta, o None si no hay ninguno."""
    candidatos = []
    if FFMPEG:
        candidatos.append(FFMPEG)
    nombre = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    bases = []
    if getattr(sys, "_MEIPASS", None):
        bases.append(sys._MEIPASS)
    bases.append(os.path.dirname(os.path.abspath(
        sys.executable)))
    bases.append(os.path.dirname(os.path.abspath(__file__)))
    for base in bases:
        candidatos.append(os.path.join(base, nombre))
    for cand in candidatos:
        if cand and os.path.isfile(cand):
            return os.path.dirname(os.path.abspath(cand))
    return None


def _opciones_ytdlp(opciones):
    """Agrega ffmpeg_location a las opciones de yt-dlp:
    TODA llamada que pueda unir formatos usa el ffmpeg
    INCLUIDO en el programa, nunca el del PATH (1.17)."""
    loc = ubicacion_ffmpeg_ytdlp()
    if loc:
        opciones["ffmpeg_location"] = loc
    return opciones


def _error_descarga_amable(e):
    """El error de una descarga, en español simple y con la
    causa real (1.17): nada del texto crudo en inglés de
    yt-dlp que el dueño vio en su PC."""
    detalle = str(e)
    bajo = detalle.lower()
    if "ffmpeg" in bajo and ("not installed" in bajo
                             or "not found" in bajo
                             or "aborting" in bajo):
        return ("No se pudo descargar el video: el programa "
                "no encontró su ffmpeg interno (la pieza que "
                "une el video y el audio al bajarlo). Cierra "
                "el programa y vuelve a abrirlo; si sigue "
                "fallando, baja el programa otra vez completo "
                "y revisa que el antivirus no le haya borrado "
                "archivos.")
    if "unsupported url" in bajo:
        return ("No se pudo descargar el video: ese link no "
                "se pudo leer. Revisa que el link esté "
                "completo y sea de un video o una transmisión.")
    return ("No se pudo descargar el video. Revisa el link "
            "y tu conexión a internet.\n" + detalle)



def _sin_ventana():
    """En Windows, evita que FFmpeg abra ventanas negras de consola."""
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def _run(cmd, progress=None, progress_value=None, cwd=None,
         timeout=None):
    """Ejecuta un comando y lanza error si falla. Con
    timeout (segundos), un ffmpeg/ffprobe colgado NO se
    queda para siempre: se mata y se lanza error (1.20 —
    antes las llamadas del visor no tenían límite y un
    proceso pegado dejaba el visor en «Cargando…» eterno).

    1.20: el proceso nace por _popen_registrado, igual que
    los de larga duración: así el cierre del programa y el
    botón «Limpiar» también pueden detener un render o una
    unión de descarga que esté en curso, en vez de que el
    ffmpeg siga trabajando por su cuenta."""
    proc = _popen_registrado(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, cwd=cwd, creationflags=_sin_ventana())
    try:
        _salida, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except Exception:
            pass
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
        raise RuntimeError(
            "Una parte del programa tardó demasiado y se "
            "detuvo para no quedarse pegada.")
    if proc.returncode != 0:
        raise RuntimeError(err[-1500:] if err else "Error desconocido")
    if progress and progress_value is not None:
        progress(progress_value)
    return proc


# ---------- Registro de procesos hijos (1.20) ----------
# Todo ffmpeg de LARGA duración (monitor de en vivo,
# retransmisión, canal de frames del visor) nace por
# _popen_registrado y queda anotado aquí. Al cerrar el
# programa, la app llama matar_procesos_hijos() y ninguno
# queda huérfano trabajando con la ventana ya cerrada
# (falla real reportada por el dueño: cerraba el programa
# y «se quedaba abierto», con procesos vivos detrás).
_PROCESOS_VIVOS = set()
_PROCESOS_CANDADO = threading.Lock()
# PIDs INTOCABLES (1.22): procesos que matar_procesos_hijos
# NUNCA debe matar aunque quedaran en el registro. Lo usa el
# actualizador: su .bat nace desacoplado del programa y tiene
# que SOBREVIVIR al cierre limpio para poder reemplazar el
# .exe y reabrirlo (falla real de la 1.21: al actualizar de
# la 1.20 a la 1.21 el programa «se cerró y se quedó
# cerrado»).
_PIDS_EXCLUIDOS = set()


def excluir_proceso(pid):
    """Marca un PID como intocable para el cierre limpio."""
    try:
        if pid:
            with _PROCESOS_CANDADO:
                _PIDS_EXCLUIDOS.add(int(pid))
    except Exception:
        pass


def _popen_registrado(cmd, **kwargs):
    """subprocess.Popen anotado en el registro de procesos
    vivos; se desanota solo cuando el proceso termina."""
    proc = subprocess.Popen(cmd, **kwargs)
    with _PROCESOS_CANDADO:
        _PROCESOS_VIVOS.add(proc)

    def _vigilar():
        try:
            proc.wait()
        except Exception:
            pass
        with _PROCESOS_CANDADO:
            _PROCESOS_VIVOS.discard(proc)

    threading.Thread(target=_vigilar, daemon=True).start()
    return proc


def procesos_hijos_vivos():
    """Los procesos hijos que siguen vivos ahora mismo."""
    with _PROCESOS_CANDADO:
        vivos = [p for p in _PROCESOS_VIVOS
                 if p.poll() is None
                 and p.pid not in _PIDS_EXCLUIDOS]
        _PROCESOS_VIVOS.intersection_update(vivos)
    return vivos


def matar_procesos_hijos(espera=3.0):
    """Termina TODOS los procesos hijos registrados
    (primero suave, después a la fuerza) y espera a que
    mueran. Devuelve cuántos había vivos. Lo usa la app
    al cerrar: ningún ffmpeg queda huérfano."""
    vivos = procesos_hijos_vivos()
    for proc in vivos:
        try:
            proc.terminate()
        except Exception:
            pass
    limite = time.monotonic() + max(0.0, espera)
    for proc in vivos:
        try:
            proc.wait(timeout=max(0.0, limite - time.monotonic()))
        except Exception:
            pass
    for proc in vivos:
        if proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
    for proc in vivos:
        try:
            proc.wait(timeout=2)
        except Exception:
            pass
    return len(vivos)


def download_subtitles(url, out_dir):
    """
    Baja los subtítulos del video (los que trae YouTube, automáticos o
    manuales, en español si hay) y los deja como subs.srt en out_dir.
    Devuelve la ruta del .srt o None si el video no tiene subtítulos.
    """
    os.makedirs(out_dir, exist_ok=True)
    # Borrar subtítulos de videos anteriores: si no, se podría devolver
    # por error el subtítulo de otro video cuando este no trae ninguno.
    for nombre in os.listdir(out_dir):
        if nombre.startswith("subs") and nombre.endswith(".srt"):
            try:
                os.remove(os.path.join(out_dir, nombre))
            except OSError:
                pass
    try:
        import yt_dlp
    except ImportError:
        return None
    opciones = _opciones_ytdlp({
        "skip_download": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": ["es.*", "es", "en.*", "en"],
        "subtitlesformat": "srt/best",
        "outtmpl": os.path.join(out_dir, "subs.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
    })
    try:
        with yt_dlp.YoutubeDL(opciones) as ydl:
            ydl.download([url])
    except Exception:
        return None
    for nombre in sorted(os.listdir(out_dir)):
        if nombre.startswith("subs") and nombre.endswith(".srt"):
            destino = os.path.join(out_dir, "subs.srt")
            origen = os.path.join(out_dir, nombre)
            if origen != destino:
                os.replace(origen, destino)
            return destino
    return None


def extraer_subtitulos_incrustados(video_path, out_dir):
    """Si el ARCHIVO de video trae una pista de subtítulos
    incrustada, la extrae como subs.srt en out_dir y devuelve
    su ruta; si no trae ninguna o no se puede, devuelve None.

    (1.17) Antes solo se buscaban subtítulos en los LINKS
    (download_subtitles); con un archivo local ni se intentaba
    y el clip salía sin texto EN SILENCIO — la falla que el
    dueño vio en su clip Gamer de la 1.16."""
    try:
        r = subprocess.run(
            [FFPROBE, "-v", "error", "-select_streams", "s",
             "-show_entries", "stream=index", "-of", "csv=p=0",
             video_path],
            capture_output=True, text=True,
            creationflags=_sin_ventana(), timeout=30)
        if not r.stdout.strip():
            return None
    except Exception:
        return None
    os.makedirs(out_dir, exist_ok=True)
    destino = os.path.join(out_dir, "subs.srt")
    try:
        r = subprocess.run(
            [FFMPEG, "-y", "-v", "error", "-i", video_path,
             "-map", "0:s:0", "-c:s", "srt", destino],
            capture_output=True, timeout=180,
            creationflags=_sin_ventana())
    except Exception:
        return None
    if r.returncode == 0 and os.path.isfile(destino) \
            and os.path.getsize(destino) > 0:
        return destino
    try:
        os.remove(destino)
    except OSError:
        pass
    return None


# ---------- Texto en pantalla: animaciones de subtítulos (1.16) --
# Cada modo tiene su sección "Texto en pantalla": interruptor
# Sí/No y la ANIMACIÓN con que el texto sale quemado en el video:
# - "completo": la frase completa de una vez (el .srt tal cual,
#   como se quemaba hasta la 1.15).
# - "color": la frase completa, y la palabra que se está hablando
#   cambia de color (karaoke/resaltado celeste, el estilo podcast).
# - "apareciendo": las palabras van apareciendo una a una según
#   se van hablando, acumulándose hasta completar la frase.
# "color" y "apareciendo" se queman con un .ass generado aquí.
# El .srt solo trae tiempos POR FRASE, no por palabra: los
# tiempos de cada palabra se REPARTEN en partes iguales dentro
# de su frase (aproximación; si la fuente trajera tiempos por
# palabra, habría que leerlos de ahí).

ANIMACIONES_TEXTO = ("completo", "color", "apareciendo")
_COLOR_RESALTE_ASS = "&HF8BD38&"  # celeste #38bdf8 en formato ASS (BGR)

# Estilo de texto ELEGIDO por el dueño (1.22, punto G: «la
# letra actual es fea»): fuente, color y tamaño de los
# subtítulos/textos de los clips. La app lo fija desde su
# selector (y lo guarda en la configuración); sin fijar,
# el estilo es el de siempre (DejaVu Sans, blanco, tamaño
# normal). El color va en formato ASS (&HAABBGGRR).
_TEXTO_ESTILO = {"fuente": None, "color": None, "escala": 1.0}

# Color de RESALTE del karaoke ELEGIBLE (1.26, espejo de la
# web): en la animación "color" las palabras salen en el
# color del texto y la palabra que se está hablando se
# pinta de ESTE color, el que el dueño elija (azul por
# defecto en la web; aquí el histórico celeste si no se
# fija nada). Va en formato ASS (&HAABBGGRR).
_TEXTO_RESALTE = {"color": None}


def fijar_color_resalte(color_ass):
    """Fija el color de resalte del karaoke (formato ASS)
    o None para volver al celeste de siempre."""
    _TEXTO_RESALTE["color"] = color_ass or None


def color_resalte_actual():
    return _TEXTO_RESALTE["color"] or _COLOR_RESALTE_ASS


def fijar_estilo_texto(fuente=None, color=None, escala=1.0,
                       resalte=None):
    """Fija el estilo de texto de los clips (fuente de
    Windows por nombre, color ASS, escala de tamaño y,
    desde la 1.26, color de resalte del karaoke)."""
    _TEXTO_ESTILO["fuente"] = fuente or None
    _TEXTO_ESTILO["color"] = color or None
    try:
        escala = float(escala)
    except (TypeError, ValueError):
        escala = 1.0
    _TEXTO_ESTILO["escala"] = min(2.0, max(0.5, escala))
    if resalte is not None:
        fijar_color_resalte(resalte)


def estilo_texto_actual():
    return dict(_TEXTO_ESTILO)


def _parse_srt(ruta):
    """Lee un .srt y devuelve [(inicio_s, fin_s, texto), ...]."""
    import re
    try:
        with open(ruta, encoding="utf-8", errors="replace") as f:
            contenido = f.read()
    except OSError:
        return []
    cues = []
    bloques = re.split(r"\n\s*\n", contenido.replace("\r\n", "\n"))
    patron = re.compile(
        r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*"
        r"(\d+):(\d+):(\d+)[,.](\d+)")
    for bloque in bloques:
        m = patron.search(bloque)
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        ini = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000.0
        fin = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000.0
        texto = bloque[m.end():].strip()
        texto = " ".join(
            linea.strip() for linea in texto.splitlines()
            if linea.strip() and not linea.strip().isdigit())
        if texto and fin > ini:
            cues.append((ini, fin, texto))
    return cues


def _srt_tiempo(segundos):
    s = max(0.0, float(segundos))
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    ss = int(s % 60)
    ms = int(round((s - int(s)) * 1000))
    if ms == 1000:
        ss += 1
        ms = 0
    return f"{h:02d}:{m:02d}:{ss:02d},{ms:03d}"


def _srt_desplazado(srt_path, out_path, offset):
    """Escribe una copia del .srt con todos los tiempos corridos
    `offset` segundos hacia atrás (para quemar subtítulos en un
    tramo recortado que empieza en `offset` del video original).
    Devuelve out_path, o None si no quedó ninguna frase."""
    cues = _parse_srt(srt_path)
    bloques = []
    for ini, fin, texto in cues:
        ini2, fin2 = ini - offset, fin - offset
        if fin2 <= 0:
            continue
        bloques.append(
            f"{len(bloques) + 1}\n{_srt_tiempo(max(0.0, ini2))} --> "
            f"{_srt_tiempo(fin2)}\n{texto}")
    if not bloques:
        return None
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n\n".join(bloques) + "\n")
    return out_path


def _ass_tiempo(segundos):
    s = max(0.0, float(segundos))
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    ss = s % 60
    return f"{h}:{m:02d}:{ss:05.2f}"


# Estilos de texto en pantalla (1.17): dónde y qué tan grande se
# quema el texto de lo que se habla.
#   "normal":  abajo, tamaño de siempre (todos los modos).
#   "centro":  GRANDE en el MEDIO de la pantalla (Podcast de dos
#              personas, estilo la foto "TO GET STARTED").
#   "titular": GRANDE en el MEDIO, estilo titular (Gamer, estilo
#              "INSANE CLUTCH" de la foto del dueño).
# (PlayResX, PlayResY, Fontsize, Alignment ASS, MarginV)
_ESTILOS_TEXTO_ASS = {
    "normal": (640, 360, 30, 2, 36),
    "centro": (1080, 1920, 64, 5, 0),
    "titular": (1080, 1920, 84, 5, 0),
}


def generar_ass_animado(srt_path, out_ass, animacion,
                        estilo="normal"):
    """Genera el .ass con la animación pedida ("color" o
    "apareciendo") desde el .srt. Devuelve out_ass, o None si el
    .srt no traía frases utilizables.

    `estilo` (1.17): "normal" quema el texto abajo como siempre;
    "centro"/"titular" lo queman GRANDE en el medio de la
    pantalla. Con estilo distinto de "normal" también se acepta
    la animación "completo" (la frase entera de una vez, sin
    resaltar palabras), que en el estilo normal no pasa por
    aquí (se copia el .srt tal cual)."""
    if estilo not in _ESTILOS_TEXTO_ASS:
        estilo = "normal"
    res_x, res_y, tamano, alineacion, margen_v = \
        _ESTILOS_TEXTO_ASS[estilo]
    # Estilo elegido por el dueño (1.22): su fuente, su
    # color y su tamaño mandan sobre los de siempre.
    fuente_txt = _TEXTO_ESTILO["fuente"] or "DejaVu Sans"
    color_txt = _TEXTO_ESTILO["color"] or "&HFFFFFF"
    tamano = max(8, int(round(
        tamano * _TEXTO_ESTILO["escala"])))
    resalte = color_resalte_actual()
    if color_txt.upper() == resalte.upper():
        resalte = "&HFFFFFF"
    cues = _parse_srt(srt_path)
    if not cues:
        return None
    lineas = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {res_x}",
        f"PlayResY: {res_y}",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, "
        "SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
        f"Style: Chipeo,{fuente_txt},{tamano},{color_txt},"
        f"{color_txt},"
        "&H000000,&H64000000,-1,0,0,0,100,100,0,0,1,2,0,"
        f"{alineacion},20,20,{margen_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, "
        "MarginR, MarginV, Effect, Text",
    ]
    for ini, fin, texto in cues:
        palabras = [p.replace("{", "").replace("}", "")
                    for p in texto.split()]
        palabras = [p for p in palabras if p]
        if not palabras:
            continue
        if animacion == "completo":
            # Frase entera de una vez (solo llega aquí con un
            # estilo grande: centro/titular).
            lineas.append(
                f"Dialogue: 0,{_ass_tiempo(ini)},"
                f"{_ass_tiempo(fin)},Chipeo,,0,0,0,,"
                + " ".join(palabras))
            continue
        n = len(palabras)
        for k in range(n):
            t_ini = ini + (fin - ini) * k / n
            t_fin = ini + (fin - ini) * (k + 1) / n
            if animacion == "color":
                partes = []
                for j, p in enumerate(palabras):
                    if j == k:
                        partes.append(
                            "{\\1c" + resalte + "}" + p
                            + "{\\1c" + color_txt + "&}")
                    else:
                        partes.append(p)
                visible = " ".join(partes)
            else:  # apareciendo: se acumulan las palabras
                visible = " ".join(palabras[:k + 1])
            lineas.append(
                f"Dialogue: 0,{_ass_tiempo(t_ini)},"
                f"{_ass_tiempo(t_fin)},Chipeo,,0,0,0,,{visible}")
    carpeta = os.path.dirname(out_ass)
    if carpeta:
        os.makedirs(carpeta, exist_ok=True)
    with open(out_ass, "w", encoding="utf-8") as f:
        f.write("\n".join(lineas) + "\n")
    return out_ass


def _preparar_subs_animados(subtitle_file, out_dir, animacion,
                            nombre, estilo="normal",
                            resaltar_si_completo=False):
    """Deja los subtítulos listos para quemar en out_dir según
    la animación del modo. Devuelve (nombre_archivo, es_ass):
    - "completo": copia el .srt tal cual (es_ass=False; el
      quemado usa el force_style de siempre).
    - "color"/"apareciendo": genera <nombre>.ass (es_ass=True;
      el estilo va dentro del .ass, sin force_style).
    (None, False) si no hay subtítulos utilizables.

    `estilo` (1.17): con "centro"/"titular" el texto sale
    GRANDE en el medio y SIEMPRE se genera el .ass (también
    con la animación "completo": la frase entera, grande, en
    el medio). `resaltar_si_completo`: con la animación
    "completo" se resalta la palabra que se está diciendo,
    como en la foto de referencia del Podcast de dos personas.
    Con estilo "normal" el comportamiento es el de siempre."""
    if not subtitle_file or not os.path.isfile(subtitle_file):
        return None, False
    if animacion not in ANIMACIONES_TEXTO:
        animacion = "completo"
    if estilo not in _ESTILOS_TEXTO_ASS:
        estilo = "normal"
    if animacion == "completo" and estilo == "normal":
        destino = os.path.join(out_dir, nombre + ".srt")
        shutil.copy(subtitle_file, destino)
        return nombre + ".srt", False
    anim = animacion
    if anim == "completo" and resaltar_si_completo:
        anim = "color"
    destino = os.path.join(out_dir, nombre + ".ass")
    if generar_ass_animado(subtitle_file, destino, anim,
                           estilo=estilo):
        return nombre + ".ass", True
    # Sin frases utilizables en el .srt: se cae al modo completo.
    destino_srt = os.path.join(out_dir, nombre + ".srt")
    shutil.copy(subtitle_file, destino_srt)
    return nombre + ".srt", False


def _filtro_subs(nombre_archivo, es_ass):
    """El trozo de filtro que quema los subtítulos preparados."""
    if es_ass:
        return f"subtitles={nombre_archivo}"
    # Estilo elegido por el dueño (1.22): fuente, tamaño y
    # color también en el camino .srt (force_style).
    fuente_txt = _TEXTO_ESTILO["fuente"]
    color_txt = _TEXTO_ESTILO["color"] or "&HFFFFFF"
    tam = max(8, int(round(20 * _TEXTO_ESTILO["escala"])))
    partes = [f"FontSize={tam}",
              f"PrimaryColour={color_txt}",
              "OutlineColour=&H000000", "Outline=2",
              "Alignment=2", "MarginV=70"]
    if fuente_txt:
        partes.insert(0, f"FontName={fuente_txt}")
    estilo_sub = ",".join(partes)
    return f"subtitles={nombre_archivo}:force_style='{estilo_sub}'"


def make_cover(input_path, out_dir, vertical=True, calidad="maxima"):
    """
    Hace la carátula del video: agarra el cuadro de la mejor parte
    (la de más energía) y lo deja en tamaño completo como imagen.
    Devuelve la ruta de la carátula.
    """
    os.makedirs(out_dir, exist_ok=True)
    w, h, _crf = _dims(vertical, calidad)
    start = find_best_start(input_path, 10)
    out_path = os.path.join(out_dir, "caratula.png")
    cmd = [
        FFMPEG, "-y", "-v", "error",
        "-ss", f"{start:.2f}",
        "-i", input_path,
        "-vf", (f"scale={w}:{h}:force_original_aspect_ratio=increase,"
                f"crop={w}:{h},setsar=1"),
        "-frames:v", "1",
        out_path,
    ]
    _run(cmd)
    return out_path


def make_gamer_preview(input_path, out_png, cam_position="arriba"):
    """
    Hace una foto de ejemplo de cómo queda el modo Gamer: el juego grande
    y el cuadrito de la cámara arriba o abajo, igual que en el clip final.
    """
    if not input_path:
        # 1.18: sin ruta no se llama a ffmpeg con None (eso
        # soltaba el error en inglés "expected str, bytes or
        # os.PathLike object, not NoneType" frente al usuario).
        raise RuntimeError("Todavía no hay video para mostrar.")
    carpeta = os.path.dirname(out_png)
    if carpeta:
        os.makedirs(carpeta, exist_ok=True)
    start = find_best_start(input_path, 10)
    y_cam = "12" if cam_position == "arriba" else "H-h-12"
    filter_complex = (
        "[0:v]scale=270:480:force_original_aspect_ratio=increase,"
        "crop=270:480,setsar=1[base];"
        "[0:v]crop=iw/3:ih/3:iw-iw/3:0,scale=90:90,setsar=1[cam];"
        f"[base][cam]overlay=(W-w)/2:{y_cam}[out]"
    )
    cmd = [
        FFMPEG, "-y", "-v", "error",
        "-ss", f"{start:.2f}",
        "-i", input_path,
        "-filter_complex", filter_complex,
        "-map", "[out]",
        "-frames:v", "1",
        out_png,
    ]
    _run(cmd)
    return out_png


def video_duration_seconds(path):
    """Devuelve la duracion del video en segundos (float)."""
    cmd = [
        FFPROBE, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", path,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True,
                                timeout=20,
                                creationflags=_sin_ventana())
    except subprocess.TimeoutExpired:
        raise RuntimeError(
            "No se pudo leer el video: tardó demasiado en "
            "responder.")
    if result.returncode != 0:
        raise RuntimeError("No se pudo leer el video. Revisa que FFmpeg este instalado.")
    try:
        return float(result.stdout.strip())
    except (TypeError, ValueError):
        raise RuntimeError("No se pudo leer la duración del video.")


def _nombre_descarga_seguro(titulo):
    """El título del video convertido en nombre de archivo
    válido en Windows (1.22, punto E): sin los caracteres
    prohibidos (\\ / : * ? \" < > | ni controles), sin
    puntos ni espacios al final y con un largo prudente."""
    if not titulo:
        return ""
    malo = '\\/:*?"<>|'
    limpio = "".join(
        c if (c not in malo and ord(c) >= 32) else " "
        for c in str(titulo))
    limpio = " ".join(limpio.split()).strip(" .")
    if len(limpio) > 110:
        limpio = limpio[:110].rstrip(" .")
    return limpio


def _titulo_unico(out_dir, base):
    """`base` si está libre en la carpeta; si ya hay un
    archivo con ese nombre, «base 2», «base 3»…: las
    descargas quedan numeradas y no se mezclan (1.22)."""
    try:
        existentes = {os.path.splitext(n)[0]
                      for n in os.listdir(out_dir)}
    except OSError:
        existentes = set()
    if base not in existentes:
        return base
    n = 2
    while f"{base} {n}" in existentes:
        n += 1
    return f"{base} {n}"


_EXTS_DESCARGA = (".mp4", ".mkv", ".webm", ".mov", ".m4v")

# Limpieza rodante (1.26, dictada por el dueño): en disco
# se quedan como mucho 6 PEDAZOS del en vivo (6 × 10 min
# = 1 hora) y 50 CLIPS por carpeta; al entrar uno nuevo
# pasado el tope, se borra el más viejo. Nada de acumular
# «un grupete como de cien videítos cortos» en el disco.
MAX_PEDAZOS_EN_DISCO = 6
MAX_CLIPS_EN_CARPETA = 50


def podar_clips_carpeta(carpeta, maximo=MAX_CLIPS_EN_CARPETA):
    """Deja en `carpeta` solo los `maximo` videos más
    nuevos (por fecha de archivo) y borra los demás.
    Solo toca archivos de video de la raíz de la carpeta
    (los que empiezan por _ y las subcarpetas, fuera).
    Devuelve cuántos borró. Nunca lanza."""
    try:
        candidatos = []
        for n in os.listdir(carpeta):
            if n.startswith("_"):
                continue
            if os.path.splitext(n)[1].lower() \
                    not in _EXTS_DESCARGA:
                continue
            ruta = os.path.join(carpeta, n)
            if os.path.isfile(ruta):
                candidatos.append(ruta)
        candidatos.sort(key=lambda r: os.path.getmtime(r),
                        reverse=True)
        borrados = 0
        for ruta in candidatos[maximo:]:
            try:
                os.remove(ruta)
                borrados += 1
            except OSError:
                pass
        return borrados
    except OSError:
        return 0


def info_remota(url):
    """Metadatos de un link SIN descargar el video (1.22,
    auditoría: la previsualización al pegar el link):
    {titulo, duracion, miniatura} o None si no se pudo.
    Solo se leen los datos públicos de la página con
    yt-dlp; no baja ni un byte del video."""
    try:
        import yt_dlp
    except ImportError:
        return None
    try:
        with yt_dlp.YoutubeDL(_opciones_ytdlp({
                "skip_download": True, "quiet": True,
                "no_warnings": True})) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception:
        return None
    if not info:
        return None
    return {"titulo": info.get("title"),
            "duracion": info.get("duration"),
            "miniatura": info.get("thumbnail")}


def descargar_miniatura(url_img, destino):
    """Baja la imagen de miniatura de un link a un archivo
    local y devuelve su ruta (para mostrarla en la vista
    previa del programa sin descargar el video)."""
    import urllib.request
    req = urllib.request.Request(
        url_img, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        datos = r.read()
    carpeta = os.path.dirname(destino)
    if carpeta:
        os.makedirs(carpeta, exist_ok=True)
    with open(destino, "wb") as f:
        f.write(datos)
    return destino


def ultima_descarga(carpeta):
    """El video descargado MÁS RECIENTE de una carpeta de
    descargas (1.22): con los nombres por título ya no hay
    un único «video_completo», así que «el video de este
    modo» es el último que se bajó ahí. None si no hay."""
    try:
        candidatos = []
        for n in os.listdir(carpeta):
            if n.startswith("_") or n.endswith(".part"):
                continue
            if os.path.splitext(n)[1].lower() in _EXTS_DESCARGA:
                candidatos.append(os.path.join(carpeta, n))
    except OSError:
        return None
    if not candidatos:
        return None
    return max(candidatos, key=lambda r: os.path.getmtime(r))


# ============================================================
# DESCARGAS CON TODAS LAS CONEXIONES (1.31)
# El dueño midió su queja en pantalla: el programa bajaba con
# UNA sola conexión y el servidor frena cada conexión por su
# cuenta (su En vivo enseñó 0,2 MB/s teniendo internet de
# sobra). La cura es bajar con MUCHAS conexiones a la vez:
#
# - Videos grabados (archivos sueltos por HTTP): los baja
#   aria2c con 16 conexiones (yt-dlp lo maneja como su
#   descargador externo y él mismo le pasa -x16 -s16 -k1M).
#   aria2c no cabe en el .exe sin tocar el empaquetado, así
#   que el programa lo trae UNA sola vez (~2,5 MB) desde la
#   release oficial de aria2 en GitHub, verificando el
#   SHA-256 del .zip Y del .exe contra los valores fijados
#   aquí abajo: si un solo byte no cuadra, no se instala
#   nada. Queda en ~/ChipeoClip/bin (sobrevive a las
#   actualizaciones). Si la descarga de aria2c falla, o si
#   aria2c falla al bajar un video (antivirus, servidor que
#   no lo acepta), se reintenta con la descarga nativa de
#   yt-dlp de siempre: la velocidad NUNCA tumba la descarga.
# - Videos en pedazos (HLS/DASH): yt-dlp baja los fragmentos
#   en paralelo (concurrent_fragment_downloads del perfil).
# - En vivo: los segmentos HLS pasan por la precarga en
#   paralelo de _PrecargaHLS (más abajo, junto al monitor).
# ============================================================

ARIA2_ZIP_URL = ("https://github.com/aria2/aria2/releases/"
                 "download/release-1.37.0/"
                 "aria2-1.37.0-win-64bit-build1.zip")
ARIA2_ZIP_SHA256 = ("67d015301eef0b612191212d564c5bb0a14b5b9c"
                    "4796b76454276a4d28d9b288")
ARIA2_EXE_SHA256 = ("be2099c214f63a3cb4954b09a0becd6e2e34660"
                    "b886d4c898d260febfe9d70c2")
_ARIA2 = {"ruta": None, "resuelto": False}


def _aria2c_presente():
    """aria2c ya disponible SIN bajar nada: junto al programa
    (si un día se empaqueta), en la carpeta de datos del
    programa (~/ChipeoClip/bin, donde lo deja la descarga
    verificada) o en el PATH del sistema."""
    nombre = "aria2c.exe" if os.name == "nt" else "aria2c"
    bases = []
    if getattr(sys, "_MEIPASS", None):
        bases.append(sys._MEIPASS)
    bases.append(os.path.dirname(os.path.abspath(sys.executable)))
    bases.append(os.path.dirname(os.path.abspath(__file__)))
    bases.append(os.path.join(os.path.expanduser("~"),
                              "ChipeoClip", "bin"))
    for base in bases:
        cand = os.path.join(base, nombre)
        if os.path.isfile(cand):
            return cand
    return shutil.which(nombre)


def _aria2c_descargar():
    """Trae el aria2c oficial a ~/ChipeoClip/bin verificando
    hashes. Cualquier problema (red, hash distinto, zip raro)
    devuelve None y no deja nada a medias."""
    if os.name != "nt":
        return None
    import hashlib
    import io as _io
    import urllib.request
    import zipfile
    destino_dir = os.path.join(os.path.expanduser("~"),
                               "ChipeoClip", "bin")
    destino = os.path.join(destino_dir, "aria2c.exe")
    try:
        req = urllib.request.Request(
            ARIA2_ZIP_URL, headers={"User-Agent": "ChipeoClip"})
        with urllib.request.urlopen(req, timeout=30) as r:
            datos = r.read()
        if hashlib.sha256(datos).hexdigest() != ARIA2_ZIP_SHA256:
            return None
        with zipfile.ZipFile(_io.BytesIO(datos)) as z:
            nombres = [n for n in z.namelist()
                       if n.endswith("aria2c.exe")]
            if not nombres:
                return None
            exe = z.read(nombres[0])
        if hashlib.sha256(exe).hexdigest() != ARIA2_EXE_SHA256:
            return None
        os.makedirs(destino_dir, exist_ok=True)
        tmp = destino + ".tmp"
        with open(tmp, "wb") as f:
            f.write(exe)
        os.replace(tmp, destino)
        return destino
    except Exception:
        return None


def ruta_aria2c():
    """La ruta de aria2c o None. Se resuelve UNA vez por
    sesión: buscar el que ya está y, solo en Windows, intentar
    la descarga verificada una vez; si no se puede, la sesión
    entera sigue con la descarga nativa."""
    if _ARIA2["resuelto"]:
        return _ARIA2["ruta"]
    _ARIA2["resuelto"] = True
    _ARIA2["ruta"] = _aria2c_presente() or _aria2c_descargar()
    return _ARIA2["ruta"]


def download_video(url, out_dir, progress=None, live_from_start=False):
    """
    Descarga el video completo de un link (YouTube, TikTok, Kick, etc.)
    usando yt-dlp. Devuelve la ruta del archivo descargado.
    Con live_from_start=True (modo En vivo) baja la transmisión desde
    el principio, como se usa para los en vivo de YouTube.

    1.22 (punto E): el archivo se guarda con EL MISMO
    TÍTULO que el video tiene en su página (saneado para
    Windows y numerado si ya hay otro con ese título:
    «Título.mp4», «Título 2.mp4»…). Si el título no se
    puede leer (p. ej. un en vivo raro), se cae al nombre
    de siempre, «video_completo».
    """
    os.makedirs(out_dir, exist_ok=True)
    try:
        import yt_dlp
    except ImportError:
        raise RuntimeError("Falta yt-dlp. Instálalo con: pip install yt-dlp")
    # El título se lee ANTES de bajar (metadatos de yt-dlp).
    titulo = None
    try:
        with yt_dlp.YoutubeDL(_opciones_ytdlp({
                "skip_download": True, "quiet": True,
                "no_warnings": True})) as ydl_info:
            info_previa = ydl_info.extract_info(url, download=False)
            if info_previa:
                titulo = info_previa.get("title")
    except Exception:
        titulo = None
    base = _nombre_descarga_seguro(titulo) or "video_completo"
    nombre_final = _titulo_unico(out_dir, base)
    # Restos .part de ESTE mismo nombre fuera (una descarga
    # cortada con el mismo título no debe contaminar).
    for nombre in os.listdir(out_dir):
        if nombre.startswith(nombre_final + ".") \
                and nombre.endswith(".part"):
            try:
                os.remove(os.path.join(out_dir, nombre))
            except OSError:
                pass
    out_template = os.path.join(out_dir, nombre_final + ".%(ext)s")
    if progress:
        progress(5)
    try:
        import yt_dlp
    except ImportError:
        raise RuntimeError("Falta yt-dlp. Instálalo con: pip install yt-dlp")
    def _hook(d):
        if progress and d.get("status") == "downloading":
            total_b = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            bajado = d.get("downloaded_bytes", 0)
            if total_b > 0:
                progress(5 + int(80 * bajado / total_b))
        elif progress and d.get("status") == "finished":
            progress(90)

    base_opciones = {
        "format": "bv*+ba/b",
        "merge_output_format": "mp4",
        "outtmpl": out_template,
        "quiet": True,
        "no_warnings": True,
        "live_from_start": live_from_start,
        "progress_hooks": [_hook],
        # Rendimiento (1.16, reforzado en 1.17): los
        # fragmentos del video se bajan EN PARALELO para
        # aprovechar todo el internet de la PC, no un solo
        # hilo de descarga. 1.18: cuántos a la vez lo dice el
        # perfil de la PC; 1.31: sin perfil, 16 (antes 8).
        "concurrent_fragment_downloads":
            _perfil_valor("fragmentos_descarga", 16),
    }

    def _intentar(con_aria2):
        opciones = dict(base_opciones)
        if con_aria2:
            opciones["external_downloader"] = aria2
        with yt_dlp.YoutubeDL(_opciones_ytdlp(opciones)) as ydl:
            ydl.download([url])

    # 1.31: con aria2c, yt-dlp NO reporta el avance por sus
    # ganchos (comprobado midiéndolo: el gancho no recibe ni
    # una muestra en toda la descarga), así que el progreso
    # se vigila por el TAMAÑO de los .part que aria2c va
    # escribiendo, contra el total estimado de los formatos
    # pedidos. La barra del dueño sigue subiendo igual.
    aria2 = None if live_from_start else ruta_aria2c()
    parar_poll = threading.Event()

    def _vigilar_tamano():
        total_est = 0
        if info_previa:
            for f in (info_previa.get("requested_formats")
                      or []):
                total_est += (f.get("filesize")
                              or f.get("filesize_approx") or 0)
            if not total_est:
                total_est = (info_previa.get("filesize")
                             or info_previa.get("filesize_approx")
                             or 0)
        if not total_est:
            return
        mayor = 0
        while not parar_poll.wait(0.3):
            try:
                suma = 0
                for nombre in os.listdir(out_dir):
                    if nombre.startswith(nombre_final + ".") \
                            and ".part" in nombre:
                        try:
                            suma += os.path.getsize(
                                os.path.join(out_dir, nombre))
                        except OSError:
                            pass
                if suma > mayor:
                    mayor = suma
                    if progress:
                        progress(5 + int(80 * min(
                            1.0, mayor / total_est)))
            except Exception:
                pass

    try:
        if aria2:
            threading.Thread(target=_vigilar_tamano,
                             daemon=True).start()
        try:
            _intentar(bool(aria2))
        finally:
            parar_poll.set()
    except Exception as e:
        if not aria2:
            raise RuntimeError(_error_descarga_amable(e))
        # aria2c falló bajando ESTE video: fuera sus .part
        # (escribe los pedazos desordenados; la descarga
        # nativa no puede continuar sobre ese archivo) y se
        # reintenta UNA vez a la manera de siempre antes de
        # rendirse. La velocidad nunca tumba la descarga.
        for nombre in os.listdir(out_dir):
            if nombre.startswith(nombre_final + ".") \
                    and ".part" in nombre:
                try:
                    os.remove(os.path.join(out_dir, nombre))
                except OSError:
                    pass
        try:
            _intentar(False)
        except Exception as e2:
            raise RuntimeError(_error_descarga_amable(e2))
    for name in sorted(os.listdir(out_dir)):
        if os.path.splitext(name)[0] == nombre_final \
                and not name.endswith(".part"):
            return os.path.join(out_dir, name)
    raise RuntimeError("La descarga termino pero no se encontro el archivo.")


# ---------- Modo En vivo CONTINUO (1.14) ----------
# Antes el modo En vivo usaba download_video(live_from_start=True):
# bajaba la transmisión COMPLETA desde el principio y la barra se
# quedaba en 5% porque un en vivo no tiene total_bytes que reportar.
# Ahora el en vivo se VE: ffmpeg lee el stream desde el borde en vivo
# y lo escribe en segmentos cortos dentro de un buffer RODANTE
# (carpeta _buffer_en_vivo dentro de out_dir). Solo se conservan los
# últimos buffer_minutes minutos de segmentos; los viejos se borran
# sobre la marcha, así un live de 12 o 24 horas NO llena el disco.
# De cada segmento terminado se mide la energía del audio y, si un
# segmento suena mucho más fuerte que el promedio de los anteriores
# (bulla, risas, emoción), se genera un clip en out_dir sin dejar
# de mirar el stream.


def _mejor_variante_hls(url):
    """Si la URL es una lista HLS MAESTRA (varias calidades
    en un mismo link), devuelve la variante de MAYOR
    calidad — más resolución y, a igual resolución, más
    ancho de banda. Dejado solo, ffmpeg puede quedarse
    con una rendition baja y el en vivo se bajaría en
    mala calidad sin que nadie lo note (pedido del
    dueño: máxima calidad siempre, sin caer en silencio
    a una baja). Si no es lista maestra o algo falla,
    devuelve la URL tal cual: esto nunca tumba el vivo."""
    try:
        if not isinstance(url, str) or not url.lower().startswith(
                ("http://", "https://")):
            return url
        if ".m3u8" not in url.lower():
            return url
        import re as _re
        import urllib.parse as _up
        import urllib.request as _ur
        req = _ur.Request(url, headers={"User-Agent":
                                        "Mozilla/5.0"})
        with _ur.urlopen(req, timeout=10) as r:
            texto = r.read(262144).decode("utf-8", "replace")
        if "#EXT-X-STREAM-INF" not in texto:
            return url
        mejor = None
        lineas = texto.splitlines()
        for i, ln in enumerate(lineas):
            if not ln.startswith("#EXT-X-STREAM-INF"):
                continue
            mb = _re.search(r"BANDWIDTH=(\d+)", ln)
            mr = _re.search(r"RESOLUTION=(\d+)x(\d+)", ln)
            banda = int(mb.group(1)) if mb else 0
            altura = int(mr.group(2)) if mr else 0
            uri = ""
            for sig in lineas[i + 1:]:
                sig = sig.strip()
                if sig and not sig.startswith("#"):
                    uri = sig
                    break
            if not uri:
                continue
            clave = (altura, banda)
            if mejor is None or clave > mejor[0]:
                mejor = (clave, uri)
        if mejor is None:
            return url
        return _up.urljoin(url, mejor[1])
    except Exception:
        return url


def _resolver_stream_en_vivo(url):
    """
    Devuelve la lista de URLs directas del stream EN VIVO (borde en
    vivo, SIN live_from_start). Si url ya es un archivo local o una
    URL directa de stream, se usa tal cual. Con yt-dlp se pide la
    info sin descargar; nunca se pide la transmisión desde el
    principio.
    """
    if os.path.isfile(url):
        return [url]
    if url.startswith("file://"):
        return [url]
    if any(url.lower().split("?")[0].endswith(ext)
           for ext in (".m3u8", ".mpd", ".mp4", ".ts")):
        # Link directo: si es lista maestra, la mejor
        # variante; si no, tal cual.
        return [_mejor_variante_hls(url)]
    try:
        import yt_dlp
    except ImportError:
        raise RuntimeError("Falta yt-dlp. Instálalo con: pip install yt-dlp")
    opciones = _opciones_ytdlp({
        "format": "bv*+ba/best",
        "quiet": True,
        "no_warnings": True,
        # Clave del arreglo: SIN live_from_start. Se entra al borde
        # en vivo (lo que está pasando AHORA), no al principio.
        "live_from_start": False,
    })
    with yt_dlp.YoutubeDL(opciones) as ydl:
        info = ydl.extract_info(url, download=False)
    if info and "entries" in info and info["entries"]:
        info = info["entries"][0]
    if not info:
        raise RuntimeError("No se pudo leer la transmisión en vivo.")
    directa = info.get("url")
    if directa:
        return [_mejor_variante_hls(directa)]
    pedidas = info.get("requested_formats") or []
    urls = [_mejor_variante_hls(f.get("url"))
            for f in pedidas if f.get("url")]
    if urls:
        return urls
    raise RuntimeError("No se encontró la dirección directa del en vivo.")


# ============================================================
# RETRANSMITIR EN VIVO (1.19): mandar la señal de un en vivo de
# YouTube a Facebook en tiempo real, por RTMP, mientras el
# programa sigue sacando sus cortes de ese mismo en vivo por
# su lado. La retransmisión es un proceso ffmpeg APARTE: no
# toca el monitor de en vivo ni los trabajos de clips.
# La clave de Facebook (empieza por FB-) la copia el dueño del
# Live Producer de su página y va SOLO como clave del destino
# RTMP; nunca se mezcla con el link de YouTube.
# ============================================================

DESTINO_RTMP_FACEBOOK = "rtmps://live-api-s.facebook.com:443/rtmp/"


def clave_fb_valida(clave):
    """La clave de retransmisión de Facebook empieza por FB- y
    viene completa (la parte después de FB- no es corta)."""
    if not isinstance(clave, str):
        return False
    clave = clave.strip()
    return clave.startswith("FB-") and len(clave) > 3


def destino_rtmp_facebook(clave):
    """Arma la dirección RTMP de Facebook con la clave guardada.
    Si la clave no sirve, error en español simple, sin tecnicismos."""
    clave = (clave or "").strip()
    if not clave_fb_valida(clave):
        raise ValueError(
            "La clave de Facebook no está bien: debe empezar por "
            "FB- y pegarse completa, tal como sale en el Live "
            "Producer de tu página.")
    return DESTINO_RTMP_FACEBOOK + clave


def detectar_en_vivo(url):
    """
    Mira un link SIN descargar nada y dice qué es:
    {"titulo", "es_vivo", "es_canal", "url_vivo"}.
    - Link de un live en curso  -> es_vivo True.
    - Link de un CANAL          -> es_canal True; si el canal
      tiene un en vivo en curso, es_vivo True y url_vivo trae
      el link de ESE en vivo.
    - Video normal o archivo    -> es_vivo False.
    Los errores salen en español simple.
    """
    url = (url or "").strip()
    if not url:
        raise ValueError("Pega primero el link del canal o del live.")
    if os.path.isfile(url):
        return {"titulo": os.path.basename(url), "es_vivo": False,
                "es_canal": False, "url_vivo": None, "es_archivo": True}
    try:
        import yt_dlp
    except ImportError:
        raise RuntimeError("Falta una pieza del programa para leer "
                           "el link. Reinstala ChipeoClip.")
    opciones = _opciones_ytdlp({
        "quiet": True,
        "no_warnings": True,
        "live_from_start": False,
        "extract_flat": False,
    })
    try:
        with yt_dlp.YoutubeDL(opciones) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception:
        raise RuntimeError(
            "No se pudo cargar ese link. Revisa que esté bien "
            "escrito y que el canal o el video exista.")
    if not info:
        raise RuntimeError(
            "No se pudo cargar ese link. Revisa que esté bien "
            "escrito y que el canal o el video exista.")
    entradas = info.get("entries")
    if entradas:
        # Es un canal o una lista: se busca un en vivo en curso.
        for entrada in entradas:
            if entrada and entrada.get("is_live"):
                return {"titulo": entrada.get("title") or "",
                        "es_vivo": True, "es_canal": True,
                        "url_vivo": (entrada.get("webpage_url")
                                     or entrada.get("url")),
                        "es_archivo": False}
        return {"titulo": info.get("title") or info.get("uploader") or "",
                "es_vivo": False, "es_canal": True,
                "url_vivo": None, "es_archivo": False}
    return {"titulo": info.get("title") or "",
            "es_vivo": bool(info.get("is_live")),
            "es_canal": False,
            "url_vivo": None, "es_archivo": False}


def retransmitir_live(url, clave_fb, on_status=None, stop_event=None,
                      max_reintentos=10):
    """
    Retransmite un en vivo de YouTube a Facebook en tiempo real.

    - Lee la señal del live con la misma resolución de stream
      del monitor de en vivo y la empuja por RTMP a Facebook
      con la clave guardada, en un ffmpeg independiente: el
      trabajo de clips/en vivo del programa NO se detiene.
    - on_status(info): info es un dict con "estado" (texto en
      español) y "segundos" (tiempo retransmitiendo).
    - stop_event: threading.Event; al activarse, la
      retransmisión se para LIMPIO (se cierra el ffmpeg).
    - Si la señal se corta a mitad de camino, reconecta sola
      (hasta max_reintentos) volviendo a resolver el stream,
      porque las direcciones directas caducan.
    Devuelve {"ok": bool, "mensaje": texto, "segundos": float}.
    """
    import threading
    if stop_event is None:
        stop_event = threading.Event()
    destino = destino_rtmp_facebook(clave_fb)
    inicio = time.monotonic()

    def estado(texto):
        if on_status:
            try:
                on_status({"estado": texto,
                           "segundos": time.monotonic() - inicio})
            except Exception:
                pass

    if stop_event.is_set():
        return {"ok": True, "mensaje": "Retransmisión detenida.",
                "segundos": 0.0}
    url = (url or "").strip()
    if not url:
        raise ValueError("Pega primero el link del canal o del live.")
    # Si el link es de un CANAL, se busca su en vivo en curso y
    # se retransmite ESE; un canal sin live no tiene qué mandar.
    try:
        info = detectar_en_vivo(url)
    except ValueError:
        raise
    except Exception:
        info = None
    if info is not None:
        if info.get("es_archivo"):
            raise ValueError(
                "Eso es un archivo de tu computadora. La "
                "retransmisión es para un en vivo de YouTube: "
                "pega el link del canal o del live.")
        if info.get("es_canal") and not info.get("es_vivo"):
            raise ValueError(
                "Ese canal no tiene un en vivo en curso ahora "
                "mismo. Cuando empiece el en vivo, dale a "
                "Conectar otra vez.")
        if info.get("url_vivo"):
            url = info["url_vivo"]
        elif not info.get("es_canal") and not info.get("es_vivo"):
            raise ValueError(
                "Ese link es un video normal, no un en vivo. "
                "Pega el link del canal o del live en curso.")
    intento = 0
    while True:
        if stop_event.is_set():
            estado("Retransmisión detenida.")
            return {"ok": True, "mensaje": "Retransmisión detenida.",
                    "segundos": time.monotonic() - inicio}
        try:
            estado("Conectando con el en vivo…")
            entradas = _resolver_stream_en_vivo(url)
        except Exception:
            intento += 1
            if intento > max_reintentos:
                estado("No se pudo conectar con el en vivo.")
                return {"ok": False,
                        "mensaje": "No se pudo conectar con el en "
                                   "vivo. Revisa el link y tu "
                                   "conexión a internet.",
                        "segundos": time.monotonic() - inicio}
            estado(f"Sin señal del en vivo; reintentando ({intento})…")
            stop_event.wait(5)
            continue
        cmd = [FFMPEG, "-y", "-v", "error"]
        for entrada in entradas:
            if str(entrada).lower().startswith(("http://", "https://")):
                cmd += ["-reconnect", "1", "-reconnect_streamed", "1",
                        "-reconnect_delay_max", "5"]
            cmd += ["-i", str(entrada)]
        if len(entradas) > 1:
            cmd += ["-map", "0:v:0", "-map", "1:a:0"]
        # El video va tal cual (copia) y el audio se pasa a AAC,
        # que es lo que Facebook acepta siempre; así no se
        # recodifica el video y la computadora no se forza.
        cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
                "-f", "flv", destino]
        proc = _popen_registrado(
            cmd, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_sin_ventana())
        estado("🔴 Retransmitiendo en vivo a Facebook. "
               "Recuerda darle a «Go live» en el Live Producer "
               "de tu página.")
        sesion_inicio = time.monotonic()
        ultimo_aviso = 0.0
        try:
            while proc.poll() is None:
                if stop_event.is_set():
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    estado("Retransmisión detenida.")
                    return {"ok": True,
                            "mensaje": "Retransmisión detenida.",
                            "segundos": time.monotonic() - inicio}
                ahora = time.monotonic()
                if ahora - ultimo_aviso >= 10:
                    ultimo_aviso = ahora
                    estado("🔴 Retransmitiendo en vivo a Facebook.")
                stop_event.wait(0.5)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        if stop_event.is_set():
            estado("Retransmisión detenida.")
            return {"ok": True, "mensaje": "Retransmisión detenida.",
                    "segundos": time.monotonic() - inicio}
        # El ffmpeg terminó solo: si duró un buen rato, lo más
        # probable es que el en vivo haya terminado; si se cortó
        # enseguida, se reintenta como hace el monitor.
        if time.monotonic() - sesion_inicio >= 60:
            estado("El en vivo terminó. Retransmisión finalizada.")
            return {"ok": True,
                    "mensaje": "El en vivo terminó. "
                               "Retransmisión finalizada.",
                    "segundos": time.monotonic() - inicio}
        intento += 1
        if intento > max_reintentos:
            estado("Se cortó la retransmisión.")
            return {"ok": False,
                    "mensaje": "Se cortó la retransmisión y no se "
                               "pudo volver a conectar. Revisa tu "
                               "conexión y dale a Conectar otra vez.",
                    "segundos": time.monotonic() - inicio}
        estado(f"Se cortó la señal; reconectando ({intento})…")
        stop_event.wait(5)


def _energia_media_segmento(path, tmp_wav):
    """Puntaje de audio de un segmento (para decidir los
    clips del en vivo), reutilizando _energia_por_segundo
    (sin numpy obligatorio). None si no se pudo medir (p.
    ej. el segmento no trae audio).

    1.21 (enfoque en el AUDIO): el puntaje mezcla la energía
    media con los PICOS (los 3 segundos más fuertes): una
    risa o un grito dentro del segmento lo sube aunque el
    resto sea conversación normal."""
    try:
        # 1.32: timeout de 30 s — esta llamada corre dentro
        # del bucle del monitor por CADA segmento y iba SIN
        # límite: un ffmpeg pegado con un segmento malo
        # trababa el análisis (y antes, el cierre de los
        # pedazos) para siempre.
        _run([FFMPEG, "-y", "-v", "error", "-i", path,
              "-vn", "-ac", "1", "-ar", "8000", tmp_wav],
             timeout=30)
        import wave
        with wave.open(tmp_wav, "rb") as w:
            frames = w.readframes(w.getnframes())
            rate = w.getframerate()
        energia = _energia_por_segundo(frames, rate)
        if not energia:
            return None
        media = sum(energia) / len(energia)
        picos = sorted(energia)[-3:]
        return 0.5 * media + 0.5 * (sum(picos) / len(picos))
    except Exception:
        return None
    finally:
        try:
            os.remove(tmp_wav)
        except OSError:
            pass


def _ancho_marca(ancho_video, frac=0.20):
    """Ancho en px de la marca de agua del usuario según la
    fracción del ancho del video que eligió (1.15). Con 0.20 se
    reproduce el tamaño histórico (ancho//5, mínimo 120 px); las
    fracciones menores pueden bajar hasta 24 px: la marca BIEN
    pequeña que pidió el dueño."""
    try:
        frac = float(frac)
    except (TypeError, ValueError):
        frac = 0.20
    if frac <= 0:
        frac = 0.20
    px = int(ancho_video * frac)
    return max(120, px) if frac >= 0.20 else max(24, px)


# ---------- Precarga HLS en paralelo (1.31) ----------
class _PrecargaHLS:
    """Proxy HLS local con precarga de segmentos EN PARALELO.

    El monitor del en vivo le pasaba la lista HLS a ffmpeg
    directamente, y ffmpeg baja los segmentos DE UNO EN UNO:
    cuando el servidor frena cada conexión (el dueño vio
    0,2 MB/s en su pantalla teniendo internet de sobra), la
    captura se queda atrás del borde y cada pedazo tarda más
    que su duración. Este proxy se pone en el medio: ffmpeg
    lee de 127.0.0.1 (al instante, de la caché) y el proxy
    baja los segmentos de la lista con VARIAS conexiones a
    la vez, por ráfagas: al conectar y al reconectar, todo
    el tramo que el servidor ya tiene (el DVR) cae en
    segundos en vez de en minutos, y en el borde del vivo
    cada segmento nuevo se precarga en cuanto aparece en la
    lista. El resto del monitor (segmentos, análisis, clips,
    pedazos, visor) no se entera: recibe el mismo ffmpeg con
    la misma salida de siempre.

    Seguridad: el proxy solo entra si la dirección resulta
    ser una lista HLS de verdad (se comprueba al crearlo);
    si algo falla al crearlo o al servir, el monitor usa la
    dirección directa de siempre. Esto nunca tumba el vivo.
    """

    def __init__(self, url_real, conexiones=8):
        import http.server
        import tempfile
        self.url_real = url_real
        self.cache = {}          # url -> ruta local (None = bajando)
        self.fallidos = set()
        self.cond = threading.Condition()
        from concurrent.futures import ThreadPoolExecutor
        self.pool = ThreadPoolExecutor(
            max_workers=max(2, int(conexiones)))
        self.carpeta = tempfile.mkdtemp(prefix="cc_hls_")
        self.sirviendo = []
        self.cerrado = False
        # Comprobación de que es HLS de verdad + resolución de
        # la lista de medios (si era una maestra, la mejor
        # variante, como ya hacía _mejor_variante_hls).
        texto = self._leer(url_real).decode("utf-8", "replace")
        if "#EXTM3U" not in texto:
            raise ValueError("no es una lista HLS")
        self.url_media = url_real
        if "#EXT-X-STREAM-INF" in texto:
            mejor = _mejor_variante_hls(url_real)
            texto2 = self._leer(mejor).decode("utf-8", "replace")
            if "#EXTM3U" not in texto2 \
                    or "#EXT-X-STREAM-INF" in texto2:
                raise ValueError("variante HLS no válida")
            self.url_media = mejor
        proxy = self

        class Manejador(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                try:
                    if self.path.startswith("/lista"):
                        proxy._servir_lista(self)
                    elif self.path.startswith("/seg"):
                        proxy._servir_segmento(self)
                    else:
                        self.send_error(404)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                except Exception:
                    try:
                        self.send_error(502)
                    except Exception:
                        pass

        self.server = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), Manejador)
        self.puerto = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()

    def url(self):
        return f"http://127.0.0.1:{self.puerto}/lista"

    def _leer(self, url, timeout=10):
        import urllib.request
        req = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()

    def _servir_lista(self, h):
        import re as _re
        import urllib.parse as _up
        media = self.url_media
        texto = self._leer(media).decode("utf-8", "replace")
        salida = []
        for ln in texto.splitlines():
            s = ln.strip()
            if s and not s.startswith("#"):
                absoluta = _up.urljoin(media, s)
                self._encolar(absoluta)
                salida.append("/seg?u=" + _up.quote(absoluta,
                                                    safe=""))
            elif 'URI="' in s:
                m = _re.search(r'URI="([^"]+)"', s)
                if not m:
                    salida.append(ln)
                    continue
                absoluta = _up.urljoin(media, m.group(1))
                if s.startswith("#EXT-X-MAP"):
                    # El segmento inicial (fMP4) se precarga
                    # igual que los demás.
                    self._encolar(absoluta)
                    s = s.replace(m.group(1), "/seg?u=" + _up.quote(
                        absoluta, safe=""))
                else:
                    # Llaves y demás: dirección absoluta del
                    # origen, para que ffmpeg las lea directas.
                    s = s.replace(m.group(1), absoluta)
                salida.append(s)
            else:
                salida.append(ln)
        datos = ("\n".join(salida) + "\n").encode()
        h.send_response(200)
        h.send_header("Content-Type",
                      "application/vnd.apple.mpegurl")
        h.send_header("Content-Length", str(len(datos)))
        h.end_headers()
        h.wfile.write(datos)

    def _encolar(self, url):
        with self.cond:
            if url in self.cache or self.cerrado:
                return
            self.cache[url] = None
        self.pool.submit(self._bajar, url)

    def _bajar(self, url):
        try:
            datos = self._leer(url, timeout=20)
            import hashlib
            nombre = hashlib.sha1(
                url.encode("utf-8")).hexdigest() + ".seg"
            ruta = os.path.join(self.carpeta, nombre)
            with open(ruta, "wb") as f:
                f.write(datos)
            with self.cond:
                self.cache[url] = ruta
                self.cond.notify_all()
        except Exception:
            with self.cond:
                self.cache.pop(url, None)
                self.fallidos.add(url)
                self.cond.notify_all()

    def _servir_segmento(self, h):
        import urllib.parse as _up
        qs = _up.urlparse(h.path).query
        url = _up.parse_qs(qs).get("u", [None])[0]
        if not url:
            h.send_error(400)
            return
        with self.cond:
            if url not in self.cache and url not in self.fallidos:
                self.cache[url] = None
                self.pool.submit(self._bajar, url)
            limite = time.monotonic() + 25
            while self.cache.get(url) is None:
                if url in self.fallidos or self.cerrado:
                    break
                queda = limite - time.monotonic()
                if queda <= 0:
                    break
                self.cond.wait(timeout=queda)
            ruta = self.cache.get(url)
        if ruta is None:
            # Último recurso: bajarlo al momento, como antes.
            try:
                datos = self._leer(url, timeout=20)
            except Exception:
                h.send_error(502)
                return
            h.send_response(200)
            h.send_header("Content-Type", "video/MP2T")
            h.send_header("Content-Length", str(len(datos)))
            h.end_headers()
            h.wfile.write(datos)
            return
        tam = os.path.getsize(ruta)
        h.send_response(200)
        h.send_header("Content-Type", "video/MP2T")
        h.send_header("Content-Length", str(tam))
        h.end_headers()
        with open(ruta, "rb") as f:
            shutil.copyfileobj(f, h.wfile, 1024 * 256)
        self._marcar_servido(url)

    def _marcar_servido(self, url):
        # Disco acotado: se quedan los últimos servidos y los
        # que faltan por servir; el resto se borra.
        with self.cond:
            if url in self.sirviendo:
                self.sirviendo.remove(url)
            self.sirviendo.append(url)
            while len(self.sirviendo) > 4:
                viejo = self.sirviendo.pop(0)
                ruta = self.cache.pop(viejo, None)
                if ruta:
                    try:
                        os.remove(ruta)
                    except OSError:
                        pass

    def cerrar(self):
        self.cerrado = True
        with self.cond:
            self.cond.notify_all()
        try:
            self.server.shutdown()
        except Exception:
            pass
        try:
            self.pool.shutdown(wait=False)
        except Exception:
            pass
        shutil.rmtree(self.carpeta, ignore_errors=True)


def monitor_live(url, out_dir, on_status=None, on_clip=None,
                 stop_event=None, segment_seconds=10, buffer_minutes=35,
                 clip_seconds=60, vertical=True, calidad="maxima",
                 watermark_image=None, watermark_frac=0.20,
                 patrocinio=None,
                 stream_url=None, max_reintentos=None,
                 on_evento=None, con_subtitulos=True,
                 animacion_sub="color", on_motivo=None,
                 encuadre="zoom", pedazo_minutos=10,
                 on_pedazo=None):
    """
    Mira una transmisión en vivo de forma CONTINUA y va sacando
    clips sobre la marcha. No descarga el video entero ni desde el
    principio: lee el stream desde el borde en vivo con ffmpeg y el
    segment muxer (-c copy) lo parte en segmentos de segment_seconds
    dentro del buffer rodante _buffer_en_vivo.

    Los segmentos son MPEG-TS (seg_*.ts, 1.16): un .mp4 con -c copy
    NO se puede leer mientras ffmpeg lo está escribiendo (el moov
    va al final), y con segmentos de 60 s el visor se quedaba en
    "Cargando…" un minuto o más. El .ts SÍ se lee a medio escribir,
    y con segmentos cortos (~10 s) la primera imagen del visor
    llega en segundos.

    - on_status(info): info es un dict con "estado" (texto),
      "viendo_segundos" (float, tiempo que lleva viendo),
      "clips" (int) y "segmentos" (int). Es ESTADO, no un
      porcentaje total: un en vivo no tiene total.
    - on_clip(ruta): se llama por cada clip creado en out_dir.
    - stop_event: threading.Event; al activarse, el monitor se
      detiene limpio. Si el stream termina, también termina limpio.
    - Si la conexión se cae a mitad de un live de RED, la
      reconexión es PERSISTENTE (1.16): reintenta sin límite
      con espera creciente (5→10→20→40→60 s) y el contador se
      reinicia tras una sesión sana de más de un minuto — un
      en vivo de 8 horas no se muere al tercer corte. Con
      max_reintentos=<n> se honra ese tope. Los archivos
      locales simplemente terminan.
    - Control de disco (1.16): el buffer es rodante y acotado
      (limpiar_buffer); si el disco baja de 600 MB libres, el
      buffer se acorta solo y se avisa; si baja de 150 MB, el
      monitor se detiene con un error claro antes de llenar
      la computadora.
    Devuelve {"clips": [...], "viendo_segundos": float,
              "buffer_dir": ruta_del_buffer}.
    """
    os.makedirs(out_dir, exist_ok=True)
    buffer_dir = os.path.join(out_dir, "_buffer_en_vivo")
    os.makedirs(buffer_dir, exist_ok=True)
    # 1.16: los segmentos viejos .mp4 (formato anterior, ilegibles
    # a medio escribir) no se mezclan con los .ts nuevos: el buffer
    # es efímero y arranca homogéneo en .ts.
    for _n in os.listdir(buffer_dir):
        if _n.startswith("seg_") and _n.endswith(".mp4"):
            try:
                os.remove(os.path.join(buffer_dir, _n))
            except OSError:
                pass
    if stop_event is None:
        # OJO: aquí NO se re-importa threading a propósito:
        # un «import threading» local convierte el nombre en
        # variable local de TODA la función, y si el
        # llamador pasa su propio stop_event el import no
        # corre y el hilo de los oídos explotaba con
        # UnboundLocalError (cazado en la prueba del en
        # vivo largo de la 1.26). Se usa el del módulo.
        stop_event = threading.Event()
    segment_seconds = max(5, int(segment_seconds))
    clip_seconds = max(5, int(clip_seconds))
    max_segmentos = max(2, int(buffer_minutes * 60 // segment_seconds))
    inicio = time.monotonic()
    clips = []
    baseline = []          # energías medias de segmentos normales
    procesados = set()     # nombres de segmento ya analizados
    siguiente_numero = 0   # numeración continua entre reconexiones

    def estado(texto):
        if on_status:
            try:
                on_status({"estado": texto,
                           "viendo_segundos": time.monotonic() - inicio,
                           "clips": len(clips),
                           "segmentos": len(procesados),
                           "pedazo_actual":
                               pedazo_estado["n"] + 1,
                           "pedazos_listos": pedazo_estado["n"],
                           "pedazo_progreso":
                               _progreso_pedazo()})
            except Exception:
                pass

    def listar_segmentos():
        nombres = [n for n in os.listdir(buffer_dir)
                   if n.startswith("seg_") and n.endswith(".ts")]
        return sorted(nombres)

    tope_disco = [None]   # tope extra si el disco anda bajo
    aviso_disco = [False]

    def limpiar_buffer():
        # Buffer rodante: solo quedan los últimos max_segmentos
        # segmentos YA procesados; el que se está escribiendo y los
        # que faltan por analizar nunca se borran. Así el disco no
        # se llena aunque el live dure 24 horas.
        nombres = listar_segmentos()
        tope = max_segmentos
        if tope_disco[0]:
            tope = min(tope, tope_disco[0])
        exceso = len(nombres) - tope
        if exceso <= 0:
            return
        # 1.32: los segmentos del pedazo ABIERTO tampoco se
        # borran nunca: el pedazo se arma concatenándolos
        # desde esta misma carpeta al cerrar.
        en_pedazo_abierto = set(pedazo_estado["segs"])
        for nombre in nombres[:-1]:  # el último puede estar escribiéndose
            if exceso <= 0:
                break
            if nombre in procesados \
                    and nombre not in en_pedazo_abierto:
                try:
                    os.remove(os.path.join(buffer_dir, nombre))
                    exceso -= 1
                except OSError:
                    pass

    def _evento(tipo, detalle):
        # 1.22: las DECISIONES del monitor (puntaje de cada
        # segmento contra su umbral) quedan en el historial
        # de la app vía este callback. Antes el monitor
        # decidía en silencio y, si no salían clips, no
        # había forma de saber si no hubo momentos o si el
        # umbral los estaba matando.
        if on_evento is not None:
            try:
                on_evento(tipo, detalle)
            except Exception:
                pass

    def fuente_tramo(nombre, tmp_dir):
        """La fuente del clip de un momento (1.22): si la
        duración pedida (la que elige el dueño en su
        selector de segundos) es mayor que UN segmento —
        el caso normal: los segmentos son de 10 s y el
        clip puede ser de 25, 30 o 60 s — se concatenan
        los segmentos que TERMINAN en `nombre` hasta
        cubrirla. Antes el clip salía siempre de un solo
        segmento: por eso los cortes del en vivo duraban
        10 s fijos aunque se pidiera otra duración."""
        nombres = listar_segmentos()
        if nombre not in nombres:
            return os.path.join(buffer_dir, nombre)
        idx = nombres.index(nombre)
        elegidos = []
        acum = 0.0
        for n in reversed(nombres[:idx + 1]):
            elegidos.append(n)
            d = _duracion_segmento(
                os.path.join(buffer_dir, n))
            acum += d if d > 0 else segment_seconds
            if acum >= clip_seconds:
                break
        elegidos.reverse()
        if len(elegidos) <= 1:
            return os.path.join(buffer_dir, nombre)
        os.makedirs(tmp_dir, exist_ok=True)
        lista = os.path.join(tmp_dir, "_tramo.txt")
        junto = os.path.join(tmp_dir, "_tramo.ts")
        with open(lista, "w", encoding="utf-8") as f:
            for n in elegidos:
                r = os.path.join(buffer_dir, n).replace(
                    "'", "'\\''")
                f.write(f"file '{r}'\n")
        _run([FFMPEG, "-y", "-v", "error", "-f", "concat",
              "-safe", "0", "-i", lista, "-c", "copy", junto])
        return junto

    # ---- Detección de momentos (corregida en 1.25) -------
    # Falla real del dueño con la 1.24 en su PC: el en vivo
    # «está guardando solamente» — guardaba segmentos y medía
    # puntajes, pero NUNCA sacaba un clip. Causa raíz,
    # reproducida en pruebas con un en vivo simulado de audio
    # uniformemente duro (juego con música/acción constante):
    # 1) el umbral era 1.8× la media de los últimos 20
    #    segmentos: un en vivo parejo casi nunca lo cruza;
    # 2) PEOR: el segmento que no cruzaba el umbral ENTRABA en
    #    la línea base y la subía — los propios segmentos de
    #    una racha de emoción (0.124, 0.145, 0.144…) elevaban
    #    la base de 0.076 a 0.099 y el umbral se escapaba de
    #    0.137 a 0.178: la racha se bloqueaba a sí misma y el
    #    resultado era CERO clips en 4 minutos de en vivo.
    # Corrección: umbral a 1.45×; la línea base solo aprende
    # de lo NORMAL (un segmento que ya pasa 1.15× la base es
    # candidato, no entra en la base); y una GARANTÍA: si en
    # ~3 minutos de en vivo no salió ningún clip por el
    # umbral, sale el clip del MEJOR momento de esa ventana
    # (si tiene audio de verdad). Guardar sin cortar no
    # puede volver a pasar.
    SEGMENTOS_GARANTIA = 18
    # Piso de «hay audio de verdad» en la escala REAL de
    # _energia_media_segmento, que es POTENCIA media
    # (media de cuadrados, no RMS): el silencio digital
    # mide 0.0 y una voz fuerte real mide ~0.0004 (medido
    # en la prueba del en vivo largo). El piso histórico
    # de 0.003 estaba calibrado para otra escala y
    # bloqueaba TODOS los momentos reales: solo salían
    # clips cuando el texto puntuaba alto... aunque el
    # segmento fuera SILENCIO (la garantía lo dejaba
    # pasar por la rama del contenido, sin exigir audio).
    # Resultado en la prueba: 5 clips de puro silencio y
    # ningún clip de los momentos fuertes. Piso correcto:
    PISO_AUDIO = 0.00002
    mejor = {"nombre": None, "energia": -1.0, "puntaje": -1.0}
    # 1.26: el motivo de cada clip creado (ruta -> motivo) y
    # las señales medidas por segmento, para que la app
    # muestre POR QUÉ salió cada clip automático.
    motivos = {}
    datos_seg = {}
    # 1.26: última línea base vista y último segmento ya
    # convertido en clip: los usa el hilo de los oídos
    # cuando una transcripción llega TARDE (ver _hilo_textos).
    ultimo_promedio = [None]
    ultimo_idx_clip = [-1]
    # 1.26 (corrección en vivo largo): la frontera de
    # decisión — el segmento más reciente ya procesado.
    # Los oídos la usan para no quedarse transcribiendo
    # material viejísimo en sesiones de horas.
    frontera_idx = [-1]

    # 1.26: los OÍDOS del monitor. Queja del dueño con la
    # 1.24: «no está sacando lo más importante de cada clip»
    # — el monitor decidía SOLO por volumen. Ahora un hilo
    # transcribe cada segmento cerrado con Whisper local y
    # el CONTENIDO (lo que se dijo) pesa en la decisión,
    # junto a la energía y a las personas en escena. Sin
    # Whisper disponible, todo sigue como en la 1.25 (solo
    # energía): nada se rompe.
    import queue as _queue
    textos = {}
    cola_textos = _queue.Queue()
    encolados = set()
    hay_oidos = False
    try:
        import ia_local as _ia_oidos
        hay_oidos = bool(_ia_oidos._hay_whisper())
    except Exception:
        hay_oidos = False

    def _hilo_textos():
        while not stop_event.is_set():
            try:
                nombre_t = cola_textos.get(timeout=0.5)
            except Exception:
                continue
            try:
                ruta_t = os.path.join(buffer_dir, nombre_t)
                # 1.26 (corrección en vivo largo): si este
                # segmento ya quedó MUY atrás de la frontera
                # de decisión (>24 segmentos), su
                # transcripción ya no cambia ninguna
                # decisión pendiente: se marca vacío y los
                # oídos saltan a lo reciente. En un en vivo
                # de horas la cola no puede crecer sin fin
                # ni los oídos quedarse en la primera hora
                # mientras lo nuevo pasa sin escucharse.
                try:
                    _idx_t = int(nombre_t[4:-4])
                except Exception:
                    _idx_t = None
                if _idx_t is not None and frontera_idx[0] >= 0 \
                        and _idx_t < frontera_idx[0] - 24:
                    textos[nombre_t] = ""
                elif os.path.isfile(ruta_t):
                    datos_t = _ia_oidos.transcribir(ruta_t)
                    if datos_t.get("ok"):
                        textos[nombre_t] = " ".join(
                            (s.get("texto") or "")
                            for s in datos_t.get("segmentos")
                            or []).strip()
                    else:
                        textos[nombre_t] = ""
                else:
                    textos[nombre_t] = ""
                # 1.26: si ese segmento ya se DECIDIÓ sin
                # su texto (la transcripción llegó tarde:
                # pasa en computadoras lentas o cuando la
                # fuente vuelca el video de golpe), sus
                # datos se completan ahora con el contenido
                # y, si es el mejor de la ventana y todavía
                # no salió en un clip, pasa a ser el
                # candidato de la garantía: el contenido
                # manda aunque llegue unos segundos después.
                d_prev = datos_seg.get(nombre_t)
                if d_prev is not None \
                        and d_prev.get("pc") is None \
                        and textos.get(nombre_t):
                    texto_v = _texto_ventana(nombre_t)
                    try:
                        pc_t = _ia_oidos.puntaje_texto(texto_v)
                    except Exception:
                        pc_t = None
                    if pc_t is not None:
                        d_prev["texto"] = texto_v
                        d_prev["pc"] = pc_t
                        prom = ultimo_promedio[0]
                        er = (d_prev["energia"] / prom) \
                            if prom else 1.0
                        comb = (0.5 * (er / 1.45)
                                + 0.5 * min(pc_t / 0.6, 1.6))
                        d_prev["puntaje"] = comb * (
                            1.0 + 0.1 * min(
                                d_prev.get("caras", 0), 3))
                        try:
                            idx_t = int(nombre_t[4:-4])
                        except Exception:
                            idx_t = -1
                        if idx_t > ultimo_idx_clip[0] and (
                                mejor["nombre"] is None
                                or d_prev["puntaje"]
                                > mejor["puntaje"]):
                            mejor["nombre"] = nombre_t
                            mejor["energia"] = \
                                d_prev["energia"]
                            mejor["puntaje"] = \
                                d_prev["puntaje"]
            except Exception:
                textos[nombre_t] = ""
            finally:
                try:
                    cola_textos.task_done()
                except Exception:
                    pass

    if hay_oidos:
        threading.Thread(target=_hilo_textos, daemon=True).start()
        _evento("envivo_ia",
                "Los oídos de la IA van transcribiendo el en "
                "vivo: los clips se eligen también por lo que "
                "se dice, no solo por el volumen.")

    def _encolar_texto(nombre):
        if hay_oidos and nombre not in encolados:
            encolados.add(nombre)
            cola_textos.put(nombre)

    def _texto_ventana(nombre):
        """Lo que se dijo en este segmento y los dos
        anteriores (lo que los oídos ya transcribieron)."""
        if nombre in textos:
            try:
                num = int(nombre[4:-4])
            except Exception:
                return textos.get(nombre, "")
            partes = []
            for k in (num - 2, num - 1, num):
                partes.append(textos.get(f"seg_{k:05d}.ts", ""))
            return " ".join(p for p in partes if p).strip()
        return ""

    def _caras_segmento(nombre):
        """Cuántas caras se ven a mitad del segmento (los
        ojos, una muestra): los momentos con más personas
        pesan más al elegir el mejor sitio. Solo cuentan
        caras con score y tamaño sanos: en una prueba el
        detector alucinó miles de «caras» en un frame con
        ruido y eso no puede pesar en la decisión."""
        try:
            import cv2 as _cv2
            import ia_local as _ia_ojos
            ruta_s = os.path.join(buffer_dir, nombre)
            dur_s = _duracion_segmento(ruta_s)
            png = os.path.join(buffer_dir, "_caras_tmp.png")
            extraer_frame_visor(ruta_s, max(0.1, dur_s / 2.0),
                                png, ancho=320)
            frame = _cv2.imread(png)
            if frame is None:
                return 0
            ancho_f = frame.shape[1]
            buenas = [c for c in _ia_ojos.detectar_caras(frame)
                      if c[4] >= 0.6
                      and c[2] >= 0.05 * ancho_f
                      and c[3] >= 0.05 * ancho_f]
            return min(len(buenas), 12)
        except Exception:
            return 0

    def _motivo_trigger(d):
        """El motivo del momento, desde sus señales: lo que
        se dijo manda; si no, las personas; si no, el tono."""
        texto = (d.get("texto") or "")
        t = " " + texto.lower() + " "
        pc = d.get("pc")
        try:
            import ia_local as _ia_mot
            if any(p in t for p in _ia_mot._RISAS):
                return "😂 Momento alegre"
        except Exception:
            pass
        if any(p in t for p in _PALABRAS_TRISTE):
            return "😢 Momento muy triste"
        palabras = len(texto.split())
        if pc is not None and pc >= 0.15 and palabras >= 40:
            return "🗣️ Discusión"
        if pc is not None and pc >= 0.30:
            return "💥 Momento interesante"
        if (d.get("caras") or 0) >= 3:
            return "👥 Más personas en escena"
        return "🔊 Tono de voz alto"
    desde_ultimo_clip = [0]

    # ---- Pedazos del en vivo (1.26) ----
    # La arquitectura que aprobó el dueño: el en vivo se
    # baja en PEDAZOS de 5 o 10 minutos (elegible). Cuando
    # un pedazo cierra, queda como UN archivo local
    # (_pedazos/pedazo_NNN.mp4) y el visor lo reproduce
    # como un video normal — fluido, porque es un archivo
    # y no un stream peleando — con el retraso del pedazo,
    # que él acepta. Los clips salen de este MISMO material
    # local (los segmentos que forman cada pedazo), con
    # todo el acceso que un archivo da: letras de Whisper,
    # seguimiento de YuNet, energía y contenido.
    pedazo_seg_objetivo = max(1, int(pedazo_minutos)) * 60
    pedazos_dir = os.path.join(out_dir, "_pedazos")
    pedazo_estado = {"n": 0, "segs": [], "dur": 0.0}
    # 1.28: medición REAL para el progreso de descarga del
    # pedazo en curso (porciento de 1 en 1, tiempo estimado
    # y megas, pedidos por el dueño): ritmo de la sesión
    # (bytes por segundo de video, medido de los segmentos
    # que ya bajaron), reloj del pedazo en curso y muestras
    # recientes de bytes para la velocidad de descarga.
    prog_pedazo = {"bytes_sesion": 0, "media_sesion": 0.0,
                   "t0": None, "muestras": [],
                   "calidad_txt": None, "calidad_pedazo": -1}
    # 1.32 (falla EN VIVO del dueño: «Pedazo 1 · 99% · 195
    # MB bajados» y no pasaba de ahí): hasta la 1.31 la
    # membresía del pedazo y su cierre dependían de que el
    # bucle de ANÁLISIS fuera anotando segmentos — si el
    # análisis se trababa o iba más lento que el vivo, el
    # pedazo no cerraba NUNCA aunque el disco estuviera
    # lleno de segmentos. Desde la 1.32 manda el DISCO: un
    # hilo vigilante asigna al pedazo los segmentos ya
    # completos y lo cierra por tiempo cumplido, y si el
    # avance se detiene con el pedazo casi entero, lo
    # cierra con lo bajado (ver _revisar_pedazo).
    pedazo_lock = threading.Lock()
    pedazo_disco = {"asignados": set(), "bytes": 0,
                    "ultimo_avance": time.monotonic()}
    vigia_fin = threading.Event()

    def _cerrar_pedazo():
        segs = pedazo_estado["segs"]
        if not segs:
            return
        pedazo_estado["n"] += 1
        n = pedazo_estado["n"]
        dur = pedazo_estado["dur"]
        pedazo_estado["segs"] = []
        pedazo_estado["dur"] = 0.0
        # 1.32: el pedazo siguiente arranca con su reloj y
        # su vigilante en cero (antes el reloj lo reiniciaba
        # la anotación del análisis; ahora manda el disco).
        prog_pedazo["t0"] = None
        prog_pedazo["muestras"] = []
        pedazo_disco["bytes"] = 0
        pedazo_disco["ultimo_avance"] = time.monotonic()
        try:
            os.makedirs(pedazos_dir, exist_ok=True)
            destino = os.path.join(
                pedazos_dir, f"pedazo_{n:03d}.mp4")
            lista = os.path.join(
                pedazos_dir, f"_lista_{n:03d}.txt")
            with open(lista, "w", encoding="utf-8") as f:
                for nombre_s in segs:
                    r = os.path.join(buffer_dir, nombre_s) \
                        .replace("'", "'\\''")
                    f.write(f"file '{r}'\n")
            _run([FFMPEG, "-y", "-v", "error", "-f", "concat",
                  "-safe", "0", "-i", lista, "-c", "copy",
                  destino])
            try:
                os.remove(lista)
            except OSError:
                pass
            if not os.path.isfile(destino):
                raise RuntimeError("el pedazo no se creó")
            _evento("envivo_pedazo",
                    f"Pedazo {n} del en vivo listo "
                    f"({dur / 60.0:.1f} min): se ve dentro "
                    f"del programa con el retraso del "
                    f"pedazo.")
            if on_pedazo:
                try:
                    on_pedazo(n, destino, dur)
                except Exception:
                    pass
            # Buffer rodante de pedazos (1.26): en disco
            # se quedan los 6 más nuevos (con pedazos de
            # 10 min, 1 hora); al entrar el séptimo se
            # borra el más viejo, y así sucesivamente.
            try:
                pedazos = sorted(
                    (os.path.join(pedazos_dir, x)
                     for x in os.listdir(pedazos_dir)
                     if x.startswith("pedazo_")
                     and x.endswith(".mp4")),
                    key=lambda r: os.path.getmtime(r))
                while len(pedazos) > MAX_PEDAZOS_EN_DISCO:
                    viejo = pedazos.pop(0)
                    os.remove(viejo)
                    _evento(
                        "envivo_pedazo_borrado",
                        "Pedazo viejo borrado para hacer "
                        f"espacio: {os.path.basename(viejo)} "
                        f"(se quedan los "
                        f"{MAX_PEDAZOS_EN_DISCO} más nuevos).")
            except OSError:
                pass
        except Exception as e:
            _evento("envivo_pedazo_error",
                    f"El pedazo {n} no se pudo armar: {e}")

    def _anotar_segmento_pedazo(nombre):
        # 1.32: esto ya SOLO alimenta las mediciones del
        # progreso (el ritmo de la sesión, para estimar
        # totales y velocidad de la línea de estado). La
        # membresía del pedazo y su cierre los manda
        # _revisar_pedazo() desde el disco: si el análisis
        # se atrasa o se traba, el pedazo cierra igual.
        ruta_seg = os.path.join(buffer_dir, nombre)
        d = _duracion_segmento(ruta_seg)
        try:
            prog_pedazo["bytes_sesion"] += \
                os.path.getsize(ruta_seg)
        except OSError:
            pass
        prog_pedazo["media_sesion"] += d if d > 0 \
            else segment_seconds

    def _revisar_pedazo(incluir_ultimo=False):
        """1.32: el cierre del pedazo manda por TIEMPO y
        segmentos COMPLETOS en disco — nunca por llegar a
        un total de bytes estimado, y nunca esperando al
        análisis. Asigna al pedazo en curso cada segmento
        ya cerrado que aún no tenga (el último de la lista
        puede estar escribiéndose y no cuenta, salvo que
        la captura ya haya terminado) y cierra cuando:

        - la duración asignada cumple la elegida, o
        - VIGILANTE anti-tranque: el avance (bytes del
          pedazo) lleva más de 25 s detenido y el pedazo
          ya va por el 90% o más — se cierra con lo
          descargado y se entrega igual al visor y al
          análisis. En el borde del vivo el último
          segmento puede no llegar nunca (la fuente se
          congela, el total real difiere del estimado) y
          el pedazo no puede quedarse esperando para
          siempre en 99%."""
        with pedazo_lock:
            nombres = listar_segmentos()
            completos = nombres if incluir_ultimo \
                else nombres[:-1]
            for nombre in completos:
                if nombre in pedazo_disco["asignados"]:
                    continue
                pedazo_disco["asignados"].add(nombre)
                if not pedazo_estado["segs"]:
                    # Primer segmento del pedazo: arranca
                    # su reloj (para el tiempo estimado).
                    prog_pedazo["t0"] = time.monotonic()
                    prog_pedazo["muestras"] = []
                pedazo_estado["segs"].append(nombre)
                d = _duracion_segmento(
                    os.path.join(buffer_dir, nombre))
                pedazo_estado["dur"] += d if d > 0 \
                    else segment_seconds
                if pedazo_estado["dur"] >= \
                        pedazo_seg_objetivo:
                    # Cierre a mitad de pasada: si los
                    # segmentos se acumularon (un tranque,
                    # una reconexión), el pedazo cierra al
                    # cumplir su tiempo y los que siguen ya
                    # son del pedazo siguiente.
                    _cerrar_pedazo()
            total_bytes = 0
            for nombre in pedazo_estado["segs"]:
                try:
                    total_bytes += os.path.getsize(
                        os.path.join(buffer_dir, nombre))
                except OSError:
                    pass
            ahora = time.monotonic()
            if total_bytes > pedazo_disco["bytes"]:
                pedazo_disco["bytes"] = total_bytes
                pedazo_disco["ultimo_avance"] = ahora
            if not pedazo_estado["segs"]:
                return
            if pedazo_estado["dur"] >= \
                    0.90 * pedazo_seg_objetivo \
                    and ahora - pedazo_disco["ultimo_avance"] \
                    > 25:
                _evento(
                    "envivo_pedazo_vigia",
                    f"El pedazo {pedazo_estado['n'] + 1} se "
                    f"quedó sin avance en el borde del vivo: "
                    f"se cierra con lo descargado "
                    f"({pedazo_estado['dur'] / 60.0:.1f} de "
                    f"{pedazo_seg_objetivo / 60.0:.1f} min) "
                    f"en vez de quedarse esperando.")
                _cerrar_pedazo()

    def _hilo_pedazos():
        """El vigilante de pedazos (1.32): corre aparte del
        análisis a propósito — aunque el análisis se trabe
        en un segmento, este hilo sigue y los pedazos
        cierran y llegan al visor."""
        while not stop_event.is_set() \
                and not vigia_fin.is_set():
            try:
                _revisar_pedazo()
            except Exception:
                pass
            stop_event.wait(2)

    def _progreso_pedazo():
        """Progreso de descarga del pedazo en curso, medido
        de los segmentos reales que ya bajaron: porciento
        exacto (de 1 en 1), segundos estimados para que el
        pedazo cierre, megas bajados, megas totales del
        pedazo estimados con el ritmo medido y velocidad
        de descarga. Nada inventado: sin ritmo medido no
        hay total ni estimado. None si aún no bajó nada."""
        try:
            objetivo = float(pedazo_seg_objetivo)
            if objetivo <= 0:
                return None
            en_pedazo = set(pedazo_estado["segs"])
            bytes_cerrados = 0
            for nombre_s in en_pedazo:
                try:
                    bytes_cerrados += os.path.getsize(
                        os.path.join(buffer_dir, nombre_s))
                except OSError:
                    pass
            ritmo = 0.0
            if prog_pedazo["media_sesion"] > 0:
                ritmo = prog_pedazo["bytes_sesion"] / \
                    prog_pedazo["media_sesion"]
            # Lo ya bajado que aún no se anota a este pedazo
            # (el segmento que se está escribiendo y los que
            # esperan análisis): también es descarga de los
            # minutos de este pedazo — pero SOLO los que le
            # caben: se toman en orden hasta llenar lo que
            # le falta al pedazo; los demás ya son de los
            # pedazos que vienen y no se cuentan aquí.
            bytes_extra = 0
            media_extra = 0.0
            falta = objetivo - pedazo_estado["dur"]
            if falta > 0:
                for nombre_s in listar_segmentos():
                    if nombre_s in en_pedazo \
                            or nombre_s in procesados:
                        continue
                    try:
                        _tam_s = os.path.getsize(
                            os.path.join(buffer_dir, nombre_s))
                    except OSError:
                        continue
                    if ritmo > 0:
                        _media_s = min(
                            _tam_s / ritmo,
                            segment_seconds * 1.5)
                    else:
                        _media_s = float(segment_seconds)
                    bytes_extra += _tam_s
                    media_extra += _media_s
                    if media_extra >= falta:
                        break
            media = pedazo_estado["dur"] + media_extra
            bytes_tot = bytes_cerrados + bytes_extra
            if media <= 0 and bytes_tot <= 0:
                return None
            # Calidad REAL de lo que está bajando (1.28):
            # la altura del último segmento cerrado de
            # este pedazo, medida del archivo mismo — el
            # estado dice la verdad, no una promesa. Se
            # mide una vez por pedazo.
            if pedazo_estado["segs"] and \
                    prog_pedazo["calidad_pedazo"] != \
                    pedazo_estado["n"]:
                _w2, _h2 = _video_dims(os.path.join(
                    buffer_dir, pedazo_estado["segs"][-1]))
                if _h2 > 0:
                    prog_pedazo["calidad_txt"] = f"{_h2}p"
                prog_pedazo["calidad_pedazo"] = \
                    pedazo_estado["n"]
            porciento = int(media / objetivo * 100)
            if pedazo_estado["dur"] < objetivo:
                porciento = min(99, porciento)
            ahora = time.monotonic()
            muestras = prog_pedazo["muestras"]
            muestras.append((ahora, bytes_tot))
            while len(muestras) > 2 and \
                    ahora - muestras[0][0] > 20:
                muestras.pop(0)
            velocidad = None
            if len(muestras) >= 2:
                dt = muestras[-1][0] - muestras[0][0]
                if dt >= 3:
                    velocidad = (muestras[-1][1]
                                 - muestras[0][1]) / dt
            eta = None
            t0 = prog_pedazo["t0"]
            if t0 is not None and media > 1:
                ritmo_media = media / max(1.0, ahora - t0)
                if ritmo_media > 0:
                    eta = max(0.0, (objetivo - media)
                              / ritmo_media)
            return {
                "n": pedazo_estado["n"] + 1,
                "porciento": max(0, porciento),
                "eta_seg": eta,
                "mb_bajados": bytes_tot / 1e6,
                "mb_total_est": (ritmo * objetivo / 1e6
                                 if ritmo > 0 else None),
                "vel_mbs": (velocidad / 1e6
                            if velocidad is not None
                            else None),
                "calidad_txt": prog_pedazo["calidad_txt"],
            }
        except Exception:
            return None

    def sacar_clip(nombre, motivo):
        """Corta el clip del momento que termina en el
        segmento `nombre`, sin dejar de mirar el stream.
        True si el clip quedó creado en out_dir."""
        numero = len(clips) + 1
        tmp_dir = os.path.join(buffer_dir, f"_clip_tmp_{numero}")
        try:
            fuente_clip = fuente_tramo(nombre, tmp_dir)
            # 1.26: las LETRAS de lo que se habla, quemadas en
            # el clip. Queja del dueño con la 1.24: «no le
            # está poniendo las letras en pantalla» — este
            # camino NUNCA pasaba subtítulos a make_clips. Si
            # el modo trae el texto prendido, se transcribe el
            # tramo con Whisper local y el .srt va al corte
            # con la animación elegida (karaoke "color" por
            # defecto). Si la IA no oyó voces, el clip sale
            # sin letras y el motivo queda en el historial:
            # nada de silencio.
            srt_clip = None
            if con_subtitulos:
                srt_clip = subtitulos_ia(fuente_clip, tmp_dir)
                _evento("envivo_clip_letras",
                        f"Clip {numero}: "
                        + ("con las letras de lo que se habla "
                           "(Whisper local)."
                           if srt_clip else
                           "sin letras: la IA no oyó voces "
                           "claras en este tramo."))
            hechos = make_clips(
                fuente_clip, tmp_dir,
                clip_seconds=clip_seconds, clip_count=1,
                vertical=vertical, watermark_image=watermark_image,
                watermark_frac=watermark_frac,
                calidad=calidad, patrocinio=patrocinio,
                subtitle_file=srt_clip,
                animacion_sub=animacion_sub,
                encuadre=encuadre)
            if not hechos:
                # Antes este camino era SILENCIOSO: ni clip
                # ni error, y nadie sabía qué había pasado.
                _evento("envivo_clip_error",
                        f"El momento de {nombre} ({motivo}) "
                        f"no dio ningún clip al cortarlo.")
                return False
            destino = os.path.join(
                out_dir, f"clip_en_vivo_{numero:03d}.mp4")
            os.replace(hechos[0], destino)
            clips.append(destino)
            motivos[destino] = motivo
            # Limpieza rodante de clips (1.26): en la
            # carpeta se quedan los 50 más nuevos; el
            # reguero de videítos viejos se borra solo.
            _podados = podar_clips_carpeta(out_dir)
            if _podados:
                _evento(
                    "envivo_limpieza",
                    f"Limpieza rodante: {_podados} clip(s) "
                    f"viejo(s) borrado(s); se quedan los "
                    f"{MAX_CLIPS_EN_CARPETA} más nuevos.")
            _evento("envivo_clip",
                    f"Clip {numero} del en vivo creado "
                    f"desde {nombre} ({motivo}): {destino}")
            if on_clip:
                try:
                    on_clip(destino)
                except Exception:
                    pass
            # El motivo inicial también se avisa por
            # on_motivo: la tarjeta del clip lo muestra
            # desde que nace (el afinado de los ojos lo
            # actualiza después si ve algo más fuerte).
            if on_motivo:
                try:
                    on_motivo(destino, motivo)
                except Exception:
                    pass
            # 1.26: el motivo se AFINA con los ojos sobre el
            # clip ya cortado (caída, movimiento, personas)
            # en un hilo: si los ojos ven algo más fuerte que
            # el «tono alto» genérico, el motivo se actualiza
            # y la app lo repinta (on_motivo).
            def _afinar_motivo(ruta_d=destino, motivo_d=motivo):
                try:
                    ojos = analizar_motivo_clip(
                        ruta_d, con_texto=False)
                    nuevo = ojos.get("motivo") or ""
                    if nuevo in ("🤸 Alguien se cae",
                                 "🏃 Más movimiento",
                                 "👥 Más personas en escena") \
                            and motivo_d == "🔊 Tono de voz alto":
                        motivos[ruta_d] = nuevo
                        _evento("envivo_clip_motivo",
                                f"{ruta_d}: motivo afinado a "
                                f"«{nuevo}» por los ojos.")
                        if on_motivo:
                            try:
                                on_motivo(ruta_d, nuevo)
                            except Exception:
                                pass
                except Exception:
                    pass
            threading.Thread(target=_afinar_motivo,
                             daemon=True).start()
            estado(f"Clip {numero} sacado del en vivo")
            return True
        except Exception as e:
            # Un clip fallido nunca tumba el monitoreo del en vivo.
            _evento("envivo_clip_error",
                    f"Un momento bueno de {nombre} no se "
                    f"pudo cortar: {e}")
            estado("Un momento bueno no se pudo cortar; sigo viendo")
            return False
        finally:
            try:
                for n in os.listdir(tmp_dir):
                    os.remove(os.path.join(tmp_dir, n))
                os.rmdir(tmp_dir)
            except OSError:
                pass

    def procesar_segmento(nombre):
        ruta = os.path.join(buffer_dir, nombre)
        procesados.add(nombre)
        try:
            _idx_f = int(nombre[4:-4])
            if _idx_f > frontera_idx[0]:
                frontera_idx[0] = _idx_f
        except Exception:
            pass
        _anotar_segmento_pedazo(nombre)
        energia = _energia_media_segmento(
            ruta, os.path.join(buffer_dir, "_energia_tmp.wav"))
        if energia is None:
            _evento("envivo_segmento",
                    f"{nombre}: no se pudo medir el audio "
                    f"del segmento (¿sin audio?); no cuenta "
                    f"para la línea base ni para clips.")
            return
        desde_ultimo_clip[0] += 1
        promedio = (sum(baseline) / len(baseline)) if baseline \
            else None
        ultimo_promedio[0] = promedio
        # 1.26: si los oídos están transcribiendo ESTE
        # segmento, se les espera un poco (tope 4 s) antes de
        # decidir: en un en vivo real la transcripción tarda
        # menos que el segmento, y en una fuente rápida (un
        # archivo que se vuelca de golpe) la decisión no se
        # queda sin el contenido por la prisa.
        if hay_oidos and nombre in encolados \
                and nombre not in textos \
                and cola_textos.qsize() <= 3:
            # Con la cola de los oídos atrasada (>3), no se
            # espera: se decide con lo que hay (la energía
            # manda) y el análisis no se queda atrás del
            # en vivo en sesiones largas.
            tope_t = time.monotonic() + 4.0
            while nombre not in textos \
                    and time.monotonic() < tope_t \
                    and not stop_event.is_set():
                stop_event.wait(0.2)
        # 1.26: las TRES señales del momento — energía (el
        # volumen de siempre), CONTENIDO (lo que se dijo en
        # esta ventana, de los oídos) y PERSONAS (los ojos).
        # El «mejor» de la ventana ya no es el más ruidoso:
        # es el de mayor puntaje combinado.
        texto_v = _texto_ventana(nombre)
        pc = None
        if hay_oidos and (texto_v or nombre in textos):
            try:
                import ia_local as _ia_pc
                pc = _ia_pc.puntaje_texto(texto_v)
            except Exception:
                pc = None
        caras = _caras_segmento(nombre)
        energia_rel = (energia / promedio) if promedio else 1.0
        if pc is None:
            combinado = energia_rel / 1.45
        else:
            combinado = (0.5 * (energia_rel / 1.45)
                         + 0.5 * min(pc / 0.6, 1.6))
        puntaje_seg = combinado * (1.0 + 0.1 * min(caras, 3))
        datos_seg[nombre] = {"energia": energia, "pc": pc,
                             "caras": caras, "texto": texto_v,
                             "puntaje": puntaje_seg}
        if mejor["nombre"] is None \
                or puntaje_seg > mejor["puntaje"]:
            mejor["nombre"] = nombre
            mejor["energia"] = energia
            mejor["puntaje"] = puntaje_seg
        if promedio is None:
            es_momento = False
            _evento("envivo_puntaje",
                    f"{nombre}: puntaje {energia:.5f} · "
                    f"primer segmento medido: queda como "
                    f"inicio de la línea base.")
        else:
            # Momento bueno: 1.25 decidía SOLO por volumen
            # (1.45× la línea base y un piso mínimo). 1.26:
            # con oídos, manda el puntaje COMBINADO (volumen
            # + contenido) y un grito extremo sigue valiendo
            # solo; sin oídos, la regla es la de la 1.25 tal
            # cual.
            umbral = max(promedio * 1.45, promedio + PISO_AUDIO)
            if pc is None:
                es_momento = energia >= umbral \
                    and energia >= PISO_AUDIO
            else:
                # El atajo por volumen solo vale para un
                # estallido DE VERDAD (4× la energía media ≈
                # el doble de volumen: un grito o una
                # ovación); un ruido sostenido cualquiera ya
                # no se cuela sin contenido. Y el camino del
                # puntaje combinado exige CONTENIDO de
                # verdad (pc ≥ 0.15): en la prueba E2E un
                # ruido rosa fuerte (pc = 0, sin una sola
                # palabra) se colaba porque el término de
                # energía solo ya llegaba a 1.0.
                es_momento = energia >= PISO_AUDIO and (
                    (pc >= 0.15 and combinado >= 1.0)
                    or energia >= promedio * 4.0)
            _evento("envivo_puntaje",
                    f"{nombre}: energía {energia:.5f} · "
                    f"línea base {promedio:.5f} · umbral "
                    f"{umbral:.5f} · contenido "
                    + ("—" if pc is None else f"{pc:.2f}")
                    + f" · personas {caras} · "
                    + ("MOMENTO BUENO: sale clip."
                       if es_momento else
                       "no llega."))
        if es_momento:
            if sacar_clip(nombre,
                          _motivo_trigger(datos_seg[nombre])):
                try:
                    ultimo_idx_clip[0] = int(nombre[4:-4])
                except Exception:
                    pass
                mejor["nombre"] = None
                mejor["energia"] = -1.0
                mejor["puntaje"] = -1.0
                desde_ultimo_clip[0] = 0
            return
        # Garantía anti «guarda solamente» (1.25): si la
        # ventana de ~3 minutos no dio ningún clip por el
        # umbral, sale el del mejor momento medido en ella.
        # 1.26: el piso también lo pasa un momento de
        # contenido fuerte aunque su volumen sea normal.
        # CORRECCIÓN (reporte del dueño: en vivo de 1 HORA
        # que solo sacó clips de los primeros ~5 minutos):
        # el piso pedía que el mejor de la ventana superara
        # 1.15× la línea base; en un en vivo de volumen
        # parejo (música/acción constante) el mejor de la
        # ventana ES apenas la base, así que tras los
        # primeros minutos — cuando la base se estabiliza —
        # la garantía no volvía a pasar NUNCA y el análisis
        # moría en silencio. Ahora el piso es 1.0×: el mejor
        # momento de la ventana sale si tiene audio de
        # verdad; si todo el tramo fue más silencioso que
        # lo normal, no sale (no pasó nada).
        if desde_ultimo_clip[0] >= SEGMENTOS_GARANTIA \
                and mejor["nombre"] is not None:
            d_mejor = datos_seg.get(mejor["nombre"], {})
            pasa_piso = (
                mejor["energia"] >= PISO_AUDIO
                and (promedio is None
                     or mejor["energia"] >= promedio * 1.0
                     or (d_mejor.get("pc") or 0.0) >= 0.40)
            )
            if pasa_piso:
                nombre_mejor = mejor["nombre"]
                if sacar_clip(nombre_mejor,
                              _motivo_trigger(d_mejor)):
                    try:
                        ultimo_idx_clip[0] = int(
                            nombre_mejor[4:-4])
                    except Exception:
                        pass
                mejor["nombre"] = None
                mejor["energia"] = -1.0
                mejor["puntaje"] = -1.0
                desde_ultimo_clip[0] = 0
        # La línea base solo aprende de lo NORMAL: un
        # segmento que ya supera 1.15× la base es candidato
        # a momento y NO entra (si entrara, la base subiría
        # con los propios momentos y el umbral se escaparía:
        # la falla de la 1.24 reproducida en pruebas).
        if promedio is None or energia < promedio * 1.15:
            baseline.append(energia)
            del baseline[:-20]  # solo importan los últimos 20

    def _procesar_seguro(nombre):
        """Armadura del análisis continuo (1.26): UN
        segmento malo jamás puede tumbar el monitoreo de
        un en vivo de horas — se anota el fallo en el
        historial, el segmento se marca y el análisis
        sigue con el siguiente, toda la sesión."""
        try:
            procesar_segmento(nombre)
        except Exception as e:
            procesados.add(nombre)
            _evento("envivo_error_segmento",
                    f"{nombre}: falló su análisis ({e}); "
                    f"se salta y el monitoreo sigue.")

    es_local = os.path.isfile(url) or url.startswith("file://")
    # Un live de RED se reconecta de forma persistente (1.16);
    # un archivo local, no (termina y ya).
    es_red = (not es_local) and (
        stream_url is None
        or str(stream_url).lower().startswith(
            ("http", "tcp", "rtmp", "udp", "srt")))

    def _espera_reconexion(n):
        return min(60, 5 * (2 ** min(n, 4)))

    # 1.32: el vigilante de pedazos corre desde el
    # arranque del monitor, en su propio hilo, para que
    # ningún tranque del análisis detenga los cierres.
    threading.Thread(target=_hilo_pedazos,
                     daemon=True).start()

    intento = 0
    proxies_hls = {}
    ultimo_chequeo_disco = 0.0
    estado("Conectando con el en vivo…")
    while not stop_event.is_set():
        try:
            if stream_url is not None:
                entradas = [stream_url] if isinstance(stream_url, str) \
                    else list(stream_url)
            else:
                entradas = _resolver_stream_en_vivo(url)
        except Exception as e:
            if es_red or (not es_local
                          and max_reintentos is not None
                          and intento < max_reintentos):
                intento += 1
                espera = _espera_reconexion(intento)
                estado(f"Sin señal del en vivo; reintentando "
                       f"({intento}) en {espera} s…")
                stop_event.wait(espera)
                continue
            raise RuntimeError(
                "No se pudo conectar con el en vivo.\n" + str(e))
        cmd = [FFMPEG, "-y", "-v", "error"]
        for entrada in entradas:
            entrada_cmd = entrada
            # 1.31: si la entrada es una lista HLS, ffmpeg la
            # lee del proxy local de precarga en paralelo en
            # vez del servidor directo (ver _PrecargaHLS). Si
            # el proxy no se puede crear, se usa la dirección
            # de siempre: el vivo nunca se cae por esto.
            if isinstance(entrada, str) and entrada.lower().startswith(
                    ("http://", "https://")) and any(
                        marca in entrada.lower() for marca in
                        (".m3u8", "manifest", "hls")) and not entrada.lower().split("?")[0].endswith(
                        (".mp4", ".ts", ".mp3")):
                try:
                    if entrada not in proxies_hls:
                        proxies_hls[entrada] = _PrecargaHLS(
                            entrada,
                            conexiones=_perfil_valor(
                                "fragmentos_descarga", 16))
                    entrada_cmd = proxies_hls[entrada].url()
                except Exception:
                    entrada_cmd = entrada
            if str(entrada_cmd).lower().startswith(
                    ("http://", "https://")) and not str(
                        entrada_cmd).startswith("http://127.0.0.1"):
                cmd += ["-reconnect", "1", "-reconnect_streamed", "1",
                        "-reconnect_delay_max", "5"]
            cmd += ["-i", str(entrada_cmd)]
        if len(entradas) > 1:
            cmd += ["-map", "0:v:0", "-map", "1:a:0"]
        patron = os.path.join(buffer_dir, "seg_%05d.ts")
        cmd += ["-c", "copy", "-f", "segment",
                "-segment_time", str(segment_seconds),
                "-segment_format", "mpegts", "-reset_timestamps", "1",
                "-segment_start_number", str(siguiente_numero),
                patron]
        proc = _popen_registrado(
            cmd, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_sin_ventana())
        estado("Viendo en vivo")
        ultimo_aviso = 0.0
        sesion_inicio = time.monotonic()
        try:
            while proc.poll() is None:
                if stop_event.is_set():
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    break
                # Todos los segmentos menos el último ya terminaron.
                for nombre in listar_segmentos()[:-1]:
                    if nombre not in procesados:
                        _encolar_texto(nombre)
                        _procesar_seguro(nombre)
                limpiar_buffer()
                # Control de espacio en disco (1.16).
                ahora_d = time.monotonic()
                if ahora_d - ultimo_chequeo_disco >= 10:
                    ultimo_chequeo_disco = ahora_d
                    try:
                        libre = shutil.disk_usage(buffer_dir).free
                    except Exception:
                        libre = None
                    if libre is not None and libre < 150 * 1048576:
                        proc.terminate()
                        raise RuntimeError(
                            "Poco espacio en disco en tu "
                            "computadora (menos de 150 MB "
                            "libres): detuve el en vivo para "
                            "no llenarla. Libera espacio y "
                            "vuelve a darle a VER EN VIVO.")
                    if libre is not None and libre < 600 * 1048576:
                        tope_disco[0] = max(
                            2, int(600 // max(1, segment_seconds)))
                        limpiar_buffer()
                        if not aviso_disco[0]:
                            aviso_disco[0] = True
                            estado(
                                "Poco espacio en disco: guardo "
                                "menos minutos del en vivo por "
                                "seguridad…")
                    else:
                        tope_disco[0] = None
                ahora = time.monotonic()
                if ahora - ultimo_aviso >= 5:
                    ultimo_aviso = ahora
                    estado("Viendo en vivo")
                stop_event.wait(1)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        # El stream se detuvo o terminó: se procesa lo que quede,
        # incluido el último segmento, que ya quedó cerrado.
        # 1.26: antes de decidir los últimos, se espera (con
        # tope) a que los oídos terminen de transcribir lo
        # encolado: las decisiones de cierre también son por
        # contenido, no solo por volumen.
        for nombre in listar_segmentos():
            if nombre not in procesados:
                _encolar_texto(nombre)
        if hay_oidos:
            # Tope amplio (120 s): en una computadora lenta
            # la cola de transcripciones puede ir atrasada
            # y los últimos clips también merecen decidirse
            # por contenido. Si el dueño detuvo el en vivo,
            # la espera se corta al momento.
            tope_espera = time.monotonic() + 120.0
            while cola_textos.unfinished_tasks > 0 \
                    and time.monotonic() < tope_espera \
                    and not stop_event.is_set():
                stop_event.wait(0.2)
        for nombre in listar_segmentos():
            if nombre not in procesados:
                _procesar_seguro(nombre)
        # 1.32: con la captura ya muerta, TODOS los
        # segmentos están completos: la revisión final los
        # asigna al pedazo (y cierra los llenos que queden
        # por cerrar).
        _revisar_pedazo(incluir_ultimo=True)
        # El último pedazo se cierra con lo que haya: el
        # material bajado nunca se queda sin presentar.
        with pedazo_lock:
            _cerrar_pedazo()
        existentes = listar_segmentos()
        if existentes:
            try:
                siguiente_numero = int(
                    existentes[-1][4:-4]) + 1
            except ValueError:
                siguiente_numero = len(procesados)
        limpiar_buffer()
        if stop_event.is_set() or es_local or not es_red:
            break
        # Live de red que se cortó: reconexión PERSISTENTE
        # (1.16). Si la sesión que terminó fue sana (más de
        # un minuto viendo), el contador vuelve a cero: los
        # cortes sueltos de una transmisión de horas no se
        # acumulan hasta rendirse.
        if time.monotonic() - sesion_inicio > 60:
            intento = 0
        intento += 1
        if max_reintentos is not None and intento > max_reintentos:
            break
        espera = _espera_reconexion(intento)
        estado(f"El en vivo se cortó; reconectando ({intento}) "
               f"en {espera} s…")
        stop_event.wait(espera)
    vigia_fin.set()
    # 1.25: si el en vivo terminó y NUNCA salió un clip pero
    # sí hubo un mejor momento con audio de verdad, se corta
    # ese antes de cerrar: «guardé todo y no saqué nada» no
    # puede pasar ni en un en vivo corto.
    if not clips and mejor["nombre"] is not None \
            and mejor["energia"] >= PISO_AUDIO:
        sacar_clip(mejor["nombre"],
                   _motivo_trigger(
                       datos_seg.get(mejor["nombre"], {})))
    for _proxy in proxies_hls.values():
        try:
            _proxy.cerrar()
        except Exception:
            pass
    estado("En vivo detenido" if stop_event.is_set()
           else "La transmisión terminó")
    return {"clips": clips,
            "viendo_segundos": time.monotonic() - inicio,
            "buffer_dir": buffer_dir,
            "motivos": dict(motivos),
            "pedazos": pedazo_estado["n"],
            "pedazos_dir": pedazos_dir}


# ---------- Rendimiento: GPU si hay, CPU si no (1.16) ----------
# El dueño pidió que el programa use LOS RECURSOS REALES de la
# PC: si hay tarjeta gráfica (NVIDIA / Intel QuickSync / AMD),
# la codificación de video va por la GPU; si no, por el
# procesador con TODOS sus hilos (-threads 0). La detección se
# hace UNA vez (probando a codificar un frame de verdad: que
# el encoder exista en la lista de ffmpeg no garantiza que
# haya GPU presente) y queda en caché. Si la GPU falla a mitad
# de un trabajo, _run_video reintenta ese comando en CPU.
# Refuerzo 1.17 (el dueño vio su gráfica a 9% con la 1.15 y
# pidió que el programa jale TODO el potencial): la GPU
# también DECODIFICA y, cuando la cadena de filtros lo
# permite, también escala/recorta (ver _run_video); los clips
# de un mismo trabajo se procesan EN PARALELO según los
# núcleos (ver _ejecutar_clips_en_paralelo); y las descargas
# bajan 8 fragmentos a la vez.

# Caché de la detección de GPU: (proveedor, codec, etiqueta)
# con proveedor en {"nvidia", "intel", "amd", None}. Las
# pruebas pueden ASIGNARLO para simular un proveedor.
_GPU_CACHE = None

# ---------- Perfil de PC aplicado (1.18) ----------
# La auto-optimización: la app analiza la computadora al abrir
# (optimizador_pc.py) y le pasa el PERFIL DE TRABAJO al motor
# con aplicar_perfil(). Si hay perfil, el motor usa SU encoder,
# SUS hilos, SUS fragmentos de descarga y SU paralelismo en vez
# de los valores fijos/de detección de antes; sin perfil, todo
# funciona como en la 1.17 (la detección de GPU queda de
# respaldo). El perfil NUNCA tumba un trabajo: si algo del
# perfil no se puede leer, se cae al comportamiento anterior.
_PERFIL_PC = None

# codec del perfil -> proveedor, para el hwaccel de decodificación.
_PROVEEDOR_POR_CODEC = {"h264_nvenc": "nvidia", "h264_qsv": "intel",
                        "h264_amf": "amd", "libx264": None}


def aplicar_perfil(perfil):
    """Guarda el perfil de trabajo de ESTA computadora (dict de
    optimizador_pc.calcular_perfil) para que el motor lo use.
    Devuelve el perfil guardado (o None si no era un dict)."""
    global _PERFIL_PC, _GPU_CACHE
    if not isinstance(perfil, dict):
        _PERFIL_PC = None
        return None
    _PERFIL_PC = dict(perfil)
    # La detección automática ya no manda: se limpia la caché
    # para que _gpu_info lea del perfil desde ahora.
    _GPU_CACHE = None
    return _PERFIL_PC


def perfil_aplicado():
    """El perfil de PC en uso, o None si no se aplicó ninguno."""
    return _PERFIL_PC


def _perfil_valor(clave, defecto=None):
    if _PERFIL_PC is None:
        return defecto
    valor = _PERFIL_PC.get(clave, defecto)
    return defecto if valor is None else valor

_PROVEEDORES_GPU = (
    ("nvidia", "h264_nvenc", "tu tarjeta gráfica NVIDIA"),
    ("intel", "h264_qsv", "tu tarjeta gráfica Intel (QuickSync)"),
    ("amd", "h264_amf", "tu tarjeta gráfica AMD"),
)

# hwaccel de DECODIFICACIÓN por proveedor (1.17).
_HWACCEL_POR_PROVEEDOR = {"nvidia": "cuda", "intel": "qsv",
                          "amd": "d3d11va"}


def _encoder_funciona(codec):
    # 1.21: la prueba va a 320x180, NO a 128x72. NVENC (NVIDIA)
    # rechaza cuadros de menos de 145 px de ancho: con la prueba
    # chiquita la gráfica de verdad FALLABA la detección en PCs
    # reales y el programa caía al procesador en silencio, que
    # es justo lo que el dueño reportó ("no me está usando
    # nada, solamente procesador"). 320x180 lo aceptan NVENC,
    # QuickSync y AMF.
    try:
        r = subprocess.run(
            [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
             "-i", "testsrc2=size=320x180:duration=0.2",
             "-c:v", codec, "-f", "null", "-"],
            capture_output=True, timeout=25)
        return r.returncode == 0
    except Exception:
        return False


def etiqueta_encoder_sin_probar():
    """Etiqueta del codificador SIN probar el hardware (1.21):
    para mostrarla en la interfaz sin congelarla. La prueba de
    encoders tarda segundos y NUNCA debe correr en el hilo de
    la ventana; esto devuelve la etiqueta del perfil aplicado
    o la ya detectada, y si todavía no se sabe, lo dice."""
    et = _perfil_valor("encoder_etiqueta")
    if et:
        return et
    if _GPU_CACHE is not None:
        return _GPU_CACHE[2]
    return "tu computadora (detectando…)"


def _gpu_info():
    """(proveedor, codec, etiqueta) del hardware de video de
    la PC: la GPU más capaz que de verdad codifica (se prueba
    codificando un frame, no solo mirando la lista de ffmpeg),
    o el procesador si no hay GPU usable. Se detecta una vez
    y queda en caché (_GPU_CACHE)."""
    global _GPU_CACHE
    if _GPU_CACHE is not None:
        return _GPU_CACHE
    # 1.18: si hay perfil de PC aplicado, SU encoder manda (la
    # auto-optimización ya probó que ese encoder funciona en
    # ESTA computadora al calcular el perfil).
    codec_perfil = _perfil_valor("encoder_video")
    if codec_perfil:
        prov = _PROVEEDOR_POR_CODEC.get(codec_perfil)
        etiqueta = (_perfil_valor("encoder_etiqueta")
                    or dict((c, e) for _p, c, e in
                            _PROVEEDORES_GPU).get(
                                codec_perfil, "el procesador"))
        _GPU_CACHE = (prov, codec_perfil, etiqueta)
        return _GPU_CACHE
    for prov, codec, etiqueta in _PROVEEDORES_GPU:
        if _encoder_funciona(codec):
            _GPU_CACHE = (prov, codec, etiqueta)
            return _GPU_CACHE
    _GPU_CACHE = (None, "libx264", "el procesador")
    return _GPU_CACHE


def encoder_video():
    """(codec, etiqueta_para_el_usuario) del codificador que
    se va a usar: la GPU si la PC tiene una usable; si no, el
    procesador. La etiqueta se muestra en el estado del
    programa ("Usando tu tarjeta gráfica NVIDIA…" / "Usando
    el procesador…") para que el dueño VEA qué se está usando."""
    _, codec, etiqueta = _gpu_info()
    return (codec, etiqueta)


def args_decodificador_gpu():
    """Argumentos de DECODIFICACIÓN por GPU (hwaccel de
    entrada) según el proveedor detectado (1.17): la GPU no
    solo codifica, también abre el video. [] si no hay GPU."""
    hw = _HWACCEL_POR_PROVEEDOR.get(_gpu_info()[0] or "")
    return ["-hwaccel", hw] if hw else []


def args_encoder(crf, forzar_cpu=False):
    """Los argumentos de codificación de video para los
    comandos de ffmpeg: GPU con su control de calidad
    equivalente al CRF, o libx264 con todos los hilos."""
    codec = "libx264" if forzar_cpu else encoder_video()[0]
    # 1.18: los hilos por ffmpeg salen del perfil de la PC (si
    # hay varios clips en paralelo, los núcleos se reparten);
    # sin perfil, 0 = todos los hilos, como antes.
    hilos = str(_perfil_valor("hilos_ffmpeg", 0) or 0)
    if codec == "libx264":
        return ["-c:v", "libx264", "-preset", "veryfast",
                "-crf", str(crf), "-threads", hilos]
    if codec == "h264_nvenc":
        return ["-c:v", codec, "-preset", "p4", "-rc", "vbr",
                "-cq", str(crf), "-threads", hilos]
    if codec == "h264_qsv":
        return ["-c:v", codec, "-preset", "veryfast",
                "-global_quality", str(crf), "-threads", hilos]
    return ["-c:v", codec, "-quality", "speed", "-rc", "cqp",
            "-qp_i", str(crf), "-qp_p", str(crf),
            "-threads", hilos]


# Registro de renders (1.17): cómo salió el último trabajo de
# video — por la GPU completa, solo decodificando en GPU o por
# CPU — para que la app lo muestre y lo deje en el historial.
REGISTRO_RENDER = []


def ultimo_render():
    """{"camino": "gpu_total"|"gpu_decode"|"cpu", "codec": ...}
    del último render que salió bien, o None si aún no hubo."""
    return REGISTRO_RENDER[-1] if REGISTRO_RENDER else None


# Registro de fallos de la GPU (1.20): si la tarjeta gráfica
# se intentó y falló, aquí queda EL MOTIVO (recortado). Antes
# el respaldo a CPU era silencioso y no había forma de saber
# por qué una PC con gráfica renderizaba con el procesador:
# ahora la app lo deja escrito en el historial por trabajo.
ERRORES_GPU = []


def ultimo_error_gpu():
    """El motivo del último fallo de la vía GPU, o None."""
    return ERRORES_GPU[-1] if ERRORES_GPU else None


def _registrar_error_gpu(motivo):
    ERRORES_GPU.append(str(motivo)[-300:])
    if len(ERRORES_GPU) > 20:
        del ERRORES_GPU[:-20]


def _registrar_render(camino, codec):
    REGISTRO_RENDER.append({"camino": camino, "codec": codec})
    if len(REGISTRO_RENDER) > 50:
        del REGISTRO_RENDER[:-50]


def _cmd_cpu(cmd):
    """El mismo comando pero codificando en CPU (libx264):
    se empalma el bloque del encoder, que en todos los
    comandos del motor va de "-c:v" hasta justo antes de
    "-c:a"."""
    cmd_cpu = list(cmd)
    j = cmd_cpu.index("-c:v")
    fin = j
    while fin < len(cmd_cpu) and cmd_cpu[fin] != "-c:a":
        fin += 1
    # OJO: forzar_cpu=True — sin eso, args_encoder devuelve
    # los args de la GPU y el "respaldo" repetiría el mismo
    # encoder que acaba de fallar (bug heredado de la 1.16,
    # cazado en las pruebas de la 1.17).
    cmd_cpu[j:fin] = args_encoder(23, forzar_cpu=True)
    return cmd_cpu


def _insertar_antes_de_input(cmd, args):
    """Inserta argumentos de ENTRADA (hwaccel) justo antes del
    primer "-i": es donde ffmpeg los acepta."""
    cmd2 = list(cmd)
    i = cmd2.index("-i")
    return cmd2[:i] + list(args) + cmd2[i:]


def _cadena_filtros(cmd):
    """El valor de -filter_complex o de -vf del comando
    ("" si no trae)."""
    for flag in ("-filter_complex", "-vf"):
        if flag in cmd:
            i = cmd.index(flag)
            if i + 1 < len(cmd):
                return cmd[i + 1]
    return ""


# Filtros que la GPU puede hacer SOLA (escalar/recortar y
# pases neutros). Si la cadena trae cualquier otro
# (subtitles, overlay, drawtext, hstack, vstack, format…),
# los filtros se quedan en CPU: la vía "GPU total" no aplica,
# pero la decodificación y la codificación sí van por GPU.
_FILTROS_GPU_OK = {"scale", "crop", "setsar", "null", "fps"}


def _filtros_solo_gpu(cadena):
    """True si TODOS los filtros de la cadena están en la
    lista blanca de la GPU. Ante la duda (no se puede
    analizar), False: manda la vía de decodificación."""
    if not cadena:
        return False
    for trozo in cadena.split(";"):
        trozo = re.sub(r"^\[[^\]]*\]", "", trozo.strip())
        for parte in trozo.split(","):
            parte = re.sub(r"^\[[^\]]*\]", "", parte.strip())
            m = re.match(r"([a-z_][a-z0-9_]*)", parte)
            if not m or m.group(1) not in _FILTROS_GPU_OK:
                return False
            parte = re.sub(r"\[[^\]]*\]$", "", parte)
    return True


def _cmd_gpu_total(cmd, hw):
    """El comando con TODO en la GPU: decodificación hwaccel
    con salida en la GPU y el escalado cambiado por su
    versión de GPU (scale_cuda / scale_qsv)."""
    cmd2 = _insertar_antes_de_input(
        cmd, ["-hwaccel", hw, "-hwaccel_output_format", hw])
    nombre = "scale_cuda" if hw == "cuda" else "scale_qsv"
    for flag in ("-filter_complex", "-vf"):
        if flag in cmd2:
            i = cmd2.index(flag)
            cmd2[i + 1] = re.sub(r"(?<![a-z0-9_])scale=",
                                 nombre + "=", cmd2[i + 1])
            break
    return cmd2


def _run_video(cmd, **kwargs):
    """Corre un comando de render empujando la GPU de verdad
    (1.17), con respaldo silencioso escalonado — la GPU
    nunca tumba un trabajo:
      a) GPU TOTAL: decodifica, escala/recorta y codifica en
         la GPU (solo si la cadena de filtros es de las que
         la GPU puede hacer sola; AMD se salta esta vía
         porque su hwaccel no expone filtros equivalentes).
      b) GPU DECODE: decodifica por GPU (hwaccel), filtros
         en CPU, codifica por GPU.
      c) CPU: como siempre (libx264 con todos los hilos).
    Si una vía falla se prueba la siguiente. El camino que
    funcionó queda en REGISTRO_RENDER (ver ultimo_render()).
    Sin GPU (libx264) se corre el comando tal cual, como
    antes."""
    codec = encoder_video()[0]
    if codec == "libx264" or codec not in cmd:
        r = _run(cmd, **kwargs)
        _registrar_render("cpu", "libx264")
        return r
    prov = _gpu_info()[0]
    hw = _HWACCEL_POR_PROVEEDOR.get(prov or "")
    variantes = []
    if hw in ("cuda", "qsv") and _filtros_solo_gpu(
            _cadena_filtros(cmd)):
        variantes.append(("gpu_total", _cmd_gpu_total(cmd, hw)))
    if hw:
        variantes.append(
            ("gpu_decode",
             _insertar_antes_de_input(cmd, ["-hwaccel", hw])))
    variantes.append(("cpu", None))
    ultimo_error = None
    for camino, variante in variantes:
        try:
            if variante is None:
                r = _run(_cmd_cpu(cmd), **kwargs)
                _registrar_render("cpu", "libx264")
                return r
            r = _run(variante, **kwargs)
            _registrar_render(camino, codec)
            return r
        except Exception as e:
            ultimo_error = e
            if variante is not None:
                # 1.20: la vía GPU falló — queda el motivo
                # registrado para el historial (antes el
                # respaldo a CPU era invisible).
                _registrar_error_gpu(f"{camino}: {e}")
    raise ultimo_error


# ---------- Clips en PARALELO dentro de un trabajo (1.17) ----
# Antes los clips de un trabajo salían UNO en uno: la PC
# quedaba "superficial" (la gráfica del dueño no pasaba de
# 9%). Ahora los clips del mismo video se procesan a la vez,
# tantos como núcleos tenga la PC (tope 3: con GPU + CPU
# rinden más 2-3 renders simultáneos; más solo se pelean los
# recursos). El patrocinio se sigue aplicando después, en
# serie, como siempre.

_ULTIMOS_TIEMPOS_CLIPS = []


def paralelismo_clips():
    """Cuántos clips se procesan A LA VEZ: si hay perfil de PC
    (1.18), el que calculó la auto-optimización para ESTA
    máquina; si no, según los núcleos del procesador
    (>=8 → 3, >=4 → 2, menos → 1), tope 3."""
    por_perfil = _perfil_valor("clips_en_paralelo")
    if por_perfil:
        try:
            return max(1, min(4, int(por_perfil)))
        except (TypeError, ValueError):
            pass
    try:
        nucleos = os.cpu_count() or 1
    except Exception:
        nucleos = 1
    if nucleos >= 8:
        return 3
    if nucleos >= 4:
        return 2
    return 1


def ultimos_tiempos_clips():
    """Lista de (inicio, fin) en tiempo monotónico de los
    clips del último trabajo ejecutado en paralelo: sirve
    para comprobar el solape real entre clips."""
    return list(_ULTIMOS_TIEMPOS_CLIPS)


def _ejecutar_clips_en_paralelo(trabajos, al_completar=None):
    """Ejecuta `trabajos` (una función sin argumentos por
    clip) en paralelo y devuelve los resultados EN EL ORDEN
    de la lista. `al_completar(completados, total)` se llama
    tras cada clip terminado (con candado: el conteo es
    monótono aunque los clips terminen desordenados). Si un
    clip falla, se espera a los demás y se levanta el primer
    error: el trabajo falla como fallaba en serie."""
    import threading
    from concurrent.futures import ThreadPoolExecutor
    global _ULTIMOS_TIEMPOS_CLIPS
    n = len(trabajos)
    resultados = [None] * n
    tiempos = [None] * n
    errores = {}
    candado = threading.Lock()
    completados = [0]

    def correr(i, fn):
        t0 = time.monotonic()
        try:
            resultados[i] = fn()
        except Exception as e:
            errores[i] = e
        finally:
            tiempos[i] = (t0, time.monotonic())
            if al_completar:
                with candado:
                    completados[0] += 1
                    al_completar(completados[0], n)

    maxp = max(1, min(paralelismo_clips(), n)) if n else 1
    if maxp <= 1 or n <= 1:
        for i, fn in enumerate(trabajos):
            correr(i, fn)
    else:
        with ThreadPoolExecutor(max_workers=maxp) as ex:
            list(ex.map(lambda par: correr(*par),
                        enumerate(trabajos)))
    _ULTIMOS_TIEMPOS_CLIPS = [t for t in tiempos if t]
    if errores:
        raise errores[min(errores)]
    return resultados


# ---------- Visor interno (1.15): VER el video / en vivo ----------
# El visor del programa no es un reproductor nativo: muestra frames
# sueltos extraídos con ffmpeg y los refresca varias veces por
# segundo. Alcanza para ver el movimiento, ubicar el momento
# emocionante y saltar hacia atrás (-30 s, -5 min, -30 min).

def extraer_frame_visor(video_path, segundo, out_png, ancho=480):
    """Extrae con ffmpeg el frame del segundo pedido como PNG
    escalado a `ancho` px (manteniendo la proporción). Devuelve
    out_png. Lanza RuntimeError si no se pudo. (Nombre aparte:
    ya existía un extraer_frame con otra firma para las
    previsualizaciones de Gamer/Podcast y no se toca.)"""
    if not video_path:
        # 1.18: sin ruta no se llama a ffmpeg con None (eso
        # soltaba el error en inglés "expected str, bytes or
        # os.PathLike object, not NoneType" frente al usuario).
        raise RuntimeError("Todavía no hay video para mostrar.")
    carpeta = os.path.dirname(out_png)
    if carpeta:
        os.makedirs(carpeta, exist_ok=True)
    # Si quedaba un PNG de un frame anterior en la misma ruta,
    # se borra: si no, un fallo de ffmpeg (que a veces sale
    # con código 0 sin escribir nada) parecería un éxito con
    # la imagen vieja.
    try:
        os.remove(out_png)
    except OSError:
        pass
    segundo = max(0.0, float(segundo))
    # 1.22 (punto C2): decodificación por la GRÁFICA
    # (hwaccel según el perfil de la PC: cuda/qsv/d3d11va)
    # para que el visor no se frizze sacando frames; si la
    # gráfica falla, se reintenta por el procesador y el
    # motivo queda registrado en el historial (ERRORES_GPU,
    # el mismo registro de los renders).
    hw = []
    try:
        hw = args_decodificador_gpu()
    except Exception:
        hw = []
    base = [FFMPEG, "-y", "-v", "error"]
    cola = ["-ss", f"{segundo:.2f}", "-i", video_path,
            "-frames:v", "1",
            "-vf", f"scale={int(ancho)}:-2,setsar=1",
            out_png]
    if hw:
        try:
            _run(base + hw + cola, timeout=25)
        except Exception as e:
            _registrar_error_gpu(
                f"Visor: la decodificación por gráfica "
                f"({hw[-1]}) falló y se siguió con el "
                f"procesador: {e}")
            _run(base + cola, timeout=25)
    else:
        _run(base + cola, timeout=25)
    if not os.path.isfile(out_png) and segundo <= 90:
        # Respaldo (1.25): hay segmentos que empiezan a mitad
        # de un grupo de frames (pasa al cortar un en vivo que
        # se repite en bucle y con algunas señales): la
        # búsqueda rápida sale con código 0 pero NO escribe
        # imagen, y el visor se quedaba «esperando la primera
        # imagen» para siempre. Se reintenta UNA vez con
        # búsqueda exacta (el -ss DESPUÉS del -i: ffmpeg
        # decodifica desde el principio del segmento y
        # descarta hasta el punto), que sí encuentra el frame.
        # Solo con segundos chicos (segmentos del en vivo y
        # miniaturas): en un video largo decodificar desde el
        # principio sería demasiado lento.
        cola_exacta = ["-i", video_path, "-ss",
                       f"{segundo:.2f}", "-frames:v", "1",
                       "-vf", f"scale={int(ancho)}:-2,setsar=1",
                       out_png]
        try:
            _run(base + cola_exacta, timeout=25)
        except Exception:
            pass
    if not os.path.isfile(out_png):
        raise RuntimeError("No se pudo sacar la imagen de ese momento.")
    return out_png


_DUR_SEG_CACHE = {}
_SEG_CURSO_CACHE = {}


def _duracion_segmento(ruta):
    """Duración de un segmento del buffer, con caché por
    (ruta, tamaño, mtime): los segmentos ya cerrados no se vuelven
    a medir; solo el que se está escribiendo cambia."""
    try:
        st = os.stat(ruta)
        clave = (ruta, st.st_size, int(st.st_mtime))
    except OSError:
        return 0.0
    if clave in _DUR_SEG_CACHE:
        return _DUR_SEG_CACHE[clave]
    try:
        dur = video_duration_seconds(ruta)
    except Exception:
        dur = 0.0
    if len(_DUR_SEG_CACHE) > 500:
        _DUR_SEG_CACHE.clear()
    _DUR_SEG_CACHE[clave] = dur
    return dur


def _segmento_en_curso(ruta):
    """¿Este segmento lo está escribiendo ffmpeg TODAVÍA?

    Señales: su mtime es de hace menos de 1 s, o su tamaño/mtime
    cambió entre dos observaciones. El veredicto se cachea ~0.8 s
    por (ruta, tamaño, mtime) para no dormir en cada refresco del
    visor. Un segmento cerrado (el monitor se detuvo) deja de
    estar "en curso" en cuanto su archivo se queda quieto."""
    try:
        st = os.stat(ruta)
    except OSError:
        return True
    ahora = time.monotonic()
    prev = _SEG_CURSO_CACHE.get(ruta)
    if prev and prev[0] == st.st_size and prev[1] == st.st_mtime \
            and ahora - prev[2] < 0.8:
        return prev[3]
    en_curso = (time.time() - st.st_mtime) < 1.0
    if not en_curso:
        if prev and prev[0] == st.st_size and prev[1] == st.st_mtime:
            en_curso = False  # quieto en dos observaciones separadas
        else:
            # Primera observación de este estado del archivo:
            # segunda lectura tras una pausa corta.
            time.sleep(0.25)
            try:
                st2 = os.stat(ruta)
                en_curso = st2.st_size != st.st_size \
                    or st2.st_mtime != st.st_mtime
            except OSError:
                en_curso = True
    if len(_SEG_CURSO_CACHE) > 500:
        _SEG_CURSO_CACHE.clear()
    _SEG_CURSO_CACHE[ruta] = (st.st_size, st.st_mtime, ahora, en_curso)
    return en_curso


def _nombres_segmentos_buffer(buffer_dir):
    """Segmentos del buffer en orden (seg_*.ts del formato nuevo;
    se aceptan seg_*.mp4 viejos si quedara alguno)."""
    if not buffer_dir or not os.path.isdir(buffer_dir):
        return []
    return sorted(
        n for n in os.listdir(buffer_dir)
        if n.startswith("seg_")
        and (n.endswith(".ts") or n.endswith(".mp4")))


def info_buffer_en_vivo(buffer_dir):
    """Lista los segmentos del buffer rodante en orden, cada uno
    con su inicio acumulado (segundos desde el segmento más viejo
    que queda en el buffer) y su duración MEDIDA con ffprobe —
    con -c copy los segmentos duran lo que manden los keyframes,
    no un largo fijo, y el mapeo tiempo→segmento usa esas
    duraciones reales.

    El último segmento puede estar EN CURSO (ffmpeg escribiendo).
    Como es MPEG-TS, lo ya escrito SÍ se puede leer: entra en la
    lista con la duración medida hasta el momento y marcado
    "en_curso": True, para que los frames del borde salgan de él.
    Las posiciones nunca pasan de lo medido, así que un salto
    nunca apunta a material que aún no existe; si el objetivo cae
    en el segmento en curso, cae sobre su parte ya escrita.
    Devuelve {"segmentos": [...], "total": segundos utilizables,
    "hay_en_curso": bool}."""
    segmentos = []
    total = 0.0
    hay_en_curso = False
    nombres = _nombres_segmentos_buffer(buffer_dir)
    for i, nombre in enumerate(nombres):
        ruta = os.path.join(buffer_dir, nombre)
        es_ultimo = i == len(nombres) - 1
        en_curso = es_ultimo and _segmento_en_curso(ruta)
        if en_curso:
            hay_en_curso = True
        dur = _duracion_segmento(ruta)
        if dur <= 0:
            continue
        segmentos.append({"nombre": nombre, "ruta": ruta,
                          "inicio": total, "duracion": dur,
                          "en_curso": bool(en_curso)})
        total += dur
    return {"segmentos": segmentos, "total": total,
            "hay_en_curso": hay_en_curso}


def _segmento_en(segmentos, posicion):
    for seg in segmentos:
        if posicion < seg["inicio"] + seg["duracion"]:
            return seg
    return segmentos[-1] if segmentos else None


def frame_en_buffer(buffer_dir, segundos_atras, out_png, ancho=480):
    """Frame de hace `segundos_atras` segundos contando desde el
    borde en vivo (el final del buffer utilizable). Si se pide
    más atrás de lo que el buffer alcanza, se devuelve el frame
    más viejo que haya. Devuelve (out_png, info) con info =
    {"total", "edad_real", "posicion"}: la edad real puede ser
    menor que la pedida si el buffer todavía no acumuló tanto
    tiempo. Si el segmento objetivo es el que se está escribiendo,
    el frame se saca de una COPIA instantánea de su parte ya
    escrita, para que ffmpeg no lea un archivo que cambia
    debajo de él."""
    info = info_buffer_en_vivo(buffer_dir)
    total = info["total"]
    if not info["segmentos"] or total <= 0:
        raise RuntimeError(
            "Todavía no hay imágenes del en vivo: espera unos "
            "segundos a que el programa empiece a mirar.")
    edad = min(max(0.0, float(segundos_atras)), max(0.0, total - 0.1))
    posicion = total - edad
    # Nunca pedir el frame exactamente al final del buffer: ahí
    # ya no hay frame y ffmpeg no devuelve imagen. Se pide un
    # pelo antes del borde.
    posicion = max(0.0, min(posicion, total - 0.15))
    seg = _segmento_en(info["segmentos"], posicion)
    local = min(posicion - seg["inicio"],
                max(0.0, seg["duracion"] - 0.1))
    fuente = seg["ruta"]
    if seg.get("en_curso"):
        copia = os.path.join(os.path.dirname(out_png),
                             "_visor_seg_curso.ts")
        try:
            shutil.copyfile(seg["ruta"], copia)
            fuente = copia
        except OSError:
            fuente = seg["ruta"]
        local = min(local, max(0.0, seg["duracion"] - 0.6))
    # Escalera de intentos (1.16): la duración que mide
    # ffprobe puede pasar del último frame DECODIFICABLE
    # (la estima con timestamps, a veces del audio, y la cola
    # del segmento en curso queda cortada a mitad de un grupo
    # de frames). Si el punto pedido no da imagen, se retrocede
    # de a poco dentro del segmento hasta dar con un frame
    # real; la edad devuelta se recalcula con el punto que SÍ
    # dio imagen, para que el indicador "Viendo −M:SS" no
    # mienta.
    candidatos = []
    for resta in (0.0, 0.8, 1.6, 2.4, 3.2):
        c = max(0.0, local - resta)
        if c not in candidatos:
            candidatos.append(c)
    ultimo_error = None
    for c in candidatos:
        try:
            extraer_frame_visor(fuente, c, out_png, ancho=ancho)
            pos_real = seg["inicio"] + c
            return out_png, {
                "total": total,
                "edad_real": max(0.0, total - pos_real),
                "posicion": pos_real}
        except RuntimeError as e:
            ultimo_error = e
    # Respaldo: el último segmento COMPLETO distinto del
    # objetivo, también con escalera hacia su final.
    completos = [s for s in info["segmentos"]
                 if not s.get("en_curso")
                 and s["ruta"] != seg["ruta"]]
    if completos:
        ult = completos[-1]
        for resta in (0.2, 1.0, 1.8, 2.6):
            c = max(0.0, ult["duracion"] - resta)
            try:
                extraer_frame_visor(ult["ruta"], c, out_png,
                                    ancho=ancho)
                pos_real = ult["inicio"] + c
                return out_png, {
                    "total": total,
                    "edad_real": max(0.0, total - pos_real),
                    "posicion": pos_real}
            except RuntimeError as e:
                ultimo_error = e
    raise ultimo_error or RuntimeError(
        "No se pudo sacar la imagen de ese momento.")


def make_clip_desde(input_path, out_dir, desde, clip_seconds=30,
                    vertical=True, watermark_image=None,
                    watermark_frac=0.20,
                    calidad="maxima", patrocinio=None,
                    nombre="clip_desde_visor",
                    subtitle_file=None, animacion_sub="completo",
                    encuadre="zoom"):
    """Crea UN clip que empieza (casi) en el segundo `desde` del
    video dado, usando make_clips para el formato final. Primero
    se recorta un tramo temporal que empieza justo en `desde`
    (con -ss antes de -i, corte rápido) y make_clips lo deja en
    el formato del modo. Devuelve la ruta del clip creado."""
    os.makedirs(out_dir, exist_ok=True)
    total = video_duration_seconds(input_path)
    if total <= 0:
        raise RuntimeError("No se pudo leer el video.")
    clip_seconds = max(5, int(clip_seconds))
    desde = min(max(0.0, float(desde)), max(0.0, total - 1))
    tmp = os.path.join(out_dir, "_visor_tramo.mp4")
    # Si el clip lleva subtítulos, se desplazan al tiempo del
    # tramo (el tramo recortado empieza en 0, el .srt no).
    sub_final = subtitle_file
    sub_tmp = None
    if subtitle_file and os.path.isfile(subtitle_file) \
            and desde > 0.05:
        sub_tmp = os.path.join(out_dir, "_subs_tramo.srt")
        sub_final = _srt_desplazado(subtitle_file, sub_tmp, desde)
    try:
        _run_video([FFMPEG, "-y", "-v", "error",
              "-ss", f"{desde:.2f}", "-i", input_path,
              "-t", str(clip_seconds),
              *args_encoder(23),
              "-c:a", "aac", tmp])
        hechos = make_clips(
            tmp, out_dir, clip_seconds=clip_seconds, clip_count=1,
            vertical=vertical, watermark_image=watermark_image,
            watermark_frac=watermark_frac,
            calidad=calidad, patrocinio=patrocinio,
            subtitle_file=sub_final, animacion_sub=animacion_sub,
            encuadre=encuadre)
    finally:
        for _r in (tmp, sub_tmp):
            if _r:
                try:
                    os.remove(_r)
                except OSError:
                    pass
    if not hechos:
        raise RuntimeError("No se pudo crear el clip desde ese punto.")
    n = 1
    while os.path.exists(os.path.join(out_dir, f"{nombre}_{n:03d}.mp4")):
        n += 1
    destino = os.path.join(out_dir, f"{nombre}_{n:03d}.mp4")
    os.replace(hechos[0], destino)
    return destino


def mejor_posicion_buffer(buffer_dir, ventana_seg, clip_seg):
    """El mejor sitio para un clip de `clip_seg` segundos
    dentro de los últimos `ventana_seg` del buffer rodante
    (1.26): cada ventana candidata se puntúa por la energía
    de su audio y, entre las tres mejores, por las personas
    en escena (los ojos). Así un «30 ↩» no corta a ciegas el
    final: busca lo mejor de esos 30 minutos. Devuelve el
    inicio (segundos desde el buffer, como lo entiende
    clip_desde_buffer) o None si no hay datos."""
    info = info_buffer_en_vivo(buffer_dir)
    segs = info["segmentos"]
    total = info["total"]
    if not segs or total <= 0:
        return None
    clip_seg = float(clip_seg)
    desde = max(0.0, total - float(ventana_seg))
    tmp_wav = os.path.join(buffer_dir, "_energia_tmp.wav")
    energias = []
    for s in segs:
        if s["inicio"] + s["duracion"] < desde:
            energias.append(None)
            continue
        e = _energia_media_segmento(s["ruta"], tmp_wav)
        energias.append(e if e is not None else 0.0)
    candidatos = []
    for s in segs:
        ini = s["inicio"]
        if ini < desde - 0.01 or ini > total - clip_seg + 0.01:
            continue
        fin = ini + clip_seg
        suma = 0.0
        peso = 0.0
        for j, s2 in enumerate(segs):
            if energias[j] is None:
                continue
            solape = (min(s2["inicio"] + s2["duracion"], fin)
                      - max(s2["inicio"], ini))
            if solape > 0:
                suma += energias[j] * solape
                peso += solape
        if peso > 0:
            candidatos.append((ini, suma / peso))
    if not candidatos:
        return None
    candidatos.sort(key=lambda c: -c[1])
    mejor_ini, mejor_e = candidatos[0]
    mejor_score = mejor_e
    for ini, e in candidatos[:3]:
        caras = 0
        try:
            import ia_local
            png = os.path.join(buffer_dir, "_mejor_tmp.png")
            frame_en_buffer(
                buffer_dir,
                max(0.0, total - (ini + clip_seg / 2.0)),
                png, ancho=320)
            caras = len(ia_local.detectar_caras_en_imagen(png))
        except Exception:
            caras = 0
        score = e * (1.0 + 0.15 * min(caras, 3))
        if score > mejor_score:
            mejor_score, mejor_ini = score, ini
    return mejor_ini


def clip_desde_buffer(buffer_dir, posicion, clip_seconds=30,
                      out_dir=None, vertical=True,
                      watermark_image=None, watermark_frac=0.20,
                      calidad="maxima",
                      patrocinio=None, encuadre="zoom"):
    """Crea un clip desde un punto del buffer rodante del en vivo.
    `posicion` son segundos contados desde el segmento más viejo
    del buffer (ver info_buffer_en_vivo). Concatena los segmentos
    que cubren el tramo y delega en make_clip_desde. Si el punto
    está tan cerca del borde que no alcanza el largo pedido, el
    clip empieza un poco antes para salir completo."""
    info = info_buffer_en_vivo(buffer_dir)
    total = info["total"]
    if not info["segmentos"] or total <= 0:
        raise RuntimeError(
            "Todavía no hay suficiente en vivo guardado para "
            "sacar un clip desde ahí.")
    if out_dir is None:
        out_dir = os.path.dirname(os.path.abspath(buffer_dir))
    os.makedirs(out_dir, exist_ok=True)
    clip_seconds = max(5, int(clip_seconds))
    inicio = min(max(0.0, float(posicion)),
                 max(0.0, total - clip_seconds))
    fin = min(total, inicio + clip_seconds + 1)
    elegidos = [s for s in info["segmentos"]
                if s["inicio"] + s["duracion"] > inicio
                and s["inicio"] < fin]
    if not elegidos:
        raise RuntimeError("Ese momento ya salió del buffer.")
    lista = os.path.join(out_dir, "_visor_concat.txt")
    junto = os.path.join(out_dir, "_visor_concat.mp4")
    try:
        with open(lista, "w", encoding="utf-8") as f:
            for seg in elegidos:
                ruta = seg["ruta"].replace("'", "'\\''")
                f.write(f"file '{ruta}'\n")
        _run([FFMPEG, "-y", "-v", "error", "-f", "concat",
              "-safe", "0", "-i", lista, "-c", "copy", junto])
        return make_clip_desde(
            junto, out_dir, inicio - elegidos[0]["inicio"],
            clip_seconds=clip_seconds, vertical=vertical,
            watermark_image=watermark_image,
            watermark_frac=watermark_frac, calidad=calidad,
            patrocinio=patrocinio, nombre="clip_en_vivo_visor",
            encuadre=encuadre)
    finally:
        for ruta in (lista, junto):
            try:
                os.remove(ruta)
            except OSError:
                pass


def _escape_drawtext(text):
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


CALIDADES = {
    # nombre: (ancho vertical, alto vertical, crf)  -> menos crf = mejor calidad
    "maxima": (1080, 1920, 18),
    "alta": (720, 1280, 20),
    "media": (540, 960, 23),
}


def _dims(vertical, calidad):
    w, h, crf = CALIDADES.get(calidad, CALIDADES["maxima"])
    return (w, h, crf) if vertical else (h, w, crf)


def make_gamer_clips(input_path, out_dir, clip_seconds=30, clip_count=3,
                     cam_position="arriba", watermark_image=None,
                     watermark_frac=0.20, progress=None,
                     calidad="maxima", patrocinio=None,
                     subtitle_file=None, animacion_sub="completo",
                     cam_esquina="auto", cam_frac=0.33,
                     cam_rect=None):
    """
    Modo Gamer: clip vertical con layout DIVIDIDO (1.16): el
    RECUADRO de la facecam del streamer (el rectángulo con
    borde incrustado en la transmisión) va ARRIBA EN GRANDE
    a todo el ancho, y el juego ocupa el resto de la
    pantalla. El recuadro se recorta EXACTO: el detectado
    por detectar_camara() o el de cam_rect; sin detección,
    la esquina elegida (cam_esquina) con su tamaño
    (cam_frac). cam_position: "arriba" o "abajo" (de qué
    lado va la cámara en el clip).

    Acabado de la foto de referencia del dueño (1.17): la
    franja de la cámara ocupa ~25-30% del alto del clip y el
    juego todo lo demás, y el texto de lo que se habla (si el
    modo lo trae) sale GRANDE en el medio, estilo titular
    ("INSANE CLUTCH"), no chiquito abajo.
    """
    os.makedirs(out_dir, exist_ok=True)
    total = video_duration_seconds(input_path)
    if total <= 0:
        raise RuntimeError("No se pudo leer el video.")
    if total <= clip_seconds:
        starts = [0]
    else:
        # 1.22 (punto J, «más inteligencia»): el primer clip
        # de Gamer también sale del MEJOR momento según el
        # audio (find_best_start, con peso de los picos:
        # risas, gritos), igual que en Cortar y Podcast.
        # Antes Gamer agarraba el centro del video y los
        # demás repartidos, sin mirar dónde estaba lo bueno.
        last_start = total - clip_seconds
        best = find_best_start(input_path, clip_seconds)
        starts = [best]
        if clip_count > 1:
            candidatos = [last_start * i / (clip_count - 1)
                          for i in range(clip_count)]
            candidatos += [last_start * k / (clip_count * 4)
                           for k in range(clip_count * 4 + 1)]
            for s in candidatos:
                if len(starts) >= clip_count:
                    break
                if all(abs(s - x) > clip_seconds / 2
                       for x in starts):
                    starts.append(s)
            for s in candidatos:
                if len(starts) >= clip_count:
                    break
                if all(abs(s - x) > 0.01 for x in starts):
                    starts.append(s)
            starts = starts[:clip_count]

    # Texto en pantalla con la animación del modo Gamer (1.16);
    # hasta la 1.15 los clips Gamer no quemaban subtítulos.
    # Estilo TITULAR (1.17): el texto sale GRANDE en el medio,
    # como el "INSANE CLUTCH" de la foto de referencia.
    sub_name, sub_es_ass = _preparar_subs_animados(
        subtitle_file, out_dir, animacion_sub, "subs_gamer",
        estilo="titular")
    gw, gh, gcrf = _dims(True, calidad)
    # El RECUADRO de la facecam (1.16): manda el rectángulo
    # EXACTO detectado en el video (el recuadro con borde del
    # streamer). Si la app ya lo detectó, llega en cam_rect;
    # si no, en Automática se detecta aquí. Sin detección, la
    # esquina elegida (o arriba a la derecha) con su tamaño.
    rect = cam_rect
    if rect is None and cam_esquina == "auto":
        det = detectar_camara(input_path)
        if det.get("encontrada"):
            rect = det["rect"]
    if rect:
        rx, ry, rw, rh = [int(v) for v in rect]
        crop_cam = f"crop={rw}:{rh}:{rx}:{ry}"
        aspecto_cam = rh / max(1, rw)
    else:
        crop_cam = _crop_camara_seguimiento(
            input_path, starts[0], esquina=cam_esquina,
            frac=cam_frac)
        aspecto_cam = 9 / 16
        try:
            r = subprocess.run(
                [FFPROBE, "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height",
                 "-of", "csv=p=0", input_path],
                capture_output=True, text=True,
                creationflags=_sin_ventana())
            pw, ph = r.stdout.strip().split(",")
            aspecto_cam = int(ph) / max(1, int(pw))
        except Exception:
            pass
    # Layout DIVIDIDO (1.16): la cámara va ARRIBA EN GRANDE
    # a todo el ancho (o abajo, si se eligió) y el juego
    # ocupa el resto de la pantalla. Antes la cámara era un
    # cuadrito chiquito pegado sobre el juego a pantalla
    # completa — y con un recorte equivocado ni se veía.
    # Proporciones de la foto de referencia (1.17): la franja
    # de la cámara queda entre el 25% y el 30% del alto; el
    # juego se queda con todo el resto (70-75%).
    cam_h = int(gw * aspecto_cam)
    cam_h = max(int(gh * 0.25), min(int(gh * 0.30), cam_h))
    cam_h -= cam_h % 2
    game_h = gh - cam_h
    if rect:
        # Encuadre CENTRADO EN LA CARA (1.17): con el recorte
        # del recuadro tal cual, la persona salía DESCENTRADA
        # (la foto del dueño: el recorte cogía un pedazo del
        # recuadro, no a la persona). Ahora se busca la cara
        # DENTRO del recuadro (por tono de piel, sin cv2) y la
        # ventana que llena la franja se centra en ella, sin
        # estirar. Si no se ve cara, se centra el recuadro:
        # el comportamiento de siempre.
        src_w, src_h = _video_dims(input_path)
        if src_w > 0 and src_h > 0:
            cara = _detectar_cara_en_rect(input_path, rect,
                                          out_dir)
            centro = cara if cara else (rx + rw / 2,
                                        ry + rh / 2)
            vx, vy, vw, vh = _ventana_centrada(
                src_w, src_h, rect, centro,
                gw / max(1, cam_h))
            crop_cam = f"crop={vw}:{vh}:{vx}:{vy}"
    marca_w = _ancho_marca(gw, watermark_frac)
    # Seguimiento de la cara (1.22): con recuadro conocido,
    # cada clip muestrea a la persona dentro del recuadro
    # (~1 vez por segundo) y la ventana de recorte la SIGUE
    # con movimiento suavizado. Sin plan (nunca se vio a la
    # persona), el clip usa el recorte fijo centrado de la
    # 1.17: nada de lo que funcionaba cambia.
    _seg_dims = None
    _seg_aspecto = gw / max(1, cam_h)
    if rect:
        try:
            _sw, _sh = _video_dims(input_path)
            if _sw > 0 and _sh > 0:
                _seg_dims = (_sw, _sh)
        except Exception:
            _seg_dims = None

    def _hacer_uno(i, start):
        out_path = os.path.join(out_dir, f"clip_gamer_{i + 1}.mp4")
        if cam_position == "abajo":
            orden = "[game][cam]vstack=inputs=2[concam]"
        else:
            orden = "[cam][game]vstack=inputs=2[concam]"
        crop_este = crop_cam
        if rect and _seg_dims:
            plan = _plan_seguimiento_camara(
                input_path, rect, start, clip_seconds)
            if plan:
                ventanas = [
                    _ventana_centrada(
                        _seg_dims[0], _seg_dims[1], rect,
                        (cx, cy), _seg_aspecto)
                    for _t, cx, cy in plan]
                xs = [(plan[j][0], ventanas[j][0])
                      for j in range(len(plan))]
                ys = [(plan[j][0], ventanas[j][1])
                      for j in range(len(plan))]
                if len({v for _t, v in xs}) > 1 \
                        or len({v for _t, v in ys}) > 1:
                    # Con subtítulos el render va con
                    # -copyts (el tiempo del frame es el
                    # ABSOLUTO del video); sin subtítulos
                    # el -ss reinicia el tiempo a 0.
                    inicio_abs = start if sub_name else 0.0
                    crop_este = (
                        f"crop={ventanas[0][2]}:"
                        f"{ventanas[0][3]}:"
                        f"{_expr_seguimiento(xs, inicio_abs)}:"
                        f"{_expr_seguimiento(ys, inicio_abs)}")
        filter_complex = (
            f"[0:v]{crop_este},scale={gw}:{cam_h}:"
            f"force_original_aspect_ratio=increase,"
            f"crop={gw}:{cam_h},setsar=1[cam];"
            f"[0:v]scale={gw}:{game_h}:"
            f"force_original_aspect_ratio=increase,"
            f"crop={gw}:{game_h},setsar=1[game];"
            + orden
        )
        ultimo = "concam"
        if sub_name:
            filter_complex += (
                f";[concam]{_filtro_subs(sub_name, sub_es_ass)}[consub]")
            ultimo = "consub"
        if watermark_image:
            filter_complex += (
                f";[1:v]scale={marca_w}:-1,format=rgba[marca];"
                f"[{ultimo}][marca]overlay=(W-w)/2:H-h-40[out]"
            )
            inputs = ["-i", input_path, "-i", watermark_image]
        else:
            filter_complex += f";[{ultimo}]null[out]"
            inputs = ["-i", input_path]
        limite = (["-to", str(start + clip_seconds)] if sub_name
                  else ["-t", str(clip_seconds)])
        extra_ts = ["-copyts"] if sub_name else []
        cmd = [
            FFMPEG, "-y",
            "-ss", f"{start:.2f}", *extra_ts,
            *inputs,
            *limite,
            "-filter_complex", filter_complex,
            "-map", "[out]", "-map", "0:a?",
            *args_encoder(gcrf),
            "-c:a", "aac", "-b:a", "160k",
            out_path,
        ]
        _run_video(cmd, cwd=out_dir if sub_name else None)
        return out_path

    def _prog(completados, total):
        if progress:
            progress(int(completados / max(1, total) * 100))

    # Los clips del trabajo salen EN PARALELO (1.17).
    clips = _ejecutar_clips_en_paralelo(
        [lambda i=i, s=s: _hacer_uno(i, s)
         for i, s in enumerate(starts)], _prog)
    return _aplicar_patrocinio_a_clips(clips, patrocinio)


def _energia_por_segundo(frames, rate):
    """
    Energía (volumen) promedio por segundo del audio PCM de 16 bits.
    Usa numpy si está; si no, lo calcula con la librería estándar, para
    que la mejor parte funcione también en el .exe, donde numpy no
    siempre viene empaquetado. Devuelve None si no hay audio suficiente.
    """
    if rate <= 0 or len(frames) < 2 * rate:
        return None
    try:
        import numpy as np
        audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        secs = len(audio) // rate
        return [
            float((audio[i * rate:(i + 1) * rate] ** 2).mean())
            for i in range(secs)
        ]
    except ImportError:
        pass
    from array import array
    muestras = array("h")
    muestras.frombytes(frames)
    if sys.byteorder == "big":
        muestras.byteswap()
    secs = len(muestras) // rate
    if secs <= 0:
        return None
    energia = []
    for i in range(secs):
        tramo = muestras[i * rate:(i + 1) * rate]
        energia.append(sum(x * x for x in tramo) / (rate * 32768.0 ** 2))
    return energia


def find_best_start(input_path, clip_seconds):
    """
    Busca la mejor parte del video: el tramo de clip_seconds donde el
    audio tiene más energía (más bulla, risas, emoción). Devuelve el
    segundo donde empieza ese tramo. Si algo falla, devuelve el centro.
    """
    total = video_duration_seconds(input_path)
    if total <= clip_seconds:
        return 0.0
    # IA (1.23): primero manda el CEREBRO de momentos —
    # transcribe lo que se DIJO con Whisper y elige por
    # el CONTENIDO (risas, frases fuertes, emoción), no
    # solo por el ruido. La transcripción queda en caché,
    # así que repetir el video no cuesta otra vez. Si la
    # IA no está o no pudo, se sigue con el método de
    # energía de siempre, intacto.
    try:
        import ia_local
        r_ia = ia_local.mejor_inicio_ia(
            input_path, clip_seconds, duracion_total=total)
        if r_ia is not None:
            return float(r_ia[0])
    except Exception:
        pass
    tmp_wav = os.path.join(os.path.dirname(input_path), "_audio_tmp.wav")
    try:
        _run([FFMPEG, "-y", "-v", "error", "-i", input_path,
              "-vn", "-ac", "1", "-ar", "8000", tmp_wav])
        import wave
        with wave.open(tmp_wav, "rb") as w:
            frames = w.readframes(w.getnframes())
            rate = w.getframerate()
        energy = _energia_por_segundo(frames, rate)
        if energy is None:
            return (total - clip_seconds) / 2
        win = int(clip_seconds)
        if len(energy) <= win:
            return 0.0
        # Ventana de clip_seconds segundos con más energía
        # acumulada, con PESO EXTRA a los PICOS (1.21, pedido
        # del dueño: enfoque en el AUDIO y en lo llamativo):
        # las risas, los gritos y los golpes fuertes de la
        # conversación son picos cortos; un tramo de música o
        # ruido constante ya no le gana a un momento de esos.
        import bisect
        ventana = sorted(energy[:win])

        def puntaje(suma, ordenada):
            return suma + 0.75 * sum(ordenada[-3:])

        acumulado = sum(energy[:win])
        mejor_suma = puntaje(acumulado, ventana)
        mejor_inicio = 0
        for i in range(1, len(energy) - win + 1):
            sale, entra = energy[i - 1], energy[i + win - 1]
            acumulado += entra - sale
            del ventana[bisect.bisect_left(ventana, sale)]
            bisect.insort(ventana, entra)
            p = puntaje(acumulado, ventana)
            if p > mejor_suma:
                mejor_suma, mejor_inicio = p, i
        return float(mejor_inicio)
    except Exception:
        return (total - clip_seconds) / 2
    finally:
        try:
            os.remove(tmp_wav)
        except OSError:
            pass


def subtitulos_ia(input_path, out_dir):
    """Crea el .srt de un video transcribiendo lo que se
    habla con la IA local (Whisper, 1.23) y lo deja en
    out_dir/subs.srt — el mismo nombre que la app ya
    busca en la carpeta de descargas del modo. Devuelve
    la ruta o None si la IA no está o no se dijo nada.
    Son subtítulos DE VERDAD: lo que la persona dijo,
    con sus tiempos. La transcripción queda en caché."""
    try:
        import ia_local
        datos = ia_local.transcribir(input_path)
        if not datos.get("ok") or not datos.get("segmentos"):
            return None
        os.makedirs(out_dir, exist_ok=True)
        ruta = os.path.join(out_dir, "subs.srt")
        if ia_local.guardar_srt(datos["segmentos"], ruta):
            return ruta
    except Exception:
        pass
    return None


def make_styled_video(input_path, out_dir, estilo="caricatura", vertical=True,
                      calidad="maxima", watermark_image=None,
                      watermark_frac=0.20, progress=None,
                      subtitle_file=None, animacion_sub="completo",
                      encuadre="zoom"):
    """
    Convierte el video completo a un estilo dibujado, solo con FFmpeg:
    - "caricatura": colores suaves y vivos con bordes marcados.
    - "fotonovela": colores planos y fuertes, bordes más gruesos, tono
      cálido, como las fotonovelas de antes.
    Devuelve la ruta del video convertido.
    """
    os.makedirs(out_dir, exist_ok=True)
    w, h, crf = _dims(vertical, calidad)
    base = (
        f"scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h},setsar=1"
    )
    if vertical and encuadre in ("zoom", "borroso"):
        # 1.26: también en Caricatura el encuadre hace zoom
        # al que habla (el estilo se aplica sobre el cuadro
        # ya encuadrado). El «borroso» aquí equivale al zoom:
        # el efecto de dibujo ES el fondo de este modo.
        try:
            total_v = video_duration_seconds(input_path)
        except Exception:
            total_v = 0.0
        if total_v > 0:
            cadena_z = _vf_zoom_hablante(
                input_path, 0.0, total_v, w, h, t_base=0.0)
            if cadena_z:
                base = cadena_z
    if estilo == "fotonovela":
        estilo_fc = (
            "[0:v]split[a][b];"
            f"[a]{base},smartblur=lr=2.0:ls=-1.0,"
            "eq=saturation=1.9:contrast=1.25:brightness=0.03,"
            "colorbalance=rs=0.15:gs=0.03:bs=-0.12,format=gbrp[color];"
            f"[b]{base},format=gray,edgedetect=low=0.08:high=0.25,negate,format=gbrp[borde];"
            "[color][borde]blend=all_mode=multiply,format=yuv420p[estilo]"
        )
    else:  # caricatura
        estilo_fc = (
            "[0:v]split[a][b];"
            f"[a]{base},smartblur=lr=1.5:ls=-0.9,"
            "eq=saturation=1.6:contrast=1.1,format=gbrp[color];"
            f"[b]{base},format=gray,edgedetect=low=0.1:high=0.3,negate,format=gbrp[borde];"
            "[color][borde]blend=all_mode=multiply,format=yuv420p[estilo]"
        )
    # Texto en pantalla con la animación del modo (1.16): se
    # quema DESPUÉS del efecto de estilo, para que las letras se
    # lean limpias sobre la caricatura/fotonovela.
    sub_name, sub_es_ass = _preparar_subs_animados(
        subtitle_file, out_dir, animacion_sub, "subs_estilo")
    ultimo = "estilo"
    if sub_name:
        estilo_fc += f";[estilo]{_filtro_subs(sub_name, sub_es_ass)}[consub]"
        ultimo = "consub"
    if watermark_image:
        filter_complex = (
            estilo_fc + ";[1:v]scale=" + str(_ancho_marca(w, watermark_frac)) + ":-1,format=rgba[marca];"
            f"[{ultimo}][marca]overlay=(W-w)/2:H-h-40[out]"
        )
        inputs = ["-i", input_path, "-i", watermark_image]
    else:
        filter_complex = estilo_fc + f";[{ultimo}]null[out]"
        inputs = ["-i", input_path]
    out_path = os.path.join(out_dir, f"video_{estilo}.mp4")
    cmd = [
        FFMPEG, "-y",
        *inputs,
        "-filter_complex", filter_complex,
        "-map", "[out]", "-map", "0:a?",
        *args_encoder(crf),
        "-c:a", "aac", "-b:a", "160k",
        out_path,
    ]
    if progress:
        progress(50)
    _run_video(cmd, cwd=out_dir if sub_name else None)
    if progress:
        progress(100)
    return out_path


# ---------- Seguimiento de la persona y motivo del clip (1.26) --
# Queja del dueño probando la 1.24: «no le está siguiendo la
# persona en vivo para cada clip» — el recorte vertical era un
# crop FIJO al centro y la persona salía cortada si estaba a un
# lado. Ahora el recorte SIGUE a la persona (ojos YuNet con el
# SeguidorPersona de ia_local) y cada clip puede decir POR QUÉ
# salió, con señales reales medidas del propio clip.

def _trayectoria_persona(ruta, inicio, duracion, muestras=10):
    """Muestrea el tramo [inicio, inicio+duracion] siguiendo a
    la persona con los ojos de la IA local. Devuelve un dict:
    {"puntos": [(t_rel, cx_norm)], "caras_max": int,
     "caras_media": float, "movimiento": 0..1,
     "caida": bool, "ancho": W, "alto": H}
    Sin OpenCV o sin caras devuelve {"puntos": []} y el que
    llama sigue con el recorte de siempre (al centro)."""
    datos = {"puntos": [], "caras_max": 0, "caras_media": 0.0,
             "movimiento": 0.0, "caida": False,
             "ancho": 0, "alto": 0}
    try:
        import cv2
        import ia_local
        cap = cv2.VideoCapture(ruta)
        if not cap.isOpened():
            return datos
        ancho = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        alto = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        datos["ancho"], datos["alto"] = ancho, alto
        if ancho <= 0 or alto <= 0 or duracion <= 0:
            cap.release()
            return datos
        seguidor = ia_local.SeguidorPersona()
        conteos = []
        prev_gray = None
        movs = []
        centros_y = []          # (t_rel, cy_norm) para la caída
        for i in range(max(2, int(muestras))):
            t_rel = duracion * (i + 0.5) / max(2, int(muestras))
            cap.set(cv2.CAP_PROP_POS_MSEC,
                    (inicio + t_rel) * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            caras = ia_local.detectar_caras(frame)
            conteos.append(len(caras))
            centro = seguidor.paso(frame)
            if centro is not None:
                datos["puntos"].append(
                    (t_rel, centro[0] / float(ancho)))
                centros_y.append((t_rel, centro[1] / float(alto)))
            try:
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                gray = cv2.resize(gray, (160, 90))
                if prev_gray is not None:
                    dif = cv2.absdiff(gray, prev_gray)
                    movs.append(float(dif.mean()) / 255.0)
                prev_gray = gray
            except Exception:
                pass
        cap.release()
        if conteos:
            datos["caras_max"] = max(conteos)
            datos["caras_media"] = sum(conteos) / len(conteos)
        if movs:
            # La diferencia media típica de un video vivo ronda
            # 0.02-0.10; se normaliza a 0..1 con techo en 0.20.
            datos["movimiento"] = min(
                1.0, (sum(movs) / len(movs)) / 0.20)
        # Caída: el centro de la persona baja MUY rápido en la
        # imagen (cy crece hacia abajo) en poco tiempo.
        for a in range(len(centros_y)):
            for b in range(a + 1, len(centros_y)):
                dt = centros_y[b][0] - centros_y[a][0]
                if dt <= 0 or dt > 1.6:
                    continue
                if centros_y[b][1] - centros_y[a][1] >= 0.35:
                    datos["caida"] = True
        return datos
    except Exception:
        return datos


def _energia_por_tramos(ruta, inicio, duracion, paso=0.5):
    """La energía (RMS 0..~1) del audio por tramos de `paso`
    segundos dentro de [inicio, inicio+duracion]. Se usa
    para saber EN QUÉ tramos hay voz al elegir al hablante.
    [] si no se pudo medir."""
    import math
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        _run([FFMPEG, "-y", "-v", "error",
              "-ss", f"{float(inicio):.2f}", "-i", ruta,
              "-t", f"{float(duracion):.2f}", "-vn",
              "-ac", "1", "-ar", "16000", tmp])
        import wave
        wv = wave.open(tmp, "rb")
        n = wv.getnframes()
        crudos = wv.readframes(n)
        wv.close()
        import array
        muestras = array.array("h")
        muestras.frombytes(crudos)
        por_tramo = max(1, int(16000 * paso))
        salida = []
        for i in range(0, len(muestras), por_tramo):
            trozo = muestras[i:i + por_tramo]
            if not trozo:
                break
            salida.append(
                math.sqrt(sum(v * v for v in trozo)
                          / len(trozo)) / 32768.0)
        return salida
    except Exception:
        return []
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _encuadre_hablante(ruta, inicio, duracion, paso=0.5):
    """Quién habla y dónde está, tramo a tramo (1.26): los
    ojos siguen TODAS las caras y el HABLANTE de cada tramo
    se elige por la señal disponible — la cara que más se
    mueve mientras hay voz (energía del audio del tramo),
    con ventaja a la cara más grande y con HISTÉRESIS: el
    encuadre solo cambia de persona si la otra gana claro
    dos tramos seguidos (nada de saltos bruscos). Si nadie
    se mueve, manda la cara principal (la más grande).
    Devuelve {"puntos": [(t_rel, cx_norm, cy_norm)],
    "cara_h": alto típico de la cara del hablante (fracción
    del alto), "caras": cuántas personas se vieron,
    "ancho", "alto"} o None si no se vio a nadie."""
    try:
        import cv2
        import ia_local
    except Exception:
        return None
    cap = cv2.VideoCapture(ruta)
    if not cap.isOpened():
        return None
    W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    if W <= 0 or H <= 0 or duracion <= 0:
        cap.release()
        return None
    n = max(2, int(duracion / paso))
    energias = _energia_por_tramos(ruta, inicio, duracion, paso)
    e_max = max(energias) if energias else 0.0
    tracks = []
    muestras = []
    prev = {}
    for i in range(n):
        t = inicio + (i + 0.5) * paso
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
        ok, frame = cap.read()
        if not ok or frame is None:
            muestras.append({})
            continue
        caras = [c for c in ia_local.detectar_caras(frame)
                 if c[4] >= 0.6 and c[2] >= 0.04 * W
                 and c[3] >= 0.04 * H]
        actual = {}
        usados = set()
        for (x, y, cw, ch, _s) in caras:
            cx, cy = x + cw / 2.0, y + ch / 2.0
            mejor_j, mejor_d = None, 0.30 * (W + H) / 2.0
            for j, tr in enumerate(tracks):
                if j in usados:
                    continue
                d = ((tr["cx"] - cx) ** 2
                     + (tr["cy"] - cy) ** 2) ** 0.5
                if d < mejor_d:
                    mejor_j, mejor_d = j, d
            if mejor_j is None:
                tracks.append({"cx": cx, "cy": cy,
                               "w": cw, "h": ch})
                mejor_j = len(tracks) - 1
            mov = 0.0
            if mejor_j in prev:
                px, py = prev[mejor_j]
                mov = ((cx - px) ** 2 + (cy - py) ** 2) ** 0.5 \
                    / float(W)
            tracks[mejor_j].update(
                {"cx": cx, "cy": cy, "w": cw, "h": ch})
            usados.add(mejor_j)
            actual[mejor_j] = (cx, cy, cw, ch, mov)
        prev = {j: (v[0], v[1]) for j, v in actual.items()}
        muestras.append(actual)
    cap.release()
    if not tracks:
        return None
    puntos = []
    alturas = []
    hablante = None
    candidato = None
    candidato_veces = 0
    for i, actual in enumerate(muestras):
        t_rel = (i + 0.5) * paso
        e_norm = (energias[i] / e_max) if (
            e_max > 0 and i < len(energias)) else 0.0

        def _score(j):
            _cx, _cy, _cw, ch, mov = actual[j]
            return (mov * 3.0 + 0.02) * (0.4 + e_norm) \
                * (0.5 + ch / float(H))

        if actual:
            mejor_j = max(actual, key=_score)
            if hablante is None or hablante not in actual:
                hablante = mejor_j
                candidato, candidato_veces = None, 0
            elif mejor_j != hablante:
                s_new = _score(mejor_j)
                s_cur = _score(hablante) \
                    if hablante in actual else 0.0
                if s_new > s_cur * 1.4:
                    if candidato == mejor_j:
                        candidato_veces += 1
                    else:
                        candidato, candidato_veces = mejor_j, 1
                    if candidato_veces >= 2:
                        hablante = mejor_j
                        candidato, candidato_veces = None, 0
                else:
                    candidato, candidato_veces = None, 0
            else:
                candidato, candidato_veces = None, 0
        if hablante is not None and hablante in actual:
            cx, cy, _cw, ch, _m = actual[hablante]
            puntos.append((t_rel, cx / float(W), cy / float(H)))
            alturas.append(ch / float(H))
        elif puntos:
            puntos.append((t_rel, puntos[-1][1], puntos[-1][2]))
    if not puntos:
        return None
    alturas.sort()
    cara_h = alturas[len(alturas) // 2] if alturas else 0.18
    return {"puntos": puntos, "cara_h": cara_h,
            "caras": len(tracks), "ancho": W, "alto": H}


def _vf_zoom_hablante(ruta, inicio, duracion, w, h, t_base=0.0):
    """La cadena de encuadre CON ZOOM al que habla (1.26):
    recorta en la fuente una ventana con la proporción del
    destino, centrada en el hablante y con el tamaño que
    manda su cara (la persona llena el cuadro, sin franjas
    negras JAMÁS: siempre se recorta para llenar, nunca se
    acolchona). El centro se mueve por escalones cortos
    detrás del hablante (expresiones de ffmpeg por frame).
    `t_base`: el reloj que traen los frames (con -copyts,
    el tiempo original; si no, 0). None si no se vio a
    nadie: manda el relleno centrado de siempre."""
    # El muestreo se adapta al largo: en un clip corto se
    # mira cada medio segundo; en un video largo, más
    # espaciado (el encuadre cambia igual de hablante, solo
    # que con menos escalones).
    if duracion <= 30:
        paso_m = 0.5
    elif duracion <= 90:
        paso_m = 1.0
    else:
        paso_m = 2.0
    datos = _encuadre_hablante(ruta, inicio, duracion,
                               paso=paso_m)
    if not datos:
        return None
    W, H = datos["ancho"], datos["alto"]
    # La ventana: el alto lo manda la cara del hablante
    # (cara × ~4.2 = cabeza, hombros y torso), acotado a
    # entre la mitad del cuadro y el cuadro entero.
    wh = datos["cara_h"] * H * 4.2
    wh = max(0.50 * H, min(float(H), wh))
    ww = wh * (w / float(h))
    if ww > W:
        ww = float(W)
        wh = ww * (h / float(w))
    if wh > H:
        wh = float(H)
        ww = wh * (w / float(h))
    ww_i = max(16, int(round(ww)))
    wh_i = max(16, int(round(wh)))
    puntos = datos["puntos"]
    if len(puntos) > 14:
        paso_i = len(puntos) / 14.0
        puntos = [puntos[int(i * paso_i)] for i in range(14)]

    def _valores(eje, tam_fuente, tam_ventana, frac):
        vals = []
        for (_t, cx, cy) in puntos:
            c = (cx if eje == 0 else cy) * tam_fuente
            v = int(round(c - tam_ventana * frac))
            vals.append(max(0, min(int(tam_fuente - tam_ventana),
                                   v)))
        return vals

    def _expr(vals):
        if len(set(vals)) == 1:
            return str(vals[0])
        e = str(vals[-1])
        for i in range(len(puntos) - 2, -1, -1):
            tm = t_base + (puntos[i][0] + puntos[i + 1][0]) / 2.0
            e = f"if(lt(t,{tm:.2f}),{vals[i]},{e})"
        return e

    xs = _valores(0, W, ww_i, 0.5)
    ys = _valores(1, H, wh_i, 0.42)
    return (f"crop={ww_i}:{wh_i}:x='{_expr(xs)}':y='{_expr(ys)}',"
            f"scale={w}:{h},setsar=1")


_PALABRAS_TRISTE = ("triste", "llorar", "llorando", "lágrimas",
                    "lagrimas", "qué pena", "que pena", "dolor",
                    "sufriendo", "murió", "murio", "falleció",
                    "fallecio")


def analizar_motivo_clip(ruta, con_texto=True):
    """POR QUÉ salió este clip, con señales reales del propio
    archivo: los ojos (personas, movimiento, caída), los
    oídos (lo que se dijo, si se transcribe) y el puntaje de
    contenido de la IA. Devuelve un dict con "motivo" (con su
    emoji, listo para mostrar), "texto" (lo hablado, si se
    pudo oír) y las señales crudas. Nunca inventa: sin señal
    fuerte, el motivo es el tono de voz/alto volumen."""
    salida = {"motivo": "🔊 Tono de voz alto", "texto": "",
              "caras_max": 0, "caras_media": 0.0,
              "movimiento": 0.0, "caida": False, "puntaje": 0.0}
    try:
        dur = video_duration_seconds(ruta)
    except Exception:
        dur = 0.0
    if dur > 0:
        datos = _trayectoria_persona(ruta, 0.0, dur, muestras=12)
        salida["caras_max"] = datos["caras_max"]
        salida["caras_media"] = datos["caras_media"]
        salida["movimiento"] = datos["movimiento"]
        salida["caida"] = datos["caida"]
    texto = ""
    puntaje = 0.0
    if con_texto:
        try:
            import ia_local
            datos_t = ia_local.transcribir(ruta)
            if datos_t.get("ok"):
                texto = " ".join(
                    (s.get("texto") or "")
                    for s in datos_t.get("segmentos") or []
                ).strip()
                puntaje = ia_local.puntaje_texto(texto)
        except Exception:
            texto, puntaje = "", 0.0
    salida["texto"] = texto
    salida["puntaje"] = puntaje
    t = " " + texto.lower() + " "
    try:
        import ia_local
        hay_risas = any(p in t for p in ia_local._RISAS)
    except Exception:
        hay_risas = "jaja" in t
    palabras = len(texto.split())
    ritmo = palabras / dur if dur > 0 else 0.0
    if salida["caida"]:
        salida["motivo"] = "🤸 Alguien se cae"
    elif hay_risas:
        salida["motivo"] = "😂 Momento alegre"
    elif any(p in t for p in _PALABRAS_TRISTE):
        salida["motivo"] = "😢 Momento muy triste"
    elif ritmo >= 2.4 and palabras >= 12:
        salida["motivo"] = "🗣️ Discusión"
    elif puntaje >= 0.30:
        salida["motivo"] = "💥 Momento interesante"
    elif salida["caras_media"] >= 2.0 or salida["caras_max"] >= 3:
        salida["motivo"] = "👥 Más personas en escena"
    elif salida["movimiento"] >= 0.55:
        salida["motivo"] = "🏃 Más movimiento"
    return salida


def make_clips(input_path, out_dir, clip_seconds=30, clip_count=3,
               vertical=True, watermark_image=None, watermark_frac=0.20,
               progress=None,
               calidad="maxima", subtitle_file=None, patrocinio=None,
               animacion_sub="completo", seguir_persona=True,
               encuadre="zoom"):
    """
    Corta el video en clips repartidos por todo el video.
    - vertical=True  -> 1080x1920 (Reels/TikTok), recorte central a pantalla completa
    - vertical=False -> 1920x1080
    - watermark_image: ruta de una imagen sin fondo (PNG transparente) que
      sube la persona que usa el programa; se pone abajo en cada clip.
      El programa no trae ninguna marca puesta: cada quien pone la suya.
    Devuelve la lista de rutas de los clips creados.
    """
    os.makedirs(out_dir, exist_ok=True)
    total = video_duration_seconds(input_path)
    if total <= 0:
        raise RuntimeError("No se pudo leer el video.")
    if total <= clip_seconds:
        starts = [0]
        clip_count = 1
    else:
        # El primer clip sale de la mejor parte (más energía en el audio);
        # los demás se reparten por el resto del video, sin repetirse.
        last_start = total - clip_seconds
        best = find_best_start(input_path, clip_seconds)
        starts = [best]
        if clip_count > 1:
            candidatos = [last_start * i / (clip_count - 1)
                          for i in range(clip_count)]
            candidatos += [last_start * k / (clip_count * 4)
                           for k in range(clip_count * 4 + 1)]
            for s in candidatos:
                if len(starts) >= clip_count:
                    break
                if all(abs(s - x) > clip_seconds / 2 for x in starts):
                    starts.append(s)
            # Si aún faltan, se rellenan con posiciones distintas aunque
            # queden cerca (antes se repetía siempre el mismo centro).
            for s in candidatos:
                if len(starts) >= clip_count:
                    break
                if all(abs(s - x) > 0.01 for x in starts):
                    starts.append(s)
            starts = starts[:clip_count]

    w, h, crf = _dims(vertical, calidad)

    vf = (
        f"scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h},setsar=1"
    )

    # Texto en pantalla con la animación del modo (1.16): se
    # prepara el .srt tal cual ("completo") o el .ass animado
    # ("color"/"apareciendo") en la carpeta de salida y se quema
    # en cada clip con -copyts para que los tiempos cuadren con
    # el video original.
    sub_name, sub_es_ass = _preparar_subs_animados(
        subtitle_file, out_dir, animacion_sub, "subs_clips")

    def _hacer_uno(i, start):
        out_path = os.path.join(out_dir, f"clip_{i + 1}.mp4")
        # Reloj de los frames al recortar: con subtítulos el
        # render va con -copyts y los tiempos son los del
        # video original; sin ellos, empiezan en cero.
        t_base = start if sub_name else 0.0
        # Encuadre (1.26): ZOOM al que habla sobre la cadena
        # de relleno de siempre. Sin caras detectadas queda
        # el relleno centrado — en ningún camino hay franjas
        # negras: siempre se recorta para LLENAR el cuadro.
        cadena = vf
        if vertical and seguir_persona:
            cadena_zoom = _vf_zoom_hablante(
                input_path, start, clip_seconds, w, h,
                t_base=t_base)
            if cadena_zoom:
                cadena = cadena_zoom
        sub_cadena = _filtro_subs(sub_name, sub_es_ass) \
            if sub_name else ""
        extra_ts = ["-copyts"] if sub_name else []
        limite = ["-to", str(start + clip_seconds)] if sub_name \
            else ["-t", str(clip_seconds)]
        es_borroso = bool(vertical and encuadre == "borroso")
        if es_borroso:
            # FONDO BORROSO ELEGANTE (1.26): el mismo video
            # desenfocado llena la pantalla entera y el clip
            # con zoom al hablante va centrado encima (a
            # 3/4 del alto). Los subtítulos se queman sobre
            # el cuadro ya compuesto.
            fh = int(round(h * 0.75))
            cadena_fg = None
            if seguir_persona:
                cadena_fg = _vf_zoom_hablante(
                    input_path, start, clip_seconds, w, fh,
                    t_base=t_base)
            if not cadena_fg:
                cadena_fg = (
                    f"scale={w}:{fh}:"
                    f"force_original_aspect_ratio=increase,"
                    f"crop={w}:{fh},setsar=1")
            fc = (
                f"[0:v]split=2[ia][ib];"
                f"[ia]scale={w}:{h}:"
                f"force_original_aspect_ratio=increase,"
                f"crop={w}:{h},gblur=sigma=45,"
                f"eq=brightness=-0.06[bg];"
                f"[ib]{cadena_fg}[fg];"
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2")
            if sub_cadena:
                fc += f"[comp];[comp]{sub_cadena}[base]"
            else:
                fc += "[base]"
            if watermark_image:
                fc += (
                    f";[1:v]scale="
                    f"{_ancho_marca(w, watermark_frac)}:-1,"
                    f"format=rgba[marca];"
                    f"[base][marca]overlay=(W-w)/2:H-h-40[out]")
                mapa = "[out]"
            else:
                mapa = "[base]"
            cmd = [
                FFMPEG, "-y",
                "-ss", f"{start:.2f}", *extra_ts,
                "-i", input_path,
            ]
            if watermark_image:
                cmd += ["-i", watermark_image]
            cmd += [
                *limite,
                "-filter_complex", fc,
                "-map", mapa, "-map", "0:a?",
                *args_encoder(crf),
                "-c:a", "aac", "-b:a", "160k",
                out_path,
            ]
        elif watermark_image:
            # La imagen de marca de agua la sube el usuario del programa.
            vf_final = cadena + ("," + sub_cadena if sub_cadena
                                 else "")
            filter_complex = (
                f"[0:v]{vf_final}[base];"
                f"[1:v]scale={_ancho_marca(w, watermark_frac)}:-1,format=rgba[marca];"
                "[base][marca]overlay=(W-w)/2:H-h-40[out]"
            )
            cmd = [
                FFMPEG, "-y",
                "-ss", f"{start:.2f}", *extra_ts,
                "-i", input_path,
                "-i", watermark_image,
                *limite,
                "-filter_complex", filter_complex,
                "-map", "[out]", "-map", "0:a?",
                *args_encoder(crf),
                "-c:a", "aac", "-b:a", "160k",
                out_path,
            ]
        else:
            vf_final = cadena + ("," + sub_cadena if sub_cadena
                                 else "")
            cmd = [
                FFMPEG, "-y",
                "-ss", f"{start:.2f}", *extra_ts,
                "-i", input_path,
                *limite,
                "-vf", vf_final,
                *args_encoder(crf),
                "-c:a", "aac", "-b:a", "160k",
                out_path,
            ]
        _run_video(cmd, cwd=out_dir if sub_name else None)
        return out_path

    def _prog(completados, total):
        if progress:
            progress(30 + int(70 * completados / total))

    # Los clips del trabajo salen EN PARALELO (1.17).
    clips = _ejecutar_clips_en_paralelo(
        [lambda i=i, s=s: _hacer_uno(i, s)
         for i, s in enumerate(starts)], _prog)
    return _aplicar_patrocinio_a_clips(clips, patrocinio)


# ---------- Vistas previas dibujadas y ángulos de Podcast (1.11) ----------
# Las vistas previas se DIBUJAN al momento con Pillow (sin necesidad de
# tener un video descargado): un muñequito simple en el cuadrito de la
# cámara (Gamer) y los ángulos del Podcast con sus muñequitos, para que
# el usuario VEA cómo queda antes de producir, no solo letras.

ANGULOS_PODCAST = {
    "mitad": "Dos personas · mitad y mitad",
    "duo": "Dos personas · una arriba y otra abajo",
    "grupo": "Grupo · todos con el que habla en un cuadrito",
    "hablante": "El que habla grande · grupo en un cuadrito",
}


def _fuente_preview(size, bold=False):
    from PIL import ImageFont
    nombre = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    try:
        return ImageFont.truetype(nombre, size)
    except Exception:
        return ImageFont.load_default()


def _persona(d, cx, cy, r, camisa=(59, 110, 190), piel=(232, 183, 148),
             pelo=(40, 30, 25), audifonos=False, microfono=False):
    """Dibuja una personita simple y limpia (cabeza, pelo, camisa)."""
    # camisa / torso
    d.rounded_rectangle([cx - 1.25 * r, cy + 0.95 * r, cx + 1.25 * r,
                         cy + 2.6 * r], radius=int(0.5 * r), fill=camisa)
    # cuello y cabeza
    d.ellipse([cx - 0.28 * r, cy + 0.62 * r, cx + 0.28 * r, cy + 1.15 * r],
              fill=piel)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=piel)
    # pelo (media luna arriba)
    d.pieslice([cx - r, cy - r, cx + r, cy + 0.75 * r], start=180, end=360,
               fill=pelo)
    # ojos y sonrisa
    for ex in (-0.36, 0.36):
        d.ellipse([cx + ex * r - 0.09 * r, cy - 0.05 * r,
                   cx + ex * r + 0.09 * r, cy + 0.13 * r], fill=(35, 30, 28))
    d.arc([cx - 0.38 * r, cy + 0.18 * r, cx + 0.38 * r, cy + 0.62 * r],
          start=15, end=165, fill=(120, 70, 50), width=max(2, int(0.09 * r)))
    if audifonos:
        d.arc([cx - 1.12 * r, cy - 1.12 * r, cx + 1.12 * r, cy + 1.12 * r],
              start=150, end=30, fill=(25, 25, 30),
              width=max(3, int(0.22 * r)))
        for ex in (-1, 1):
            d.rounded_rectangle(
                [cx + ex * 1.05 * r - 0.18 * r, cy - 0.25 * r,
                 cx + ex * 1.05 * r + 0.18 * r, cy + 0.45 * r],
                radius=int(0.15 * r), fill=(25, 25, 30))
        # micrófono de los audífonos
        d.line([cx + 1.05 * r, cy + 0.4 * r, cx + 0.45 * r, cy + 0.95 * r],
               fill=(25, 25, 30), width=max(2, int(0.1 * r)))
        d.ellipse([cx + 0.36 * r, cy + 0.86 * r, cx + 0.56 * r,
                   cy + 1.06 * r], fill=(25, 25, 30))
    if microfono:
        # micrófono de mesa / brazo, estilo podcast
        mx = cx + 1.35 * r
        d.line([mx, cy + 2.5 * r, mx - 0.35 * r, cy + 0.9 * r],
               fill=(30, 30, 34), width=max(3, int(0.13 * r)))
        d.rounded_rectangle([mx - 0.62 * r, cy + 0.45 * r, mx - 0.08 * r,
                             cy + 1.25 * r], radius=int(0.24 * r),
                            fill=(45, 45, 52))
        for i in range(3):
            yy = cy + (0.62 + i * 0.2) * r
            d.line([mx - 0.55 * r, yy, mx - 0.15 * r, yy],
                   fill=(140, 140, 150), width=max(1, int(0.05 * r)))


def _etiqueta(d, x, y, texto, size=26, fg=(255, 255, 255),
              bg=(0, 0, 0, 150)):
    from PIL import ImageDraw
    f = _fuente_preview(size, bold=True)
    ancho = d.textlength(texto, font=f)
    d.rounded_rectangle([x - 10, y - 6, x + ancho + 10, y + size + 12],
                        radius=10, fill=bg)
    d.text((x, y), texto, font=f, fill=fg)


def _fondo_live(d, W, H):
    """Fondo de 'juego/transmisión': cielo, montañas y camino, limpio."""
    for i in range(H):
        t = i / max(1, H)
        color = (int(38 + 30 * t), int(70 + 40 * t), int(120 + 30 * t))
        d.line([(0, i), (W, i)], fill=color)
    # sol y montañas
    d.ellipse([W * 0.72, H * 0.08, W * 0.86, H * 0.08 + W * 0.14],
              fill=(245, 205, 90))
    d.polygon([(0, H * 0.55), (W * 0.3, H * 0.3), (W * 0.55, H * 0.55)],
              fill=(52, 92, 70))
    d.polygon([(W * 0.4, H * 0.55), (W * 0.72, H * 0.26), (W, H * 0.55)],
              fill=(44, 80, 62))
    # camino / suelo
    d.rectangle([0, H * 0.55, W, H], fill=(58, 66, 58))
    d.polygon([(W * 0.42, H), (W * 0.5, H * 0.55), (W * 0.58, H * 0.55),
               (W * 0.72, H)], fill=(96, 92, 84))


def make_gamer_preview_drawn(out_png, cam_position="arriba",
                             size=(540, 960)):
    """Vista previa DIBUJADA del modo Gamer (sin necesitar un video).

    El juego/transmisión grande y el cuadrito de la cámara con una
    personita con audífonos, arriba o abajo según cam_position.
    Devuelve la ruta del PNG.
    """
    from PIL import Image, ImageDraw
    W, H = size
    carpeta = os.path.dirname(out_png)
    if carpeta:
        os.makedirs(carpeta, exist_ok=True)
    img = Image.new("RGB", (W, H), (24, 30, 38))
    d = ImageDraw.Draw(img, "RGBA")
    _fondo_live(d, W, H)
    # sello EN VIVO
    d.rounded_rectangle([W - 118, 16, W - 16, 52], radius=9,
                        fill=(178, 32, 32))
    d.text((W - 102, 22), "● EN VIVO", font=_fuente_preview(19, True),
           fill=(255, 255, 255))
    # barra de chat simulada a la izquierda, como en un live
    for i, ancho in enumerate((120, 88, 104, 70)):
        y = H * 0.60 + i * 30
        d.rounded_rectangle([14, y, 14 + ancho, y + 20], radius=9,
                            fill=(0, 0, 0, 110))
    # cuadrito de la cámara con la personita
    cam_w, cam_h = 200, 200
    cam_x = (W - cam_w) // 2
    cam_y = 26 if cam_position == "arriba" else H - cam_h - 26
    d.rounded_rectangle([cam_x - 5, cam_y - 5, cam_x + cam_w + 5,
                         cam_y + cam_h + 5], radius=16,
                        fill=(245, 245, 245))
    d.rounded_rectangle([cam_x, cam_y, cam_x + cam_w, cam_y + cam_h],
                        radius=13, fill=(104, 132, 164))
    _persona(d, cam_x + cam_w / 2, cam_y + cam_h * 0.42, 44,
             camisa=(178, 52, 52), audifonos=True)
    _etiqueta(d, 18, H - 52, "Modo Gamer · cámara " +
              ("arriba" if cam_position == "arriba" else "abajo"), size=22)
    img.save(out_png)
    return out_png


_COLORES_CAMISA = [(59, 110, 190), (178, 52, 52), (46, 140, 90),
                   (150, 100, 190), (205, 140, 40)]
_PIELES = [(232, 183, 148), (168, 118, 82), (240, 200, 170),
           (120, 80, 55), (205, 155, 115)]
_PELOS = [(40, 30, 25), (15, 12, 10), (90, 60, 35), (30, 30, 30),
          (120, 90, 55)]


def _persona_i(d, cx, cy, r, i, **kw):
    _persona(d, cx, cy, r, camisa=_COLORES_CAMISA[i % 5],
             piel=_PIELES[i % 5], pelo=_PELOS[i % 5], **kw)


def _nombre_persona(d, cx, y, texto, size=22):
    """Etiqueta con el nombre de la persona, debajo de su muñequito."""
    f = _fuente_preview(size, bold=True)
    ancho = d.textlength(texto, font=f)
    d.rounded_rectangle([cx - ancho / 2 - 9, y - 3, cx + ancho / 2 + 9,
                         y + size + 7], radius=9, fill=(0, 0, 0, 165))
    d.text((cx - ancho / 2, y), texto, font=f, fill=(255, 255, 255))


def _anillo_hablando(d, box, color=(245, 197, 66), grosor=7):
    """Anillo dorado alrededor del recuadro de quien está hablando."""
    d.rounded_rectangle(box, radius=16, outline=color, width=grosor)


def _muestra_subtitulo(d, W, y, palabras=("Mira", "esto", "sí", "es"),
                       resaltada=2):
    """Muestra de subtítulo tipo podcast: una palabra resaltada."""
    f = _fuente_preview(30, bold=True)
    textos = list(palabras)
    anchos = [d.textlength(t, font=f) for t in textos]
    total = sum(anchos) + 14 * (len(textos) - 1)
    x = (W - total) / 2
    d.rounded_rectangle([x - 16, y - 8, x + total + 16, y + 48],
                        radius=12, fill=(0, 0, 0, 170))
    for i, (t, a) in enumerate(zip(textos, anchos)):
        if i == resaltada:
            d.rounded_rectangle([x - 5, y - 3, x + a + 5, y + 40],
                                radius=7, fill=(245, 197, 66))
            d.text((x, y), t, font=f, fill=(20, 16, 4))
        else:
            d.text((x, y), t, font=f, fill=(255, 255, 255))
        x += a + 14


def _muestra_marca(d, x, y):
    """Muestra de dónde va la marca de agua del usuario (abajo, centro)."""
    f = _fuente_preview(19, bold=True)
    texto = "Tu marca de agua"
    ancho = d.textlength(texto, font=f)
    d.rounded_rectangle([x - ancho / 2 - 12, y - 6, x + ancho / 2 + 12,
                         y + 31], radius=10, fill=(255, 255, 255, 90),
                        outline=(255, 255, 255, 170), width=2)
    d.text((x - ancho / 2, y), texto, font=f, fill=(255, 255, 255))


NOMBRES_PREVIEW = ["Persona 1", "Persona 2", "Persona 3", "Persona 4",
                   "Persona 5"]


def make_podcast_preview_drawn(out_png, angulo="mitad", size=None,
                               vertical=False, calidad_txt="1080"):
    """Vista previa DIBUJADA y completa de los ángulos del Podcast.

    Incluye: nombre de cada persona bajo su muñequito, anillo dorado en
    quien está hablando, muestra de subtítulo tipo podcast con una
    palabra resaltada, muestra de dónde va la marca de agua del usuario
    y la calidad/orientación reflejadas arriba. angulo: "mitad", "grupo"
    o "hablante". vertical=True dibuja en 1080x1920 (redes sociales);
    si no, en 1920x1080 (YouTube). Devuelve la ruta del PNG.

    El ángulo "duo" (1.17) se dibuja como el apilado vertical
    (una persona arriba y otra abajo) con la muestra del texto
    GRANDE en el medio, como en la foto de referencia.
    """
    from PIL import Image, ImageDraw
    if angulo == "duo":
        vertical = True
    if size is None:
        size = (1080, 1920) if vertical else (1920, 1080)
    W, H = size
    k = W / 1920.0  # escala de los dibujos según el ancho
    carpeta = os.path.dirname(out_png)
    if carpeta:
        os.makedirs(carpeta, exist_ok=True)
    img = Image.new("RGB", (W, H), (36, 32, 30))
    d = ImageDraw.Draw(img, "RGBA")

    def R(v):
        return int(v * k)

    # pared cálida de estudio y mesa
    d.rectangle([0, 0, W, H], fill=(74, 60, 52))
    d.rectangle([0, 0, W, R(170)], fill=(60, 48, 42))
    mesa_y = int(H * 0.80) if not vertical else int(H * 0.86)
    d.rectangle([0, mesa_y, W, H], fill=(52, 40, 32))
    orient_txt = ("Vertical · Redes sociales (teléfono)" if vertical
                  else "Para YouTube (horizontal)")
    _etiqueta(d, R(36), R(36),
              f"Podcast · Calidad {calidad_txt} · {orient_txt}",
              size=R(44))
    hablando = 0 if angulo in ("mitad", "duo") else 2

    if angulo == "mitad" and not vertical:
        d.rectangle([0, 0, W // 2, H], fill=(80, 64, 54))
        d.rectangle([W // 2, 0, W, H], fill=(64, 58, 66))
        d.rectangle([0, mesa_y, W, H], fill=(52, 40, 32))
        d.line([W // 2, 0, W // 2, H], fill=(230, 225, 215), width=R(7))
        _anillo_hablando(d, [R(30), R(200), W // 2 - R(30), mesa_y - R(36)])
        _persona_i(d, W * 0.25, H * 0.36, R(150), 0, microfono=True)
        _persona_i(d, W * 0.75, H * 0.36, R(150), 1, microfono=True)
        _nombre_persona(d, W * 0.25, mesa_y - R(96), NOMBRES_PREVIEW[0],
                        size=R(42))
        _nombre_persona(d, W * 0.75, mesa_y - R(96), NOMBRES_PREVIEW[1],
                        size=R(42))
    elif angulo in ("mitad", "duo"):  # vertical: una arriba y otra abajo
        d.rectangle([0, 0, W, H // 2], fill=(80, 64, 54))
        d.rectangle([0, H // 2, W, H], fill=(64, 58, 66))
        d.line([0, H // 2, W, H // 2], fill=(230, 225, 215), width=R(12))
        _anillo_hablando(d, [R(50), R(330), W - R(50), H // 2 - R(50)])
        _persona_i(d, W * 0.5, H * 0.20, R(150), 0, microfono=True)
        _nombre_persona(d, W * 0.5, H // 2 - R(150), NOMBRES_PREVIEW[0],
                        size=R(44))
        _persona_i(d, W * 0.5, H * 0.68, R(150), 1, microfono=True)
        _nombre_persona(d, W * 0.5, H - R(330), NOMBRES_PREVIEW[1],
                        size=R(44))
    elif angulo == "grupo":
        n = 5
        if vertical:
            # en vertical: dos filas (3 arriba, 2 abajo)
            pos = [(0.24, 0.30), (0.52, 0.28), (0.80, 0.30),
                   (0.36, 0.58), (0.68, 0.58)]
            rr = R(105)
        else:
            pos = [(0.13 + i * 0.185, 0.40) for i in range(n)]
            rr = R(105)
        for i, (fx, fy) in enumerate(pos):
            _persona_i(d, W * fx, H * fy, rr, i,
                       microfono=(i in (0, n - 1)))
            _nombre_persona(d, W * fx, H * fy + rr * 2.75,
                            NOMBRES_PREVIEW[i], size=R(36))
        # cuadrito con el que está hablando (Persona 3)
        bw, bh = R(470), R(330)
        bx, by = W - bw - R(36), R(150)
        d.rounded_rectangle([bx - R(9), by - R(9), bx + bw + R(9),
                             by + bh + R(9)], radius=R(24),
                            fill=(245, 245, 245))
        d.rounded_rectangle([bx, by, bx + bw, by + bh], radius=R(20),
                            fill=(104, 132, 164))
        _anillo_hablando(d, [bx - R(9), by - R(9), bx + bw + R(9),
                             by + bh + R(9)])
        _persona_i(d, bx + bw / 2, by + bh * 0.40, R(76), hablando)
        _nombre_persona(d, bx + bw / 2, by + bh + R(24),
                        NOMBRES_PREVIEW[hablando] + " · hablando",
                        size=R(36))
    else:  # hablante
        if vertical:
            cx, cy, rr = W * 0.5, H * 0.30, R(190)
        else:
            cx, cy, rr = W * 0.36, H * 0.38, R(200)
        _anillo_hablando(d, [cx - rr * 1.7, cy - rr * 1.35,
                             cx + rr * 1.7, cy + rr * 2.9])
        _persona_i(d, cx, cy, rr, hablando, microfono=True)
        _nombre_persona(d, cx, cy + rr * 2.95,
                        NOMBRES_PREVIEW[hablando] + " · hablando",
                        size=R(44))
        # cuadrito con el grupo completo
        bw, bh = (R(560), R(330)) if not vertical else (R(620), R(360))
        bx = W - bw - R(36)
        by = (H - bh - R(300)) if not vertical else (H - bh - R(430))
        d.rounded_rectangle([bx - R(9), by - R(9), bx + bw + R(9),
                             by + bh + R(9)], radius=R(24),
                            fill=(245, 245, 245))
        d.rounded_rectangle([bx, by, bx + bw, by + bh], radius=R(20),
                            fill=(90, 78, 70))
        for i in range(5):
            _persona_i(d, bx + bw * (0.14 + i * 0.18), by + bh * 0.40,
                       R(38), i)
        _nombre_persona(d, bx + bw / 2, by + bh + R(22), "El grupo",
                        size=R(34))

    if angulo == "duo":
        # El texto va GRANDE en el MEDIO, entre las dos
        # personas, como en la foto "TO GET STARTED" (1.17).
        _muestra_subtitulo(d, W, H // 2 - R(24), resaltada=2)
    else:
        _muestra_subtitulo(d, W,
                           H - (R(190) if not vertical else R(300)),
                           resaltada=2)
    _muestra_marca(d, W / 2, H - (R(95) if not vertical else R(150)))
    img.save(out_png)
    return out_png


# ---------- Cámara (facecam) de Gamer: detección y zona (1.16) --
# El dueño probó con SU video real y el programa "no identificó
# la cámara": el detector viejo miraba UN solo frame y, si
# fallaba, caía en silencio a la esquina de siempre. Ahora:
# - detectar_camara() prueba VARIOS frames (10/30/50/70% del
#   video) y puntúa las CUATRO esquinas por las caras que
#   encuentra en cada una (con cv2/Haar si está disponible).
# - Si no la encuentra, NO hay silencio: la app avisa en
#   pantalla qué pasó y el usuario puede ELEGIR la esquina y
#   el tamaño a mano; la previsualización real muestra el
#   recuadro marcado con ESA zona, y la producción usa la
#   misma zona (antes la previa marcaba una zona y el motor
#   recortaba otra).

ESQUINAS_CAMARA = {
    "sup_der": "arriba a la derecha",
    "sup_izq": "arriba a la izquierda",
    "inf_der": "abajo a la derecha",
    "inf_izq": "abajo a la izquierda",
}


def _rect_esquina(W, H, esquina, frac):
    """(x, y, w, h) de la zona de la cámara en una esquina,
    con el tamaño `frac` (fracción de cada lado)."""
    w = max(16, int(W * frac))
    h = max(16, int(H * frac))
    x = W - w if esquina.endswith("der") else 0
    y = H - h if esquina.startswith("inf") else 0
    return (x, y, w, h)


def detectar_camara(input_path, on_evento=None):
    """Busca el RECUADRO de la facecam del streamer dentro
    del video (1.16, aclaración del dueño): NO es una webcam
    del usuario ni una cara suelta en el juego — es el
    rectángulo CON BORDE PROPIO que la transmisión trae
    incrustado en una esquina, con la persona hablando
    dentro. El juego está lleno de caras falsas que confunden
    a un detector de rostros sobre el frame completo; por eso
    el BORDE del recuadro es la primera evidencia:

    - Se miran varios frames (15/40/65% del video).
    - Para cada esquina y varios tamaños/aspectos candidatos
      se mide la fuerza de los bordes INTERNOS del candidato
      (la línea de abajo y la del lado) en un mapa de bordes.
    - El puntaje de un candidato es el MÍNIMO entre frames:
      el borde de la facecam está QUIETO siempre en el mismo
      sitio; los bordes del juego se mueven y se caen.
    - 1.21 (pedido del dueño: enfoque en PERSONAS): entre los
      mejores recuadros de cada esquina, el que tenga una
      PERSONA dentro (cara o tono de piel) GANA, aunque su
      borde sea algo más débil: un logo o un fuego animado con
      marco ya no le gana a la facecam de verdad. Sin persona
      en ninguno, manda el borde de siempre.

    Devuelve {"encontrada", "esquina", "rect": (x, y, w, h)
    en píxeles del video fuente o None, "detalle"}.
    Nunca lanza error.

    1.22: on_evento(tipo, detalle) — si la app lo pasa, CADA
    salida de la búsqueda queda en el historial con su
    motivo en español (detectada, no detectada y por qué, o
    el error que la tumbó). Antes TODO fallo se tragaba en
    silencio (el except final devolvía «no detecté» sin
    decir qué pasó) y en el .exe real no había forma de
    saber si la búsqueda corrió o se cayó."""
    resultado = {
        "encontrada": False, "esquina": None, "rect": None,
        "detalle": "No detecté el recuadro de la cámara en "
                   "el video."}

    def _avisar(tipo, detalle):
        if on_evento is not None:
            try:
                on_evento(tipo, detalle)
            except Exception:
                pass

    try:
        from PIL import Image, ImageFilter, ImageStat
        total = 0.0
        try:
            total = video_duration_seconds(input_path)
        except Exception:
            pass
        momentos = [0.5]
        if total > 4:
            momentos = [total * f for f in (0.15, 0.4, 0.65)]
        import tempfile
        fd, tmp_png = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        AN = 480  # ancho de análisis
        mapas = []       # (bordes, W, H) por frame
        W = H = 0
        # 1.21 (pedido del dueño: enfoque en PERSONAS): se
        # guarda el frame del medio en color y en gris para
        # buscar a la PERSONA dentro de cada recuadro
        # candidato; un recuadro con persona manda sobre un
        # recuadro vacío con borde bonito (un logo o un fuego
        # animado con marco ya no gana a la facecam de verdad).
        frame_rgb = None
        frame_gris = None
        try:
            for idx_m, segundo in enumerate(momentos):
                _run([FFMPEG, "-y", "-v", "error",
                      "-ss", f"{segundo:.2f}", "-i", input_path,
                      "-frames:v", "1", tmp_png])
                with Image.open(tmp_png) as im:
                    frame = im.convert("L")
                    frame_color = im.convert("RGB")
                W0, H0 = frame.size
                if W0 > AN:
                    frame = frame.resize(
                        (AN, max(1, int(H0 * AN / W0))),
                        Image.LANCZOS)
                    frame_color = frame_color.resize(
                        frame.size, Image.LANCZOS)
                W, H = frame.size
                if idx_m == len(momentos) // 2:
                    frame_rgb = frame_color
                    frame_gris = frame
                mapas.append(frame.filter(ImageFilter.FIND_EDGES))
        finally:
            try:
                os.remove(tmp_png)
            except OSError:
                pass
        if not mapas or W < 60 or H < 60:
            resultado["detalle"] = (
                "No se pudieron leer imágenes del video "
                "para buscar la cámara (el video es muy "
                "corto o no se pudo abrir).")
            _avisar("camara_no_detectada",
                    resultado["detalle"])
            return resultado

        # Evidencia de borde por frame: el mapa de bordes se
        # "engorda" ±2 px (máximo con copias desplazadas) y
        # se binariza. El puntaje de una LÍNEA es su
        # CONTINUIDAD: qué fracción de la línea tiene borde
        # fuerte. Un borde de recuadro es una recta continua
        # de lado a lado (~1.0); el contorno de una cara o del
        # juego solo cruza la línea a pedazos, y encima se
        # MUEVE entre frames (el mínimo entre frames lo mata;
        # el borde del recuadro no se mueve nunca).
        from PIL import ImageChops

        def desplazar(im, dx, dy):
            return ImageChops.offset(im, dx, dy)

        def binario(mapa):
            gordo = mapa
            for dx, dy in ((2, 0), (-2, 0), (0, 2), (0, -2),
                           (1, 1), (-1, -1), (1, -1), (-1, 1)):
                gordo = ImageChops.lighter(
                    gordo, desplazar(mapa, dx, dy))
            return gordo.point(lambda v: 255 if v >= 60 else 0)

        binarios = [binario(m) for m in mapas]

        def linea_h(b, x, y, w):
            x0 = max(0, x); x1 = min(b.width, x + w)
            y = max(0, min(b.height - 1, y))
            if x1 <= x0:
                return 0.0
            return ImageStat.Stat(
                b.crop((x0, y, x1, y + 1))).mean[0] / 255

        def linea_v(b, x, y, h):
            y0 = max(0, y); y1 = min(b.height, y + h)
            x = max(0, min(b.width - 1, x))
            if y1 <= y0:
                return 0.0
            return ImageStat.Stat(
                b.crop((x, y0, x + 1, y1))).mean[0] / 255

        def puntaje(x, y, w, h, esquina):
            # Bordes INTERNOS siempre; los de afuera también
            # cuando el recuadro está separado de la esquina.
            valores = []
            for b in binarios:
                lineas = []
                if esquina.endswith("izq"):
                    lineas.append(linea_v(b, x + w, y, h))
                    if x >= 4:
                        lineas.append(linea_v(b, x, y, h))
                else:
                    lineas.append(linea_v(b, x, y, h))
                    if x + w <= b.width - 4:
                        lineas.append(linea_v(b, x + w, y, h))
                if esquina.startswith("sup"):
                    lineas.append(linea_h(b, x, y + h, w))
                    if y >= 4:
                        lineas.append(linea_h(b, x, y, w))
                else:
                    lineas.append(linea_h(b, x, y, w))
                    if y + h <= b.height - 4:
                        lineas.append(linea_h(b, x, y + h, w))
                valores.append(sum(lineas) / len(lineas))
            return min(valores) if valores else 0.0

        mejor = None  # (puntaje, esquina, x, y, w, h)
        mejor_por_esquina = {}
        for esquina in ESQUINAS_CAMARA:
            for wfrac in (0.20, 0.24, 0.28, 0.32, 0.36, 0.40,
                          0.44, 0.48):
                w = int(W * wfrac)
                for aspecto in (0.5625, 0.75, 1.0):
                    h = int(w * aspecto)
                    if h >= H * 0.95 or w >= W * 0.95:
                        continue
                    # El recuadro casi nunca está pegado al
                    # borde del frame: se prueban márgenes.
                    for margen in (0, 4, 8, 12, 16, 20):
                        x = (W - w - margen
                             if esquina.endswith("der")
                             else margen)
                        y = (H - h - margen
                             if esquina.startswith("inf")
                             else margen)
                        p = puntaje(x, y, w, h, esquina)
                        if mejor is None or p > mejor[0]:
                            mejor = (p, esquina, x, y, w, h)
                        prev = mejor_por_esquina.get(esquina)
                        if prev is None or p > prev[0]:
                            mejor_por_esquina[esquina] = (
                                p, esquina, x, y, w, h)
        if mejor is None:
            resultado["detalle"] = (
                "No apareció ningún recuadro con borde "
                "firme en las esquinas del video.")
            _avisar("camara_no_detectada",
                    resultado["detalle"])
            return resultado

        # ---- 1.21: la PERSONA manda en la elección ----
        # Antes ganaba SOLO el borde más fuerte, y un logo o
        # un fuego animado con marco le ganaba a la facecam de
        # verdad. Ahora: entre los mejores recuadros de cada
        # esquina, el que tenga una PERSONA dentro (cara por
        # cv2 si está, o la mancha de piel de _centro_cara_piel,
        # que va siempre) gana, aunque su borde sea un poco más
        # débil (mínimo 0.35). Sin persona en ninguno, manda el
        # borde de siempre (mínimo 0.55).
        errores_piel = []

        def hay_persona(cand):
            _p, _e, cx, cy, cw, ch = cand
            if frame_rgb is not None:
                try:
                    zona = frame_rgb.crop(
                        (cx, cy, cx + cw, cy + ch))
                    if _centro_cara_ia_o_piel(zona) is not None:
                        return True
                except Exception as e:
                    # 1.22: el fallo de la búsqueda de piel
                    # ya no se traga en silencio: queda
                    # anotado y se cuenta en el aviso final.
                    if not errores_piel:
                        errores_piel.append(str(e))
            if frame_gris is not None:
                try:
                    import cv2
                    casc = cv2.CascadeClassifier(
                        cv2.data.haarcascades
                        + "haarcascade_frontalface_default.xml")
                    import numpy as np
                    gris_np = np.asarray(frame_gris)
                    for (fx, fy, fw, fh) in casc.detectMultiScale(
                            gris_np, 1.1, 5, minSize=(30, 30)):
                        if cx <= fx + fw / 2 <= cx + cw \
                                and cy <= fy + fh / 2 <= cy + ch:
                            return True
                except Exception:
                    pass
            return False

        elegido = None
        for cand in sorted(mejor_por_esquina.values(),
                           key=lambda c: -c[0]):
            if cand[0] >= 0.35 and hay_persona(cand):
                elegido = cand
                break
        if elegido is not None:
            mejor = elegido
        elif mejor[0] < 0.55:
            motivo = (
                f"El borde más firme de las esquinas llegó "
                f"a {mejor[0]:.2f} (el mínimo para fiarse "
                f"es 0.55) y en ningún recuadro se vio una "
                f"persona dentro.")
            if errores_piel:
                motivo += (f" Además, la búsqueda de la "
                           f"persona por tono de piel falló: "
                           f"{errores_piel[0]}")
            resultado["detalle"] = (
                "No detecté el recuadro de la cámara: "
                + motivo)
            _avisar("camara_no_detectada", motivo)
            return resultado
        p, esquina, x, y, w, h = mejor
        # Del tamaño de análisis al tamaño real del video.
        W0 = H0 = 0
        try:
            r = subprocess.run(
                [FFPROBE, "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height",
                 "-of", "csv=p=0", input_path],
                capture_output=True, text=True,
                creationflags=_sin_ventana())
            partes = r.stdout.strip().split(",")
            W0, H0 = int(partes[0]), int(partes[1])
        except Exception:
            W0, H0 = W, H
        sx, sy = W0 / W, H0 / H
        rect = (int(x * sx), int(y * sy), int(w * sx),
                int(h * sy))
        detalle = (f"Recuadro de la cámara detectado "
                   f"{ESQUINAS_CAMARA[esquina]} (su borde se "
                   f"mantiene en varios momentos del video).")
        # Confirmación extra si hay cv2: una cara DENTRO del
        # recuadro (fuera de él no cuenta para nada).
        try:
            import cv2
            fd, tmp3 = tempfile.mkstemp(suffix=".png")
            os.close(fd)
            try:
                _run([FFMPEG, "-y", "-v", "error",
                      "-ss", f"{momentos[len(momentos) // 2]:.2f}",
                      "-i", input_path, "-frames:v", "1", tmp3])
                fr = cv2.imread(tmp3)
                if fr is not None:
                    gris = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
                    casc = cv2.CascadeClassifier(
                        cv2.data.haarcascades
                        + "haarcascade_frontalface_default.xml")
                    rx, ry, rw, rh = rect
                    for (fx, fy, fw, fh) in casc.detectMultiScale(
                            gris, 1.1, 5, minSize=(40, 40)):
                        if rx <= fx + fw / 2 <= rx + rw \
                                and ry <= fy + fh / 2 <= ry + rh:
                            detalle = (
                                f"Recuadro de la cámara "
                                f"detectado "
                                f"{ESQUINAS_CAMARA[esquina]}, "
                                f"con la persona dentro.")
                            break
            finally:
                try:
                    os.remove(tmp3)
                except OSError:
                    pass
        except Exception:
            pass
        resultado.update({"encontrada": True,
                          "esquina": esquina, "rect": rect,
                          "detalle": detalle})
        _avisar("camara_detectada",
                f"{detalle} Borde: {p:.2f}; recuadro: "
                f"{rect}.")
        return resultado
    except Exception as e:
        # 1.22: el error ya NO se traga en silencio: queda
        # en el detalle (en español) y en el historial.
        resultado["detalle"] = (
            f"La búsqueda de la cámara falló: {e}")
        _avisar("camara_error",
                f"La búsqueda de la cámara falló: {e}")
        return resultado


def _centro_cara_piel(img):
    """Busca la cara en una imagen PIL (el recuadro de la
    facecam ya recortado) por el TONO DE PIEL en YCbCr, sin
    necesitar cv2 (que ni siquiera va dentro del .exe).
    Devuelve (cx, cy) en píxiles de la imagen recibida, o
    None si no se ve piel suficiente para fiarse.

    Método: rejilla de celdas; una celda es "de piel" si la
    mayoría de sus píxeles caen en el rango de piel; se toma
    la componente conexa más grande (la cara, no una mano
    suelta) y su centroide ponderado."""
    from collections import deque
    w, h = img.size
    if w < 16 or h < 16:
        return None
    esc = min(1.0, 256 / max(w, h))
    if esc < 1.0:
        img = img.resize((max(16, int(w * esc)),
                          max(16, int(h * esc))))
    W, H = img.size
    datos = img.convert("YCbCr").load()
    cw = ch = 8
    nx, ny = (W + cw - 1) // cw, (H + ch - 1) // ch
    piel = [[False] * nx for _ in range(ny)]
    conteo = [[0] * nx for _ in range(ny)]
    total_piel = 0
    for gy in range(ny):
        for gx in range(nx):
            n = 0
            tot = 0
            for y in range(gy * ch, min(H, (gy + 1) * ch)):
                for x in range(gx * cw, min(W, (gx + 1) * cw)):
                    tot += 1
                    _, cb, cr = datos[x, y]
                    if 77 <= cb <= 127 and 133 <= cr <= 173:
                        n += 1
            conteo[gy][gx] = n
            if tot and n * 2 >= tot:
                piel[gy][gx] = True
                total_piel += n
    if total_piel < 0.01 * W * H:
        return None
    visitado = [[False] * nx for _ in range(ny)]
    mejor = None
    for gy in range(ny):
        for gx in range(nx):
            if not piel[gy][gx] or visitado[gy][gx]:
                continue
            q = deque([(gx, gy)])
            visitado[gy][gx] = True
            celdas = []
            while q:
                x0, y0 = q.popleft()
                celdas.append((x0, y0))
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    x1, y1 = x0 + dx, y0 + dy
                    if 0 <= x1 < nx and 0 <= y1 < ny \
                            and piel[y1][x1] \
                            and not visitado[y1][x1]:
                        visitado[y1][x1] = True
                        q.append((x1, y1))
            peso = sum(conteo[y][x] for x, y in celdas)
            if mejor is None or peso > mejor[0]:
                mejor = (peso, celdas)
    if not mejor:
        return None
    sx = sy = sw = 0.0
    for gx, gy in mejor[1]:
        n = conteo[gy][gx]
        sx += n * (gx * cw + cw / 2)
        sy += n * (gy * ch + ch / 2)
        sw += n
    if sw == 0:
        return None
    return (sx / sw / esc, sy / sw / esc)


def _centro_cara_ia_o_piel(zona):
    """(cx, cy) de la cara en la zona (imagen PIL): PRIMERO
    la IA de verdad (YuNet, 1.23 — reconoce la cara y da
    su centro exacto); si la IA no está instalada o no ve
    una cara clara, el tono de piel de siempre (1.16).
    Nunca lanza error."""
    try:
        import ia_local
        c = ia_local.centro_cara_en_zona(zona)
        if c is not None:
            return c
    except Exception:
        pass
    return _centro_cara_piel(zona)


def _detectar_cara_en_rect(input_path, rect, carpeta_tmp):
    """(cx, cy) de la cara DENTRO del recuadro de la facecam,
    en coordenadas del video completo; None si no se ve una
    cara. Prueba un par de momentos del video."""
    rx, ry, rw, rh = [int(v) for v in rect]
    if rw < 16 or rh < 16:
        return None
    from PIL import Image
    try:
        total = video_duration_seconds(input_path)
    except Exception:
        total = 0
    momentos = [1.0]
    if total > 4:
        momentos.append(total * 0.4)
    tmp = os.path.join(carpeta_tmp, "_cara_rect.png")
    for seg in momentos:
        try:
            extraer_frame(input_path, tmp, segundo=seg)
            with Image.open(tmp) as im:
                zona = im.convert("RGB").crop(
                    (rx, ry, rx + rw, ry + rh))
            centro = _centro_cara_ia_o_piel(zona)
        except Exception:
            centro = None
        if centro:
            return (rx + centro[0], ry + centro[1])
    return None


def _ventana_centrada(src_w, src_h, rect, centro, aspecto):
    """Ventana de recorte (x, y, w, h) con el ASPECTO destino
    (el de la franja de la cámara), CENTRADA en `centro` (la
    cara), partiendo del tamaño del recuadro y sin salirse
    del video fuente. Si el centro es el del recuadro, la
    ventana es el recuadro ajustado al aspecto: el
    comportamiento de siempre."""
    rx, ry, rw, rh = [int(v) for v in rect]
    w = rw
    h = int(round(w / aspecto)) if aspecto > 0 else rh
    if h > rh:
        h = rh
        w = int(round(h * aspecto))
    w = max(16, min(w, src_w))
    h = max(16, min(h, src_h))
    cx, cy = centro
    x = int(round(cx - w / 2))
    y = int(round(cy - h / 2))
    x = max(0, min(src_w - w, x))
    y = max(0, min(src_h - h, y))
    w -= w % 2
    h -= h % 2
    return (x, y, w, h)


def _centro_cara_en_rect_en(input_path, rect, segundo,
                            carpeta_tmp):
    """(cx, cy) de la persona DENTRO del recuadro en el
    frame del segundo pedido (tono de piel, sin cv2: el
    camino que corre en el .exe); None si no se ve.
    Como _detectar_cara_en_rect pero en UN segundo dado:
    es el muestreo del seguimiento (1.22)."""
    rx, ry, rw, rh = [int(v) for v in rect]
    if rw < 16 or rh < 16:
        return None
    from PIL import Image
    tmp = os.path.join(
        carpeta_tmp,
        f"_cara_track_{os.getpid()}_"
        f"{threading.get_ident()}_{segundo:.2f}.png")
    try:
        extraer_frame(input_path, tmp, segundo=segundo)
        with Image.open(tmp) as im:
            zona = im.convert("RGB").crop(
                (rx, ry, rx + rw, ry + rh))
        centro = _centro_cara_ia_o_piel(zona)
    except Exception:
        return None
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    if centro:
        return (rx + centro[0], ry + centro[1])
    return None


def _plan_seguimiento_camara(input_path, rect, inicio,
                             duracion, paso=1.0):
    """Plan de SEGUIMIENTO de la facecam para un clip
    (1.22, pedido del dueño: «no me sigue la persona, no
    me sigue la cara»): muestrea el centro de la persona
    dentro del recuadro cada ~`paso` segundos y devuelve
    la trayectoria SUAVIZADA [(t_rel, cx, cy), ...]:

    - si en un muestreo no se ve a la persona, se MANTIENE
      la última posición conocida (nunca salta a ciegas);
    - el suavizado es media de la ventana (anterior,
      actual, siguiente) y un SALTO MÁXIMO por paso (30%
      del lado menor del recuadro): la ventana se desliza
      detrás de la persona, sin brincos bruscos;
    - si NUNCA se ve a la persona, devuelve [] y el clip
      usa el recorte fijo centrado de siempre (1.17).
    Nunca lanza error."""
    try:
        rx, ry, rw, rh = [int(v) for v in rect]
        if rw < 16 or rh < 16 or duracion <= 0:
            return []
        import tempfile
        carpeta_tmp = tempfile.mkdtemp(prefix="chipeo_track_")
        try:
            n = max(1, int(duracion // paso))
            crudos = []
            ultimo = None
            for k in range(n + 1):
                t_rel = min(duracion, k * paso)
                c = _centro_cara_en_rect_en(
                    input_path, rect,
                    inicio + max(0.0, t_rel - 0.05),
                    carpeta_tmp)
                if c is not None:
                    ultimo = c
                crudos.append((t_rel, ultimo))
        finally:
            try:
                import shutil
                shutil.rmtree(carpeta_tmp, ignore_errors=True)
            except Exception:
                pass
        if ultimo is None:
            return []
        # Antes del primer avistamiento manda el centro
        # del recuadro (el encuadre de siempre).
        centro_rect = (rx + rw / 2, ry + rh / 2)
        serie = [(t, c if c is not None else centro_rect)
                 for t, c in crudos]
        # Suavizado: media de la ventana de 3 + salto
        # máximo por paso.
        salto_max = max(8.0, 0.30 * min(rw, rh))
        suaves = []
        for i, (t, _c) in enumerate(serie):
            grupo = [serie[j][1]
                     for j in (i - 1, i, i + 1)
                     if 0 <= j < len(serie)]
            mx = sum(g[0] for g in grupo) / len(grupo)
            my = sum(g[1] for g in grupo) / len(grupo)
            if suaves:
                px, py = suaves[-1][1], suaves[-1][2]
                mx = max(px - salto_max,
                         min(px + salto_max, mx))
                my = max(py - salto_max,
                         min(py + salto_max, my))
            suaves.append((t, mx, my))
        return suaves
    except Exception:
        return []


def _expr_seguimiento(valores, inicio_abs):
    """Expresión de ffmpeg para un eje (x o y) del crop
    con seguimiento: paso constante por tramos de ~1 s
    según el plan suavizado. `valores` es [(t_rel, v)...]
    y la expresión usa el tiempo ABSOLUTO del frame
    (t - inicio_abs), así vale igual con -copyts
    (subtítulos) que sin él. Las comas van escapadas:
    dentro de -filter_complex una coma sin escapar
    cortaría la cadena de filtros."""
    if not valores:
        return "0"
    expr = f"{valores[-1][1]:.0f}"
    for j in range(len(valores) - 2, -1, -1):
        expr = (f"if(lt(t-{inicio_abs:.2f}\\,"
                f"{valores[j + 1][0]:.2f})"
                f"\\,{valores[j][1]:.0f}\\,{expr})")
    return expr


def _crop_camara_seguimiento(input_path, segundo=0.0,
                             esquina="auto", frac=0.33):
    """Expresión de crop para el cuadrito de la cámara.

    - esquina elegida a mano (sup_der/sup_izq/inf_der/inf_izq):
      se recorta ESA esquina con el tamaño frac, sin adivinar.
    - "auto": con cv2 se busca la cara en el frame y el
      recorte se centra en ella (seguimiento); si no hay cv2
      o no hay cara, se usa la esquina de arriba a la derecha
      con el tamaño frac (la app avisa de esto en pantalla).
    Nunca lanza error.
    """
    if esquina in ESQUINAS_CAMARA:
        w = f"iw*{frac:.3f}"
        h = f"ih*{frac:.3f}"
        x = f"iw-{w}" if esquina.endswith("der") else "0"
        y = f"ih-{h}" if esquina.startswith("inf") else "0"
        return f"crop={w}:{h}:{x}:{y}"
    defecto = f"crop=iw*{frac:.3f}:ih*{frac:.3f}:iw-iw*{frac:.3f}:0"
    try:
        import cv2
    except Exception:
        return defecto
    tmp_png = None
    try:
        import tempfile
        fd, tmp_png = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        _run([FFMPEG, "-y", "-v", "error", "-ss", f"{segundo:.2f}",
              "-i", input_path, "-frames:v", "1", tmp_png])
        frame = cv2.imread(tmp_png)
        if frame is None:
            return defecto
        alto, ancho = frame.shape[:2]
        gris = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        cascada = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        caras = cascada.detectMultiScale(gris, 1.1, 5,
                                         minSize=(40, 40))
        if len(caras) == 0:
            return defecto
        # La cara más grande de la mitad de arriba (la de la cámara).
        caras = [c for c in caras if c[1] < alto * 0.6] or list(caras)
        x, y, w, h = max(caras, key=lambda c: c[2] * c[3])
        lado = int(max(w * 2.4, ancho / 4))
        lado = min(lado, ancho, alto)
        cx, cy = x + w / 2, y + h / 2
        nx = int(min(max(cx - lado / 2, 0), ancho - lado))
        ny = int(min(max(cy - lado / 2, 0), alto - lado))
        return f"crop={lado}:{lado}:{nx}:{ny}"
    except Exception:
        return defecto
    finally:
        if tmp_png:
            try:
                os.remove(tmp_png)
            except OSError:
                pass


# Niveles de calidad del Podcast: la MISMA calidad vale para las dos
# orientaciones; solo cambia el lado largo/corto según la orientación.
NIVELES_CALIDAD = {
    "720": (720, 1280, 20),
    "1080": (1080, 1920, 18),
    "2k": (1440, 2560, 16),
    "4k": (2160, 3840, 14),
    # Nombres del selector general del programa:
    "maxima": (1080, 1920, 18),
    "alta": (720, 1280, 20),
    "media": (540, 960, 23),
}


def dims_podcast(calidad="1080", vertical=False):
    """Tamaño de salida (ancho, alto, crf) según calidad y orientación.

    (1080, vertical) -> 1080x1920 · (1080, horizontal) -> 1920x1080 ·
    (720, horizontal) -> 1280x720 · (720, vertical) -> 720x1280, etc.
    """
    w_v, h_v, crf = NIVELES_CALIDAD.get(str(calidad).lower(),
                                        NIVELES_CALIDAD["1080"])
    return (w_v, h_v, crf) if vertical else (h_v, w_v, crf)


def _srt_cues(ruta):
    """Cues de un .srt: [(inicio_s, fin_s, texto), ...];
    [] si no hay archivo o no se puede leer."""
    cues = []
    try:
        with open(ruta, encoding="utf-8", errors="ignore") as f:
            crudo = f.read()
    except Exception:
        return cues

    def _t(s):
        h, m, resto = s.replace(",", ".").split(":")
        return int(h) * 3600 + int(m) * 60 + float(resto)

    for bloque in re.split(r"\n\s*\n", crudo):
        lineas = [l.strip() for l in bloque.splitlines() if l.strip()]
        for i, l in enumerate(lineas):
            if "-->" in l:
                try:
                    a, b = l.split("-->")
                    ini = _t(a.strip().split()[-1])
                    fin = _t(b.strip().split()[0])
                except Exception:
                    continue
                cues.append((ini, fin,
                             " ".join(lineas[i + 1:])))
                break
    return cues


def _palabras_en_tramo(cues, start, dur):
    """Palabras que se DICEN dentro de [start, start+dur]
    según los subtítulos: el portero anti-intros (1.24)."""
    n = 0
    for ini, fin, texto in cues:
        if fin >= start and ini <= start + dur:
            n += len(texto.split())
    return n


def _detector_caras_disponible():
    """True si la IA de caras (YuNet) está usable aquí."""
    try:
        import ia_local
        return ia_local._obtener_detector() is not None
    except Exception:
        return False


def _caras_en_segundo(input_path, segundo, carpeta_tmp):
    """Caras detectadas en el frame de ese segundo:
    [(cx, cy, ancho, alto, score), ...] en píxeles del
    frame; None si la IA de caras no está disponible
    (sin información, no es lo mismo que «no hay caras»)."""
    if not _detector_caras_disponible():
        return None
    try:
        import ia_local
        tmp = os.path.join(
            carpeta_tmp,
            f"_caras_{os.getpid()}_{threading.get_ident()}"
            f"_{segundo:.2f}.png")
        extraer_frame(input_path, tmp, segundo=max(0.0, segundo))
        return ia_local.detectar_caras_en_imagen(tmp)
    except Exception:
        return []
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass


def _tramo_es_hablando(input_path, start, dur, cues,
                       carpeta_tmp):
    """¿En este tramo hay PERSONAS HABLANDO? (1.24, punto
    D: nada de clips de intros, logos ni pantallas sueltas).

    - Si hay subtítulos/transcripción: manda la PALABRA —
      el tramo debe tener al menos 4 palabras dichas.
    - Si no hay subtítulos pero la IA de caras está: el
      tramo debe mostrar al menos una cara en el muestreo.
    - Si no hay ninguna de las dos informaciones: se
      acepta (no se puede saber; manda la energía)."""
    if cues:
        return _palabras_en_tramo(cues, start, dur) >= 4
    if _detector_caras_disponible():
        for frac in (0.3, 0.7):
            caras = _caras_en_segundo(
                input_path, start + dur * frac, carpeta_tmp)
            if caras:
                return True
        return False
    return True


def _dos_caras_distintas(input_path, segundos, carpeta_tmp):
    """Busca DOS personas DISTINTAS en los frames de los
    segundos dados (1.24, punto E: arriba y abajo no puede
    salir la misma persona repetida).

    Devuelve:
    - ("dos", cara_izq, cara_der): dos caras con centros
      separados por al menos el 18 % del ancho del frame,
      ordenadas de izquierda a derecha;
    - ("una", cara): solo se ve una persona;
    - None: sin información (la IA no está o no vio caras).
    Cada cara es (cx, cy, ancho, alto, score)."""
    if not _detector_caras_disponible():
        return None
    vw, _vh = _video_dims(input_path)
    if vw <= 0:
        return None
    mejor_una = None
    for segundo in segundos:
        caras = [c for c in
                 (_caras_en_segundo(input_path, segundo,
                                     carpeta_tmp) or [])
                 if c[4] >= 0.6]
        if not caras:
            continue
        caras.sort(key=lambda c: c[0])
        if mejor_una is None:
            mejor_una = caras[0]
        # El par con MAYOR separación horizontal manda: son
        # dos personas distintas de verdad, no la misma cara
        # detectada dos veces en la misma zona.
        for i in range(len(caras)):
            for j in range(i + 1, len(caras)):
                if caras[j][0] - caras[i][0] >= 0.18 * vw:
                    return ("dos", caras[i], caras[j])
    if mejor_una is not None:
        return ("una", mejor_una)
    return None


def _crop_zona_cara(cara, vw, vh):
    """Expresión crop de la MITAD del frame centrada en la
    cara dada (la persona queda en el medio de su mitad,
    no en un pedazo ciego del frame)."""
    cropw = max(16, vw // 2)
    x = int(round(cara[0] - cropw / 2))
    x = max(0, min(vw - cropw, x))
    return f"crop={cropw}:{vh}:{x}:0"


def _tiene_audio(ruta):
    """True si el archivo tiene al menos una pista de
    audio (ffprobe). Ante cualquier duda, False."""
    try:
        out = subprocess.run(
            [FFPROBE, "-v", "error", "-select_streams", "a",
             "-show_entries", "stream=index", "-of", "csv=p=0",
             ruta], capture_output=True, text=True,
            creationflags=_sin_ventana())
        return bool(out.stdout.strip())
    except Exception:
        return False


def make_podcast_clips(input_path, out_dir, clip_seconds=30, clip_count=3,
                       angulo="mitad", watermark_image=None,
                       watermark_frac=0.20, progress=None,
                       calidad="maxima", subtitle_file=None,
                       vertical=False, patrocinio=None,
                       animacion_sub="completo",
                       duo_arriba="izquierda"):
    """Modo Podcast con ÁNGULO elegible y orientación elegible.

    La orientación manda: vertical=True sale en vertical (redes
    sociales, teléfono) y vertical=False en horizontal (YouTube), con
    la misma calidad elegida en las dos (ver dims_podcast).
    Con una sola fuente de video, el ángulo se compone con recortes del
    mismo video:
    - "mitad": en horizontal, mitad izquierda y mitad derecha lado a
      lado; en vertical, mitad de arriba y mitad de abajo, una sobre
      otra (como dos personas frente a frente).
    - "duo" (1.17): DOS PERSONAS, una ARRIBA y otra ABAJO, como la
      foto de referencia del dueño ("TO GET STARTED"). El clip sale
      SIEMPRE en vertical, partido en dos mitades horizontales: se
      recorta la ZONA de cada persona del frame (la mitad izquierda
      y la mitad derecha, donde suele estar cada quien) y cada zona
      llena su mitad sin estirarse (escala llenando + recorte). El
      usuario elige qué zona va arriba con `duo_arriba`
      ("izquierda" o "derecha"). El texto de lo que se habla sale
      GRANDE EN EL MEDIO, entre las dos personas, con la palabra
      que se está diciendo resaltada.
    - "grupo": el video completo de fondo y un recuadro con un
      acercamiento (recorte de la cámara, con seguimiento de rostro si
      cv2 está disponible).
    - "hablante": el acercamiento grande a pantalla completa y el video
      completo en un recuadro en la esquina.
    Devuelve la lista de rutas de los clips creados.
    """
    if angulo not in ANGULOS_PODCAST:
        angulo = "mitad"
    os.makedirs(out_dir, exist_ok=True)
    total = video_duration_seconds(input_path)
    if total <= 0:
        raise RuntimeError("No se pudo leer el video.")
    if total <= clip_seconds:
        starts = [0]
    else:
        last_start = total - clip_seconds
        best = find_best_start(input_path, clip_seconds)
        candidatos = [last_start * i / (clip_count - 1) if clip_count > 1
                      else last_start / 2 for i in range(max(1, clip_count))]
        # 1.24 (punto D): los clips de Podcast son DE LAS
        # PERSONAS HABLANDO. La energía sola elegía hasta
        # la INTRO animada del video (fuego, música, logo)
        # y el clip salía inútil. Ahora cada candidato pasa
        # el portero _tramo_es_hablando: con subtítulos
        # manda la palabra dicha en el tramo; sin ellos,
        # que se vea al menos una cara. La piscina de
        # candidatos es el mejor momento + el reparto de
        # siempre + un barrido del video, en ese orden.
        import tempfile
        cues = _srt_cues(subtitle_file) if subtitle_file else []
        piscina = []
        for s in [best] + candidatos + [
                last_start * k / 12 for k in range(13)]:
            s = max(0.0, min(last_start, float(s)))
            if all(abs(s - x) > 0.01 for x in piscina):
                piscina.append(s)
        carpeta_tmp = tempfile.mkdtemp(prefix="chipeo_pod_")
        try:
            hablando, resto = [], []
            for s in piscina:
                if len(hablando) >= clip_count:
                    break
                if _tramo_es_hablando(input_path, s,
                                      clip_seconds, cues,
                                      carpeta_tmp):
                    hablando.append(s)
                else:
                    resto.append(s)
        finally:
            try:
                import shutil
                shutil.rmtree(carpeta_tmp, ignore_errors=True)
            except Exception:
                pass
        starts = []
        for s in hablando + resto:
            if len(starts) >= clip_count:
                break
            if all(abs(s - x) > clip_seconds / 2 for x in starts):
                starts.append(s)
        for s in hablando + resto:
            if len(starts) >= clip_count:
                break
            if all(abs(s - x) > 0.01 for x in starts):
                starts.append(s)
        if not starts:
            starts = [best]
        starts = starts[:clip_count]

    # El ángulo "duo" sale SIEMPRE en vertical (así lo dictó el
    # dueño: una persona arriba y otra abajo); los demás ángulos
    # respetan la orientación elegida.
    w, h, crf = dims_podcast(calidad,
                             True if angulo == "duo" else vertical)
    crop_cam = _crop_camara_seguimiento(input_path, starts[0])
    # 1.24 (punto E): las PERSONAS del dúo y de la mitad
    # horizontal se buscan con la IA de caras ANTES de
    # recortar: dos caras DISTINTAS verificadas (nada de
    # la misma persona repetida arriba y abajo por
    # recortar mitades ciegas). Sin IA o sin caras, se
    # recorta como siempre.
    zonas = None
    if angulo in ("duo", "mitad"):
        import tempfile as _tf
        _tmpz = _tf.mkdtemp(prefix="chipeo_duo_")
        try:
            zonas = _dos_caras_distintas(
                input_path,
                [starts[0] + clip_seconds / 2,
                 starts[0] + 1.0,
                 starts[0] + max(0.0, clip_seconds - 1.0)],
                _tmpz)
        finally:
            try:
                import shutil as _sh
                _sh.rmtree(_tmpz, ignore_errors=True)
            except Exception:
                pass
    inset_w = w // 3 if vertical else w // 4
    inset_h = inset_w * 9 // 16 if not vertical else inset_w * 16 // 9
    inset_h = min(inset_h, h // 3)

    if angulo == "duo":
        # Texto GRANDE en el MEDIO con la palabra resaltada,
        # estilo la foto "TO GET STARTED" (1.17).
        sub_name, sub_es_ass = _preparar_subs_animados(
            subtitle_file, out_dir, animacion_sub, "subs_podcast",
            estilo="centro", resaltar_si_completo=True)
    else:
        sub_name, sub_es_ass = _preparar_subs_animados(
            subtitle_file, out_dir, animacion_sub, "subs_podcast")

    def _hacer_uno(i, start):
        out_path = os.path.join(out_dir, f"clip_podcast_{i + 1}.mp4")
        if angulo == "duo":
            # Cada persona en su ZONA del frame, recortada y
            # llenando su mitad del clip vertical sin
            # estirarse; el orden (quién va arriba) lo elige
            # el usuario con duo_arriba. 1.24 (punto E): si
            # la IA vio DOS personas distintas, cada recorte
            # se CENTRA en su persona; si solo vio UNA, ella
            # va arriba y abajo va el plano general (nunca
            # la misma persona dos veces).
            mitad_h = (h // 2) - ((h // 2) % 2)
            vw2, vh2 = _video_dims(input_path)
            una_sola = bool(zonas and zonas[0] == "una"
                            and vw2 > 0)
            if zonas and zonas[0] == "dos" and vw2 > 0:
                fc = (
                    f"[0:v]{_crop_zona_cara(zonas[1], vw2, vh2)},"
                    f"scale={w}:{mitad_h}:"
                    f"force_original_aspect_ratio=increase,"
                    f"crop={w}:{mitad_h},setsar=1[izq];"
                    f"[0:v]{_crop_zona_cara(zonas[2], vw2, vh2)},"
                    f"scale={w}:{mitad_h}:"
                    f"force_original_aspect_ratio=increase,"
                    f"crop={w}:{mitad_h},setsar=1[der];"
                )
            elif una_sola:
                fc = (
                    f"[0:v]{_crop_zona_cara(zonas[1], vw2, vh2)},"
                    f"scale={w}:{mitad_h}:"
                    f"force_original_aspect_ratio=increase,"
                    f"crop={w}:{mitad_h},setsar=1[izq];"
                    f"[0:v]scale={w}:{mitad_h}:"
                    f"force_original_aspect_ratio=increase,"
                    f"crop={w}:{mitad_h},setsar=1[der];"
                )
            else:
                fc = (
                    f"[0:v]crop=iw/2:ih:0:0,scale={w}:{mitad_h}:"
                    f"force_original_aspect_ratio=increase,"
                    f"crop={w}:{mitad_h},setsar=1[izq];"
                    f"[0:v]crop=iw/2:ih:iw/2:0,scale={w}:{mitad_h}:"
                    f"force_original_aspect_ratio=increase,"
                    f"crop={w}:{mitad_h},setsar=1[der];"
                )
            if duo_arriba == "derecha" and not una_sola:
                fc += "[der][izq]vstack=inputs=2[comp]"
            else:
                fc += "[izq][der]vstack=inputs=2[comp]"
        elif angulo == "mitad" and not vertical:
            vw2, vh2 = _video_dims(input_path)
            if zonas and zonas[0] == "dos" and vw2 > 0:
                rec_i = _crop_zona_cara(zonas[1], vw2, vh2)
                rec_d = _crop_zona_cara(zonas[2], vw2, vh2)
            else:
                rec_i, rec_d = "crop=iw/2:ih:0:0", \
                    "crop=iw/2:ih:iw/2:0"
            fc = (
                f"[0:v]{rec_i},scale={w // 2}:{h}:"
                f"force_original_aspect_ratio=increase,crop={w // 2}:{h},"
                f"setsar=1[izq];"
                f"[0:v]{rec_d},scale={w // 2}:{h}:"
                f"force_original_aspect_ratio=increase,crop={w // 2}:{h},"
                f"setsar=1[der];[izq][der]hstack=inputs=2[comp]"
            )
        elif angulo == "mitad":  # vertical: arriba y abajo
            fc = (
                f"[0:v]crop=iw:ih/2:0:0,scale={w}:{h // 2}:"
                f"force_original_aspect_ratio=increase,crop={w}:{h // 2},"
                f"setsar=1[sup];"
                f"[0:v]crop=iw:ih/2:0:ih/2,scale={w}:{h // 2}:"
                f"force_original_aspect_ratio=increase,crop={w}:{h // 2},"
                f"setsar=1[inf];[sup][inf]vstack=inputs=2[comp]"
            )
        elif angulo == "grupo":
            fc = (
                f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
                f"crop={w}:{h},setsar=1[base];"
                f"[0:v]{crop_cam},scale={inset_w}:{inset_h},setsar=1[cam];"
                f"[base][cam]overlay=W-w-24:24[comp]"
            )
        else:  # hablante
            fc = (
                f"[0:v]{crop_cam},scale={w}:{h}:"
                f"force_original_aspect_ratio=increase,crop={w}:{h},"
                f"setsar=1[base];"
                f"[0:v]scale={inset_w}:{inset_h}:"
                f"force_original_aspect_ratio=increase,"
                f"crop={inset_w}:{inset_h},setsar=1[grupo];"
                f"[base][grupo]overlay=W-w-24:H-h-24[comp]"
            )
        ultimo = "comp"
        if sub_name:
            fc += f";[comp]{_filtro_subs(sub_name, sub_es_ass)}[consub]"
            ultimo = "consub"
        inputs = ["-i", input_path]
        if watermark_image:
            marca_w = _ancho_marca(w, watermark_frac)
            fc += (f";[1:v]scale={marca_w}:-1,format=rgba[marca];"
                   f"[{ultimo}][marca]overlay=(W-w)/2:H-h-40[out]")
            inputs += ["-i", watermark_image]
        else:
            fc += f";[{ultimo}]null[out]"
        limite = (["-to", str(start + clip_seconds)] if sub_name
                  else ["-t", str(clip_seconds)])
        extra_ts = ["-copyts"] if sub_name else []
        cmd = [
            FFMPEG, "-y",
            "-ss", f"{start:.2f}", *extra_ts,
            *inputs,
            *limite,
            "-filter_complex", fc,
            "-map", "[out]", "-map", "0:a?",
            *args_encoder(crf),
            "-c:a", "aac", "-b:a", "160k",
            out_path,
        ]
        _run_video(cmd, cwd=out_dir if sub_name else None)
        # 1.24 (punto C): el clip de Podcast NUNCA sale mudo
        # en silencio. Si la fuente TIENE audio y el clip
        # quedó sin pista de audio, se reintenta UNA vez con
        # el mapeo de audio explícito y sin las variantes de
        # gráfica; si aun así no hay audio, el trabajo FALLA
        # con el motivo a la vista en vez de entregar un
        # clip mudo como si nada.
        if _tiene_audio(input_path) and not _tiene_audio(out_path):
            cmd2 = ["0:a" if a == "0:a?" else a for a in cmd]
            try:
                _run(cmd2, cwd=out_dir if sub_name else None)
            except Exception:
                pass
            if not _tiene_audio(out_path):
                raise RuntimeError(
                    "El clip de Podcast salió SIN AUDIO aunque "
                    "el video original sí tiene sonido. No se "
                    "entregó un clip mudo: revisa el video "
                    "original y prueba de nuevo.")
        return out_path

    def _prog(completados, total):
        if progress:
            progress(30 + int(70 * completados / total))

    # Los clips del trabajo salen EN PARALELO (1.17).
    clips = _ejecutar_clips_en_paralelo(
        [lambda i=i, s=s: _hacer_uno(i, s)
         for i, s in enumerate(starts)], _prog)
    return _aplicar_patrocinio_a_clips(clips, patrocinio)


# ---------- Patrocinios en los clips (logo animado sobre el video) ----------
ANIMACIONES_PATROCINIO = {
    "suave": "Suave (aparece y desaparece poco a poco)",
    "desliza": "Desliza desde una esquina",
    "izquierda": "De izquierda a derecha",
    "sube": "Sube y se va",
    "zoom": "Zoom (entra agrandándose)",
    "fijo": "Sin animación (fijo mientras dura)",
    "cintillo": "Cintillo de texto (abajo, cruzando la pantalla)",
}
POSICIONES_PATROCINIO = ("abajo-derecha", "abajo-izquierda",
                         "arriba-derecha", "arriba-izquierda")

# 1.28: animaciones de ENTRADA y de SALIDA por separado (además de las
# de siempre, que se traducen con _MAPA_ANIM_LEGACY).
ANIM_ENTRADA_PATRO = ("fijo", "aparecer", "desde-izquierda",
                      "desde-derecha", "desde-arriba", "desde-abajo",
                      "desliza-esquina", "zoom-entra", "rebote",
                      "giro")
ANIM_SALIDA_PATRO = ("fijo", "desvanecer", "salir-izquierda",
                     "salir-derecha", "salir-arriba", "salir-abajo")
_MAPA_ANIM_LEGACY = {
    "suave": ("aparecer", "desvanecer"),
    "desliza": ("desliza-esquina", "fijo"),
    "izquierda": ("desde-izquierda", "salir-derecha"),
    "sube": ("desde-abajo", "salir-arriba"),
    "zoom": ("zoom-entra", "desvanecer"),
    "fijo": ("fijo", "fijo"),
    "cintillo": ("fijo", "fijo"),
}


def _video_dims(path):
    """(ancho, alto) del video con ffprobe; (0, 0) si no se puede."""
    try:
        out = subprocess.run(
            [FFPROBE, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0",
             path], capture_output=True, text=True,
            creationflags=_sin_ventana())
        w, h = out.stdout.strip().split(",")[:2]
        return int(w), int(h)
    except Exception:
        return (0, 0)


def _ventanas_patrocinio(dur, segundos, repetir, inicio=1.0):
    """Ventanas (empieza, termina) en que se ve el logo del patrocinador.

    Sin repetición: una sola ventana al principio. Con repetición
    (repetir = cada cuántos segundos), se repite hasta que se acaba
    el clip.
    """
    if dur <= 0:
        return []
    seg = float(segundos) if segundos and float(segundos) > 0 else dur
    ventanas = []
    t = float(inicio)
    while t < dur - 0.3 and len(ventanas) < 50:
        ventanas.append((t, min(t + seg, dur)))
        if not repetir or float(repetir) <= 0:
            break
        t += float(repetir)
    return ventanas


def agregar_patrocinio(clip_path, patro):
    """Sobrepone el logo del patrocinador en un clip ya creado.

    patro: dict con logo, animacion ("suave"/"desliza"/"zoom"/"fijo"),
    posicion (una de POSICIONES_PATROCINIO), segundos (cuánto dura en
    pantalla) y repetir (cada cuántos segundos se repite; 0 = una vez).
    Es un segundo pase de ffmpeg con el canal alfa del logo. Si algo
    falla, el clip queda como estaba. Devuelve la ruta del clip.
    """
    if not patro or not os.path.isfile(clip_path):
        return clip_path
    logo = patro.get("logo") or ""
    texto_cintillo = ""
    if not (logo and os.path.isfile(logo)) \
            or str(patro.get("animacion", "")).lower() == "cintillo":
        # Patrocinador de solo texto (o animación "cintillo" elegida
        # a propósito): sale como cintillo que se mueve abajo en el
        # video (se genera una franja con su nombre).
        texto_cintillo = (patro.get("texto") or "").strip()
        if not texto_cintillo:
            return clip_path
        logo = ""
    W, H = _video_dims(clip_path)
    if W <= 0:
        return clip_path
    if texto_cintillo:
        W0, H0 = _video_dims(clip_path)
        if W0 <= 0:
            return clip_path
        logo = clip_path + ".cintillo.png"
        try:
            from PIL import Image, ImageDraw
            from PIL import ImageFont as _IF
            alto = max(48, H0 // 18)
            try:
                fuente = _IF.truetype("DejaVuSans-Bold.ttf",
                                      size=alto // 2)
            except Exception:
                fuente = _IF.load_default()
            medida = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
            caja = medida.textbbox((0, 0), texto_cintillo, font=fuente)
            ancho = min(W0, (caja[2] - caja[0]) + 100)
            franja = Image.new("RGBA", (ancho, alto), (0, 0, 0, 0))
            dd = ImageDraw.Draw(franja)
            dd.rounded_rectangle([0, 4, ancho, alto - 4], radius=12,
                                 fill=(10, 14, 20, 200))
            dd.text((ancho // 2, alto // 2), texto_cintillo,
                    font=fuente, fill=(255, 255, 255, 255),
                    anchor="mm")
            franja.save(logo)
        except Exception:
            return clip_path
    try:
        from PIL import Image
        with Image.open(logo) as im:
            lw0, lh0 = im.size
    except Exception:
        return clip_path
    dur = video_duration_seconds(clip_path)
    anim = str(patro.get("animacion", "suave")).lower()
    if anim not in ANIMACIONES_PATROCINIO:
        anim = "suave"
    pos = str(patro.get("posicion", "abajo-derecha")).lower()
    if pos not in POSICIONES_PATROCINIO:
        pos = "abajo-derecha"
    segundos = patro.get("segundos", 5)
    repetir = patro.get("repetir", 0)
    ventanas = _ventanas_patrocinio(dur, segundos, repetir)
    if not ventanas:
        return clip_path
    ini, fin = ventanas[0]
    # 1.28: entrada/salida resueltas temprano (la escala del zoom
    # las necesita).
    _ent0 = str(patro.get("anim_entrada") or "").lower()
    _sal0 = str(patro.get("anim_salida") or "").lower()
    if _ent0 not in ANIM_ENTRADA_PATRO or _sal0 not in ANIM_SALIDA_PATRO:
        _ent0, _sal0 = _MAPA_ANIM_LEGACY.get(anim, ("aparecer",
                                                    "desvanecer"))
    # Zoom: entra un poco más grande (escala fija mayor + fundido);
    # el zoom continuo resultó frágil con overlay y se dejó así.
    escala = 1.4 if (anim == "zoom" or _ent0 == "zoom-entra") else 1.0
    if texto_cintillo:
        LW, LH = lw0, lh0
    else:
        LW = int(max(90, W // 5) * escala)
        LH = max(30, int(LW * lh0 / max(1, lw0)))
    margen = 30
    destinos = {
        "abajo-derecha": (W - LW - margen, H - LH - margen),
        "abajo-izquierda": (margen, H - LH - margen),
        "arriba-derecha": (W - LW - margen, margen),
        "arriba-izquierda": (margen, margen),
    }
    X, Y = destinos[pos]
    # 1.28: posición LIBRE — si el patrocinio trae pos_x/pos_y (el
    # centro del logo como fracción 0-1 del cuadro, puesto arrastrando
    # con el mouse en la previsualización), manda esa posición exacta.
    try:
        _px = float(patro.get("pos_x"))
        _py = float(patro.get("pos_y"))
        if 0.0 <= _px <= 1.0 and 0.0 <= _py <= 1.0:
            X = int(min(max(_px * W - LW / 2, 0), max(0, W - LW)))
            Y = int(min(max(_py * H - LH / 2, 0), max(0, H - LH)))
    except (TypeError, ValueError):
        pass
    # 1.28: entrada y salida por separado (con traducción de las
    # animaciones de siempre).
    ent = str(patro.get("anim_entrada") or "").lower()
    sal = str(patro.get("anim_salida") or "").lower()
    if ent not in ANIM_ENTRADA_PATRO or sal not in ANIM_SALIDA_PATRO:
        ent, sal = _MAPA_ANIM_LEGACY.get(anim, ("aparecer",
                                                "desvanecer"))
    # 1.28: CINTILLO CON VARIAS IMÁGENES ROTANDO — si el patrocinio
    # trae 2+ imágenes, se van pasando una tras otra cada
    # «rotar_seg» segundos dentro de cada ventana, en la posición
    # elegida (esquina o libre). Si el pase falla, se sigue con el
    # logo sencillo de abajo.
    _logos_rot = []
    tmp_path = clip_path + ".patro.mp4"
    if not texto_cintillo:
        for _r in (patro.get("logos") or []):
            if _r and os.path.isfile(str(_r)):
                _logos_rot.append(str(_r))
    if len(_logos_rot) >= 2:
        try:
            _intervalo = float(patro.get("rotar_seg") or 5)
            if _intervalo < 1:
                _intervalo = 5.0
            _periodo = _intervalo * len(_logos_rot)
            _win = "+".join(f"between(t,{a:.2f},{b:.2f})"
                            for a, b in ventanas)
            _partes = []
            _cmd_rot = [FFMPEG, "-y", "-v", "error", "-i", clip_path]
            for _k, _ruta_img in enumerate(_logos_rot):
                _cmd_rot += ["-loop", "1", "-framerate", "30",
                             "-i", _ruta_img]
                _partes.append(
                    f"[{_k + 1}:v]scale={LW}:{LH},format=rgba"
                    f"[lg{_k}]")
            _prev = "[0:v]"
            for _k in range(len(_logos_rot)):
                _en_rot = (f"between(mod(t-{ini:.2f},{_periodo:.2f}),"
                           f"{_k * _intervalo:.2f},"
                           f"{(_k + 1) * _intervalo:.2f})")
                _dest = (f"[rot{_k}]" if _k < len(_logos_rot) - 1
                         else "[out]")
                _partes.append(
                    f"{_prev}[lg{_k}]overlay={X}:{Y}:"
                    f"enable='({_win})*({_en_rot})'{_dest}")
                _prev = _dest
            _cmd_rot += ["-filter_complex", ";".join(_partes),
                         "-map", "[out]", "-map", "0:a?",
                         *args_encoder(18), "-c:a", "copy",
                         "-t", f"{dur:.2f}", tmp_path]
            _run_video(_cmd_rot)
            os.replace(tmp_path, clip_path)
            return clip_path
        except Exception:
            try:
                if os.path.isfile(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
    cadena = f"[1:v]scale={LW}:{LH},format=rgba"
    if ent == "giro" and not texto_cintillo:
        cadena += (f",rotate=a='(1-min(max((t-{ini:.2f})/0.7,0),1))"
                   f"*6.283':c=none:ow=iw:oh=ih")
    if len(ventanas) == 1 and not texto_cintillo and (
            ent in ("aparecer", "zoom-entra")
            or sal == "desvanecer"):
        if ent in ("aparecer", "zoom-entra"):
            cadena += f",fade=t=in:st={ini:.2f}:d=0.6:alpha=1"
        if sal == "desvanecer":
            cadena += (f",fade=t=out:st={max(ini, fin - 0.6):.2f}"
                       f":d=0.6:alpha=1")
    cadena += "[logo]"
    if texto_cintillo:
        # El cintillo entra por la derecha y cruza la pantalla.
        x_expr = f"W-mod((t-{ini:.2f})*220,{W + LW})"
        y_expr = str(H - LH - 20)
    else:
        # Expresiones de entrada (0.7 s) y de salida (0.7 s) según lo
        # elegido; fuera de esos tramos el logo queda en (X, Y).
        D = 0.7
        p_e = f"((t-{ini:.2f})/{D})"
        p_s = f"((t-{max(ini, fin - D):.2f})/{D})"
        entra_x, entra_y = str(X), str(Y)
        if ent == "desde-izquierda":
            entra_x = f"-w+({X}+w)*{p_e}"
        elif ent == "desde-derecha":
            entra_x = f"W-(W-{X})*{p_e}"
        elif ent == "desde-abajo":
            entra_y = f"H-(H-{Y})*{p_e}"
        elif ent == "desde-arriba":
            entra_y = f"-h+({Y}+h)*{p_e}"
        elif ent == "rebote":
            entra_x = (f"-w+({X}+w)*{p_e}"
                       f"+sin({p_e}*3.14159)*36*(1-{p_e})")
        elif ent == "desliza-esquina":
            if X + LW / 2 >= W / 2:
                entra_x = f"W-(W-{X})*{p_e}"
            else:
                entra_x = f"-w+({X}+w)*{p_e}"
            if Y + LH / 2 >= H / 2:
                entra_y = f"H-(H-{Y})*{p_e}"
            else:
                entra_y = f"-h+({Y}+h)*{p_e}"
        sale_x, sale_y = str(X), str(Y)
        if sal == "salir-derecha":
            sale_x = f"{X}+(W-{X})*{p_s}"
        elif sal == "salir-izquierda":
            sale_x = f"{X}-({X}+w)*{p_s}"
        elif sal == "salir-arriba":
            sale_y = f"{Y}-({Y}+h)*{p_s}"
        elif sal == "salir-abajo":
            sale_y = f"{Y}+(H-{Y})*{p_s}"
        x_expr = (f"if(lt(t,{ini + D:.2f}),{entra_x},"
                  f"if(gt(t,{fin - D:.2f}),{sale_x},{X}))")
        y_expr = (f"if(lt(t,{ini + D:.2f}),{entra_y},"
                  f"if(gt(t,{fin - D:.2f}),{sale_y},{Y}))")
        # En las ventanas repetidas entra ya colocado (sin animar).
        x_expr = f"if(lt(t,{fin:.2f}),{x_expr},{X})"
        y_expr = f"if(lt(t,{fin:.2f}),{y_expr},{Y})"
    enable = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in ventanas)
    fc = (f"{cadena};[0:v][logo]overlay='{x_expr}':'{y_expr}':"
          f"enable='{enable}'[out]")
    tmp_path = clip_path + ".patro.mp4"
    cmd = [
        FFMPEG, "-y", "-v", "error",
        "-i", clip_path,
        "-loop", "1", "-framerate", "30", "-i", logo,
        "-filter_complex", fc,
        "-map", "[out]", "-map", "0:a?",
        *args_encoder(18),
        "-c:a", "copy",
        "-t", f"{dur:.2f}",
        tmp_path,
    ]
    try:
        _run_video(cmd)
        os.replace(tmp_path, clip_path)
    except Exception:
        try:
            if os.path.isfile(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
    finally:
        if texto_cintillo and logo and os.path.isfile(logo):
            try:
                os.remove(logo)
            except OSError:
                pass
    return clip_path


def _aplicar_patrocinio_a_clips(clips, patro):
    """Aplica el patrocinador activo a una lista de clips ya creados."""
    if not patro:
        return clips
    for ruta in clips:
        try:
            agregar_patrocinio(ruta, patro)
        except Exception:
            pass  # el patrocinio nunca puede tumbar un trabajo
    return clips


# ---------- Previsualización REAL (sin dibujos): la persona de verdad ----------
def extraer_frame(video_path, out_png, segundo=1.0):
    """Extrae un frame real del video como PNG."""
    dur = video_duration_seconds(video_path)
    t = max(0.0, min(float(segundo), max(0.0, dur - 0.2)))
    _run([FFMPEG, "-y", "-v", "error", "-ss", f"{t:.2f}",
          "-i", video_path, "-frames:v", "1", out_png])
    return out_png


def rect_zona_camara(src_w, src_h, esquina="auto", frac=0.33):
    """Zona de la cámara en el video fuente: LA MISMA que
    recorta el motor al producir (1.16): la esquina elegida
    (o arriba a la derecha en automático) con el tamaño
    elegido. Antes la previa marcaba una zona y el motor
    recortaba otra."""
    if esquina not in ESQUINAS_CAMARA:
        esquina = "sup_der"
    return _rect_esquina(src_w, src_h, esquina, frac)


def make_real_preview(video_path, out_png, esquina="auto",
                      frac=0.33, rect=None):
    """Arma la previsualización REAL de Gamer/Podcast, sin muñecos:

    ARRIBA: "Previsualización de la cámara" — el recorte de la zona
    de la facecam del frame real del video, ampliado y con marco de
    selección. ABAJO: "Previsualización del video" — el frame
    completo, con el rectángulo de selección dibujado sobre la zona
    de la cámara. Devuelve la ruta de la imagen.
    """
    from PIL import Image, ImageDraw
    from PIL import ImageFont as _IF
    tmp_frame = out_png + ".frame.png"
    extraer_frame(video_path, tmp_frame)
    try:
        with Image.open(tmp_frame) as im:
            frame = im.convert("RGB").copy()
    finally:
        try:
            os.remove(tmp_frame)
        except OSError:
            pass
    W, H = frame.size
    if rect:
        # El recuadro EXACTO detectado (viene en píxeles del
        # video completo; el frame de la previa es el video
        # completo, así que coinciden).
        fx, fy, fw, fh = [int(v) for v in rect]
    else:
        fx, fy, fw, fh = rect_zona_camara(W, H, esquina, frac)
    camara = frame.crop((fx, fy, fx + fw, fy + fh))
    ANCHO = 720

    def escala(img):
        return img.resize(
            (ANCHO, max(1, int(img.height * ANCHO / img.width))),
            Image.LANCZOS)

    def fuente(sz):
        try:
            return _IF.truetype("DejaVuSans-Bold.ttf", size=sz)
        except Exception:
            return _IF.load_default()

    cam_g = escala(camara)
    vid_g = escala(frame)
    k = ANCHO / W
    dv = ImageDraw.Draw(vid_g)
    rx0, ry0 = fx * k, fy * k
    rx1, ry1 = (fx + fw) * k, (fy + fh) * k
    dv.rectangle([rx0, ry0, rx1, ry1], outline=(232, 195, 58), width=6)
    for cx, cy in [(rx0, ry0), (rx1, ry0), (rx0, ry1), (rx1, ry1)]:
        dv.rectangle([cx - 9, cy - 9, cx + 9, cy + 9],
                     fill=(232, 195, 58))
    dc = ImageDraw.Draw(cam_g)
    dc.rectangle([3, 3, cam_g.width - 4, cam_g.height - 4],
                 outline=(232, 195, 58), width=6)
    BARRA = 46
    lienzo = Image.new("RGB", (ANCHO, BARRA + cam_g.height + BARRA
                               + vid_g.height), (16, 21, 27))
    dl = ImageDraw.Draw(lienzo)
    dl.rectangle([0, 0, ANCHO, BARRA], fill=(27, 39, 53))
    dl.text((14, BARRA // 2), "Previsualización de la cámara",
            font=fuente(22), fill=(238, 241, 244), anchor="lm")
    lienzo.paste(cam_g, (0, BARRA))
    y2 = BARRA + cam_g.height
    dl.rectangle([0, y2, ANCHO, y2 + BARRA], fill=(27, 39, 53))
    dl.text((14, y2 + BARRA // 2), "Previsualización del video",
            font=fuente(22), fill=(238, 241, 244), anchor="lm")
    lienzo.paste(vid_g, (0, y2 + BARRA))
    lienzo.save(out_png)
    return out_png
