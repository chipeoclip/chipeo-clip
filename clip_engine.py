# -*- coding: utf-8 -*-
"""
ChipeoClip - Motor de clips (Fase 1)
Descarga un video por link (con yt-dlp) o usa un archivo local,
y saca clips cortos en vertical (1080x1920) u horizontal (1920x1080),
con marca de agua de texto, usando FFmpeg.

Todo gratis y de codigo abierto: yt-dlp + FFmpeg.
"""
import os
import subprocess
import sys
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



def _sin_ventana():
    """En Windows, evita que FFmpeg abra ventanas negras de consola."""
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def _run(cmd, progress=None, progress_value=None, cwd=None):
    """Ejecuta un comando y lanza error si falla."""
    result = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd,
                            creationflags=_sin_ventana())
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-1500:] if result.stderr else "Error desconocido")
    if progress and progress_value is not None:
        progress(progress_value)
    return result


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
    opciones = {
        "skip_download": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": ["es.*", "es", "en.*", "en"],
        "subtitlesformat": "srt/best",
        "outtmpl": os.path.join(out_dir, "subs.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
    }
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
    result = subprocess.run(cmd, capture_output=True, text=True,
                            creationflags=_sin_ventana())
    if result.returncode != 0:
        raise RuntimeError("No se pudo leer el video. Revisa que FFmpeg este instalado.")
    try:
        return float(result.stdout.strip())
    except (TypeError, ValueError):
        raise RuntimeError("No se pudo leer la duración del video.")


def download_video(url, out_dir, progress=None, live_from_start=False):
    """
    Descarga el video completo de un link (YouTube, TikTok, Kick, etc.)
    usando yt-dlp. Devuelve la ruta del archivo descargado.
    Con live_from_start=True (modo En vivo) baja la transmisión desde
    el principio, como se usa para los en vivo de YouTube.
    """
    os.makedirs(out_dir, exist_ok=True)
    # Borrar restos de descargas anteriores (incluidos archivos .part):
    # si no, al final se podría devolver un video viejo en vez del nuevo.
    for nombre in os.listdir(out_dir):
        if nombre.startswith("video_completo."):
            try:
                os.remove(os.path.join(out_dir, nombre))
            except OSError:
                pass
    out_template = os.path.join(out_dir, "video_completo.%(ext)s")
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

    opciones = {
        "format": "bv*+ba/b",
        "merge_output_format": "mp4",
        "outtmpl": out_template,
        "quiet": True,
        "no_warnings": True,
        "live_from_start": live_from_start,
        "progress_hooks": [_hook],
    }
    try:
        with yt_dlp.YoutubeDL(opciones) as ydl:
            ydl.download([url])
    except Exception as e:
        raise RuntimeError("No se pudo descargar el video. Revisa el link.\n" + str(e))
    for name in sorted(os.listdir(out_dir)):
        if name.startswith("video_completo.") and not name.endswith(".part"):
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
        return [url]
    try:
        import yt_dlp
    except ImportError:
        raise RuntimeError("Falta yt-dlp. Instálalo con: pip install yt-dlp")
    opciones = {
        "format": "bv*+ba/best",
        "quiet": True,
        "no_warnings": True,
        # Clave del arreglo: SIN live_from_start. Se entra al borde
        # en vivo (lo que está pasando AHORA), no al principio.
        "live_from_start": False,
    }
    with yt_dlp.YoutubeDL(opciones) as ydl:
        info = ydl.extract_info(url, download=False)
    if info and "entries" in info and info["entries"]:
        info = info["entries"][0]
    if not info:
        raise RuntimeError("No se pudo leer la transmisión en vivo.")
    directa = info.get("url")
    if directa:
        return [directa]
    pedidas = info.get("requested_formats") or []
    urls = [f.get("url") for f in pedidas if f.get("url")]
    if urls:
        return urls
    raise RuntimeError("No se encontró la dirección directa del en vivo.")


def _energia_media_segmento(path, tmp_wav):
    """Energía media del audio de un segmento, reutilizando
    _energia_por_segundo (sin numpy obligatorio). None si no se
    pudo medir (p. ej. el segmento no trae audio)."""
    try:
        _run([FFMPEG, "-y", "-v", "error", "-i", path,
              "-vn", "-ac", "1", "-ar", "8000", tmp_wav])
        import wave
        with wave.open(tmp_wav, "rb") as w:
            frames = w.readframes(w.getnframes())
            rate = w.getframerate()
        energia = _energia_por_segundo(frames, rate)
        if not energia:
            return None
        return sum(energia) / len(energia)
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


def monitor_live(url, out_dir, on_status=None, on_clip=None,
                 stop_event=None, segment_seconds=60, buffer_minutes=35,
                 clip_seconds=60, vertical=True, calidad="maxima",
                 watermark_image=None, watermark_frac=0.20,
                 patrocinio=None,
                 stream_url=None, max_reintentos=3):
    """
    Mira una transmisión en vivo de forma CONTINUA y va sacando
    clips sobre la marcha. No descarga el video entero ni desde el
    principio: lee el stream desde el borde en vivo con ffmpeg y el
    segment muxer (-c copy) lo parte en segmentos de segment_seconds
    dentro del buffer rodante _buffer_en_vivo.

    - on_status(info): info es un dict con "estado" (texto),
      "viendo_segundos" (float, tiempo que lleva viendo),
      "clips" (int) y "segmentos" (int). Es ESTADO, no un
      porcentaje total: un en vivo no tiene total.
    - on_clip(ruta): se llama por cada clip creado en out_dir.
    - stop_event: threading.Event; al activarse, el monitor se
      detiene limpio. Si el stream termina, también termina limpio.
    - Si la conexión se cae a mitad de un live de red, reintenta
      reconectar hasta max_reintentos veces (no aplica a archivos
      locales, que simplemente terminan).
    Devuelve {"clips": [...], "viendo_segundos": float,
              "buffer_dir": ruta_del_buffer}.
    """
    os.makedirs(out_dir, exist_ok=True)
    buffer_dir = os.path.join(out_dir, "_buffer_en_vivo")
    os.makedirs(buffer_dir, exist_ok=True)
    if stop_event is None:
        import threading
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
                           "segmentos": len(procesados)})
            except Exception:
                pass

    def listar_segmentos():
        nombres = [n for n in os.listdir(buffer_dir)
                   if n.startswith("seg_") and n.endswith(".mp4")]
        return sorted(nombres)

    def limpiar_buffer():
        # Buffer rodante: solo quedan los últimos max_segmentos
        # segmentos YA procesados; el que se está escribiendo y los
        # que faltan por analizar nunca se borran. Así el disco no
        # se llena aunque el live dure 24 horas.
        nombres = listar_segmentos()
        exceso = len(nombres) - max_segmentos
        if exceso <= 0:
            return
        for nombre in nombres[:-1]:  # el último puede estar escribiéndose
            if exceso <= 0:
                break
            if nombre in procesados:
                try:
                    os.remove(os.path.join(buffer_dir, nombre))
                    exceso -= 1
                except OSError:
                    pass

    def procesar_segmento(nombre):
        ruta = os.path.join(buffer_dir, nombre)
        procesados.add(nombre)
        energia = _energia_media_segmento(
            ruta, os.path.join(buffer_dir, "_energia_tmp.wav"))
        if energia is None:
            return
        if baseline:
            promedio = sum(baseline) / len(baseline)
            # Momento bueno: suena bastante más fuerte que lo normal
            # hasta ahora y pasa un piso mínimo (no es silencio).
            es_momento = energia >= max(promedio * 1.8, promedio + 0.002) \
                and energia >= 0.003
        else:
            es_momento = False
        if not es_momento:
            baseline.append(energia)
            del baseline[:-20]  # solo importan los últimos 20
            return
        # Momento bueno -> clip, sin dejar de mirar el stream.
        numero = len(clips) + 1
        tmp_dir = os.path.join(buffer_dir, f"_clip_tmp_{numero}")
        try:
            hechos = make_clips(
                ruta, tmp_dir, clip_seconds=clip_seconds, clip_count=1,
                vertical=vertical, watermark_image=watermark_image,
                watermark_frac=watermark_frac,
                calidad=calidad, patrocinio=patrocinio)
            if hechos:
                destino = os.path.join(
                    out_dir, f"clip_en_vivo_{numero:03d}.mp4")
                os.replace(hechos[0], destino)
                clips.append(destino)
                if on_clip:
                    try:
                        on_clip(destino)
                    except Exception:
                        pass
                estado(f"Clip {numero} sacado del en vivo")
        except Exception:
            # Un clip fallido nunca tumba el monitoreo del en vivo.
            estado("Un momento bueno no se pudo cortar; sigo viendo")
        finally:
            try:
                for n in os.listdir(tmp_dir):
                    os.remove(os.path.join(tmp_dir, n))
                os.rmdir(tmp_dir)
            except OSError:
                pass

    es_local = os.path.isfile(url) or url.startswith("file://")
    intento = 0
    estado("Conectando con el en vivo…")
    while not stop_event.is_set():
        try:
            if stream_url is not None:
                entradas = [stream_url] if isinstance(stream_url, str) \
                    else list(stream_url)
            else:
                entradas = _resolver_stream_en_vivo(url)
        except Exception as e:
            if intento < max_reintentos and not es_local:
                intento += 1
                estado(f"Sin señal del en vivo; reintentando ({intento})…")
                stop_event.wait(5)
                continue
            raise RuntimeError(
                "No se pudo conectar con el en vivo.\n" + str(e))
        cmd = [FFMPEG, "-y", "-v", "error"]
        for entrada in entradas:
            if str(entrada).lower().startswith(("http://", "https://")):
                cmd += ["-reconnect", "1", "-reconnect_streamed", "1",
                        "-reconnect_delay_max", "5"]
            cmd += ["-i", str(entrada)]
        if len(entradas) > 1:
            cmd += ["-map", "0:v:0", "-map", "1:a:0"]
        patron = os.path.join(buffer_dir, "seg_%05d.mp4")
        cmd += ["-c", "copy", "-f", "segment",
                "-segment_time", str(segment_seconds),
                "-segment_format", "mp4", "-reset_timestamps", "1",
                "-segment_start_number", str(siguiente_numero),
                patron]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                creationflags=_sin_ventana())
        estado("Viendo en vivo")
        ultimo_aviso = 0.0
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
                        procesar_segmento(nombre)
                limpiar_buffer()
                ahora = time.monotonic()
                if ahora - ultimo_aviso >= 5:
                    ultimo_aviso = ahora
                    estado("Viendo en vivo")
                stop_event.wait(1)
        finally:
            if proc.poll() is None:
                proc.terminate()
        # El stream se detuvo o terminó: se procesa lo que quede,
        # incluido el último segmento, que ya quedó cerrado.
        for nombre in listar_segmentos():
            if nombre not in procesados:
                procesar_segmento(nombre)
        existentes = listar_segmentos()
        if existentes:
            try:
                siguiente_numero = int(
                    existentes[-1][4:-4]) + 1
            except ValueError:
                siguiente_numero = len(procesados)
        limpiar_buffer()
        if stop_event.is_set() or es_local or stream_url is not None:
            break
        # Live de red que se cortó: se reconecta y se sigue viendo.
        intento += 1
        if intento > max_reintentos:
            break
        estado(f"El en vivo se cortó; reconectando ({intento})…")
        stop_event.wait(5)
    estado("En vivo detenido" if stop_event.is_set()
           else "La transmisión terminó")
    return {"clips": clips,
            "viendo_segundos": time.monotonic() - inicio,
            "buffer_dir": buffer_dir}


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
    carpeta = os.path.dirname(out_png)
    if carpeta:
        os.makedirs(carpeta, exist_ok=True)
    segundo = max(0.0, float(segundo))
    cmd = [FFMPEG, "-y", "-v", "error",
           "-ss", f"{segundo:.2f}", "-i", video_path,
           "-frames:v", "1",
           "-vf", f"scale={int(ancho)}:-2,setsar=1",
           out_png]
    _run(cmd)
    if not os.path.isfile(out_png):
        raise RuntimeError("No se pudo sacar la imagen de ese momento.")
    return out_png


_DUR_SEG_CACHE = {}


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


def info_buffer_en_vivo(buffer_dir):
    """Lista los segmentos del buffer rodante en orden, cada uno
    con su inicio acumulado (segundos desde el segmento más viejo
    que queda en el buffer). Devuelve {"segmentos": [...],
    "total": segundos_totales_del_buffer}."""
    segmentos = []
    total = 0.0
    if buffer_dir and os.path.isdir(buffer_dir):
        nombres = sorted(
            n for n in os.listdir(buffer_dir)
            if n.startswith("seg_") and n.endswith(".mp4"))
        for nombre in nombres:
            ruta = os.path.join(buffer_dir, nombre)
            dur = _duracion_segmento(ruta)
            if dur <= 0:
                continue
            segmentos.append({"nombre": nombre, "ruta": ruta,
                              "inicio": total, "duracion": dur})
            total += dur
    return {"segmentos": segmentos, "total": total}


def _segmento_en(segmentos, posicion):
    for seg in segmentos:
        if posicion < seg["inicio"] + seg["duracion"]:
            return seg
    return segmentos[-1] if segmentos else None


def frame_en_buffer(buffer_dir, segundos_atras, out_png, ancho=480):
    """Frame de hace `segundos_atras` segundos contando desde el
    borde en vivo (el final del buffer). Si se pide más atrás de
    lo que el buffer alcanza, se devuelve el frame más viejo que
    haya. Devuelve (out_png, info) con info = {"total",
    "edad_real", "posicion"}: la edad real puede ser menor que la
    pedida si el buffer todavía no acumuló tanto tiempo."""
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
    extraer_frame_visor(seg["ruta"], local, out_png, ancho=ancho)
    return out_png, {"total": total, "edad_real": edad,
                     "posicion": posicion}


def make_clip_desde(input_path, out_dir, desde, clip_seconds=30,
                    vertical=True, watermark_image=None,
                    watermark_frac=0.20,
                    calidad="maxima", patrocinio=None,
                    nombre="clip_desde_visor"):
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
    try:
        _run([FFMPEG, "-y", "-v", "error",
              "-ss", f"{desde:.2f}", "-i", input_path,
              "-t", str(clip_seconds),
              "-c:v", "libx264", "-preset", "veryfast",
              "-c:a", "aac", tmp])
        hechos = make_clips(
            tmp, out_dir, clip_seconds=clip_seconds, clip_count=1,
            vertical=vertical, watermark_image=watermark_image,
            watermark_frac=watermark_frac,
            calidad=calidad, patrocinio=patrocinio)
    finally:
        try:
            os.remove(tmp)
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


def clip_desde_buffer(buffer_dir, posicion, clip_seconds=30,
                      out_dir=None, vertical=True,
                      watermark_image=None, watermark_frac=0.20,
                      calidad="maxima",
                      patrocinio=None):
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
            patrocinio=patrocinio, nombre="clip_en_vivo_visor")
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
                     calidad="maxima", patrocinio=None):
    """
    Modo Gamer: clip vertical 1080x1920. El juego se ve grande y la cámara
    de la persona va en un cuadrito chiquito, sin estirarse ni aplastarse.
    La cámara se agarra de la esquina de arriba a la derecha del video,
    que es donde casi siempre va la cámara en los streams.
    cam_position: "arriba" o "abajo" (donde va el cuadrito de la cámara).
    """
    os.makedirs(out_dir, exist_ok=True)
    total = video_duration_seconds(input_path)
    if total <= 0:
        raise RuntimeError("No se pudo leer el video.")
    if total <= clip_seconds:
        starts = [0]
    else:
        last_start = total - clip_seconds
        if clip_count <= 1:
            starts = [last_start / 2]
        else:
            starts = [last_start * i / (clip_count - 1) for i in range(clip_count)]

    gw, gh, gcrf = _dims(True, calidad)
    # Recorte de la cámara con seguimiento de rostro si cv2 está
    # disponible; si no, el recorte de la esquina de siempre.
    crop_cam = _crop_camara_seguimiento(input_path, starts[0])
    cam_w = max(180, gw // 3)
    marca_w = _ancho_marca(gw, watermark_frac)
    y_cam = "30" if cam_position == "arriba" else "H-h-30"
    clips = []
    for i, start in enumerate(starts):
        out_path = os.path.join(out_dir, f"clip_gamer_{i + 1}.mp4")
        filter_complex = (
            f"[0:v]scale={gw}:{gh}:force_original_aspect_ratio=increase,"
            f"crop={gw}:{gh},setsar=1[base];"
            f"[0:v]{crop_cam},scale={cam_w}:{cam_w},setsar=1[cam];"
            f"[base][cam]overlay=(W-w)/2:{y_cam}[concam]"
        )
        if watermark_image:
            filter_complex += (
                f";[1:v]scale={marca_w}:-1,format=rgba[marca];"
                "[concam][marca]overlay=(W-w)/2:H-h-40[out]"
            )
            inputs = ["-i", input_path, "-i", watermark_image]
        else:
            filter_complex += ";[concam]null[out]"
            inputs = ["-i", input_path]
        cmd = [
            FFMPEG, "-y",
            "-ss", f"{start:.2f}",
            *inputs,
            "-t", str(clip_seconds),
            "-filter_complex", filter_complex,
            "-map", "[out]", "-map", "0:a?",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", str(gcrf),
            "-c:a", "aac", "-b:a", "160k",
            out_path,
        ]
        _run(cmd)
        clips.append(out_path)
        if progress:
            progress(int((i + 1) / max(1, len(starts)) * 100))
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
        # Ventana de clip_seconds segundos con más energía acumulada
        acumulado = sum(energy[:win])
        mejor_suma, mejor_inicio = acumulado, 0
        for i in range(1, len(energy) - win + 1):
            acumulado += energy[i + win - 1] - energy[i - 1]
            if acumulado > mejor_suma:
                mejor_suma, mejor_inicio = acumulado, i
        return float(mejor_inicio)
    except Exception:
        return (total - clip_seconds) / 2
    finally:
        try:
            os.remove(tmp_wav)
        except OSError:
            pass


def make_styled_video(input_path, out_dir, estilo="caricatura", vertical=True,
                      calidad="maxima", watermark_image=None,
                      watermark_frac=0.20, progress=None):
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
    if watermark_image:
        filter_complex = (
            estilo_fc + ";[1:v]scale=" + str(_ancho_marca(w, watermark_frac)) + ":-1,format=rgba[marca];"
            "[estilo][marca]overlay=(W-w)/2:H-h-40[out]"
        )
        inputs = ["-i", input_path, "-i", watermark_image]
    else:
        filter_complex = estilo_fc + ";[estilo]null[out]"
        inputs = ["-i", input_path]
    out_path = os.path.join(out_dir, f"video_{estilo}.mp4")
    cmd = [
        FFMPEG, "-y",
        *inputs,
        "-filter_complex", filter_complex,
        "-map", "[out]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
        "-c:a", "aac", "-b:a", "160k",
        out_path,
    ]
    if progress:
        progress(50)
    _run(cmd)
    if progress:
        progress(100)
    return out_path


def make_clips(input_path, out_dir, clip_seconds=30, clip_count=3,
               vertical=True, watermark_image=None, watermark_frac=0.20,
               progress=None,
               calidad="maxima", subtitle_file=None, patrocinio=None):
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

    sub_name = None
    if subtitle_file and os.path.isfile(subtitle_file):
        # Se copia el .srt a la carpeta de salida y se quema en cada clip
        # con -copyts para que los tiempos cuadren con el video original.
        import shutil
        sub_name = "subs_clips.srt"
        shutil.copy(subtitle_file, os.path.join(out_dir, sub_name))

    clips = []
    for i, start in enumerate(starts):
        out_path = os.path.join(out_dir, f"clip_{i + 1}.mp4")
        vf_final = vf
        if sub_name:
            estilo_sub = ("FontSize=20,PrimaryColour=&HFFFFFF,"
                          "OutlineColour=&H000000,Outline=2,Alignment=2,MarginV=70")
            vf_final = vf + f",subtitles={sub_name}:force_style='{estilo_sub}'"
        extra_ts = ["-copyts"] if sub_name else []
        if watermark_image:
            # La imagen de marca de agua la sube el usuario del programa.
            filter_complex = (
                f"[0:v]{vf_final}[base];"
                f"[1:v]scale={_ancho_marca(w, watermark_frac)}:-1,format=rgba[marca];"
                "[base][marca]overlay=(W-w)/2:H-h-40[out]"
            )
            limite = ["-to", str(start + clip_seconds)] if sub_name else ["-t", str(clip_seconds)]
            cmd = [
                FFMPEG, "-y",
                "-ss", f"{start:.2f}", *extra_ts,
                "-i", input_path,
                "-i", watermark_image,
                *limite,
                "-filter_complex", filter_complex,
                "-map", "[out]", "-map", "0:a?",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
                "-c:a", "aac", "-b:a", "160k",
                out_path,
            ]
        else:
            limite = ["-to", str(start + clip_seconds)] if sub_name else ["-t", str(clip_seconds)]
            cmd = [
                FFMPEG, "-y",
                "-ss", f"{start:.2f}", *extra_ts,
                "-i", input_path,
                *limite,
                "-vf", vf_final,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
                "-c:a", "aac", "-b:a", "160k",
                out_path,
            ]
        _run(cmd, cwd=out_dir if sub_name else None)
        clips.append(out_path)
        if progress:
            progress(30 + int(70 * (i + 1) / len(starts)))
    return _aplicar_patrocinio_a_clips(clips, patrocinio)


# ---------- Vistas previas dibujadas y ángulos de Podcast (1.11) ----------
# Las vistas previas se DIBUJAN al momento con Pillow (sin necesidad de
# tener un video descargado): un muñequito simple en el cuadrito de la
# cámara (Gamer) y los ángulos del Podcast con sus muñequitos, para que
# el usuario VEA cómo queda antes de producir, no solo letras.

ANGULOS_PODCAST = {
    "mitad": "Dos personas · mitad y mitad",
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
    """
    from PIL import Image, ImageDraw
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
                  else "Horizontal · YouTube")
    _etiqueta(d, R(36), R(36),
              f"Podcast · Calidad {calidad_txt} · {orient_txt}",
              size=R(44))
    hablando = 0 if angulo == "mitad" else 2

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
    elif angulo == "mitad":  # vertical: una arriba y otra abajo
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

    _muestra_subtitulo(d, W, H - (R(190) if not vertical else R(300)),
                       resaltada=2)
    _muestra_marca(d, W / 2, H - (R(95) if not vertical else R(150)))
    img.save(out_png)
    return out_png


def _crop_camara_seguimiento(input_path, segundo=0.0):
    """Expresión de crop para el cuadrito de la cámara, con seguimiento
    de rostro cuando se puede.

    Si OpenCV (cv2) está disponible, se saca un cuadro del video y se
    busca la cara con el detector Haar; el recorte se centra en la cara
    encontrada. Si cv2 no está o no se encuentra cara, se devuelve el
    recorte de siempre: la esquina de arriba a la derecha, que es donde
    casi siempre va la cámara en los streams. Nunca lanza error.
    """
    defecto = "crop=iw/3:ih/3:iw-iw/3:0"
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


def make_podcast_clips(input_path, out_dir, clip_seconds=30, clip_count=3,
                       angulo="mitad", watermark_image=None,
                       watermark_frac=0.20, progress=None,
                       calidad="maxima", subtitle_file=None,
                       vertical=False, patrocinio=None):
    """Modo Podcast con ÁNGULO elegible y orientación elegible.

    La orientación manda: vertical=True sale en vertical (redes
    sociales, teléfono) y vertical=False en horizontal (YouTube), con
    la misma calidad elegida en las dos (ver dims_podcast).
    Con una sola fuente de video, el ángulo se compone con recortes del
    mismo video:
    - "mitad": en horizontal, mitad izquierda y mitad derecha lado a
      lado; en vertical, mitad de arriba y mitad de abajo, una sobre
      otra (como dos personas frente a frente).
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
        starts = [best]
        candidatos = [last_start * i / (clip_count - 1) if clip_count > 1
                      else last_start / 2 for i in range(max(1, clip_count))]
        for s in candidatos:
            if len(starts) >= clip_count:
                break
            if all(abs(s - x) > clip_seconds / 2 for x in starts):
                starts.append(s)
        for s in candidatos:
            if len(starts) >= clip_count:
                break
            if all(abs(s - x) > 0.01 for x in starts):
                starts.append(s)
        starts = starts[:clip_count]

    w, h, crf = dims_podcast(calidad, vertical)
    crop_cam = _crop_camara_seguimiento(input_path, starts[0])
    inset_w = w // 3 if vertical else w // 4
    inset_h = inset_w * 9 // 16 if not vertical else inset_w * 16 // 9
    inset_h = min(inset_h, h // 3)

    sub_name = None
    if subtitle_file and os.path.isfile(subtitle_file):
        import shutil
        sub_name = "subs_podcast.srt"
        shutil.copy(subtitle_file, os.path.join(out_dir, sub_name))

    clips = []
    for i, start in enumerate(starts):
        out_path = os.path.join(out_dir, f"clip_podcast_{i + 1}.mp4")
        if angulo == "mitad" and not vertical:
            fc = (
                f"[0:v]crop=iw/2:ih:0:0,scale={w // 2}:{h}:"
                f"force_original_aspect_ratio=increase,crop={w // 2}:{h},"
                f"setsar=1[izq];"
                f"[0:v]crop=iw/2:ih:iw/2:0,scale={w // 2}:{h}:"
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
            estilo_sub = ("FontSize=20,PrimaryColour=&HFFFFFF,"
                          "OutlineColour=&H000000,Outline=2,Alignment=2,"
                          "MarginV=70")
            fc += (f";[comp]subtitles={sub_name}:"
                   f"force_style='{estilo_sub}'[consub]")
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
            "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
            "-c:a", "aac", "-b:a", "160k",
            out_path,
        ]
        _run(cmd, cwd=out_dir if sub_name else None)
        clips.append(out_path)
        if progress:
            progress(30 + int(70 * (i + 1) / len(starts)))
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
    # Zoom: entra un poco más grande (escala fija mayor + fundido);
    # el zoom continuo resultó frágil con overlay y se dejó así.
    escala = 1.4 if anim == "zoom" else 1.0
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
    cadena = f"[1:v]scale={LW}:{LH},format=rgba"
    if anim in ("suave", "zoom") and len(ventanas) == 1 \
            and not texto_cintillo:
        cadena += (f",fade=t=in:st={ini:.2f}:d=0.6:alpha=1"
                   f",fade=t=out:st={max(ini, fin - 0.6):.2f}:d=0.6:alpha=1")
    cadena += "[logo]"
    if texto_cintillo:
        # El cintillo entra por la derecha y cruza la pantalla.
        x_expr = f"W-mod((t-{ini:.2f})*220,{W + LW})"
        y_expr = str(H - LH - 20)
    elif anim == "izquierda":
        # Entra deslizándose desde la izquierda hasta su esquina y,
        # al terminar su tiempo, sale deslizándose hacia la derecha.
        entra_x = f"-w+({X}+w)*(t-{ini:.2f})/0.7"
        sale_x = f"{X}+(W-{X})*(t-{max(ini, fin - 0.7):.2f})/0.7"
        x_expr = (f"if(lt(t,{ini + 0.7:.2f}),{entra_x},"
                  f"if(gt(t,{fin - 0.7:.2f}),{sale_x},{X}))")
        x_expr = f"if(lt(t,{fin:.2f}),{x_expr},{X})"
        y_expr = str(Y)
    elif anim == "sube":
        # Sube desde abajo hasta su esquina y, al terminar su
        # tiempo, se va subiendo hasta salir por arriba.
        entra_y = f"H-(H-{Y})*(t-{ini:.2f})/0.7"
        sale_y = f"{Y}-({Y}+h)*(t-{max(ini, fin - 0.7):.2f})/0.7"
        y_expr = (f"if(lt(t,{ini + 0.7:.2f}),{entra_y},"
                  f"if(gt(t,{fin - 0.7:.2f}),{sale_y},{Y}))")
        y_expr = f"if(lt(t,{fin:.2f}),{y_expr},{Y})"
        x_expr = str(X)
    elif anim == "desliza":
        # Entra deslizándose desde fuera de su esquina en 0.7 s.
        if "derecha" in pos:
            x_expr = (f"if(lt(t,{ini + 0.7:.2f}),"
                      f"W-(W-{X})*(t-{ini:.2f})/0.7,{X})")
        else:
            x_expr = (f"if(lt(t,{ini + 0.7:.2f}),"
                      f"-w+({X}+w)*(t-{ini:.2f})/0.7,{X})")
        if "abajo" in pos:
            y_expr = (f"if(lt(t,{ini + 0.7:.2f}),"
                      f"H-(H-{Y})*(t-{ini:.2f})/0.7,{Y})")
        else:
            y_expr = (f"if(lt(t,{ini + 0.7:.2f}),"
                      f"-h+({Y}+h)*(t-{ini:.2f})/0.7,{Y})")
        # En las ventanas repetidas entra ya colocado (sin deslizar).
        x_expr = f"if(lt(t,{fin:.2f}),{x_expr},{X})"
        y_expr = f"if(lt(t,{fin:.2f}),{y_expr},{Y})"
    else:
        x_expr, y_expr = str(X), str(Y)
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
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-c:a", "copy",
        "-t", f"{dur:.2f}",
        tmp_path,
    ]
    try:
        _run(cmd)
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


def rect_zona_camara(src_w, src_h):
    """Zona de la cámara en el video fuente: la misma que recorta el
    motor al producir (esquina superior derecha, mitad x mitad)."""
    return (src_w // 2, 0, src_w // 2, src_h // 2)


def make_real_preview(video_path, out_png):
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
    fx, fy, fw, fh = rect_zona_camara(W, H)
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
