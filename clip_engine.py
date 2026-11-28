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
                     cam_position="arriba", watermark_image=None, progress=None,
                     calidad="maxima"):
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
    cam_w = max(180, gw // 3)
    marca_w = max(120, gw // 5)
    y_cam = "30" if cam_position == "arriba" else "H-h-30"
    clips = []
    for i, start in enumerate(starts):
        out_path = os.path.join(out_dir, f"clip_gamer_{i + 1}.mp4")
        filter_complex = (
            f"[0:v]scale={gw}:{gh}:force_original_aspect_ratio=increase,"
            f"crop={gw}:{gh},setsar=1[base];"
            f"[0:v]crop=iw/3:ih/3:iw-iw/3:0,scale={cam_w}:{cam_w},setsar=1[cam];"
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
    return clips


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
                      calidad="maxima", watermark_image=None, progress=None):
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
            estilo_fc + ";[1:v]scale=" + str(max(120, w // 5)) + ":-1,format=rgba[marca];"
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
               vertical=True, watermark_image=None, progress=None,
               calidad="maxima", subtitle_file=None):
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
                f"[1:v]scale={max(120, w // 5)}:-1,format=rgba[marca];"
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
    return clips
