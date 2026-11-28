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


def _run(cmd, progress=None, progress_value=None):
    """Ejecuta un comando y lanza error si falla."""
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-1500:] if result.stderr else "Error desconocido")
    if progress and progress_value is not None:
        progress(progress_value)
    return result


def video_duration_seconds(path):
    """Devuelve la duracion del video en segundos (float)."""
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError("No se pudo leer el video. Revisa que FFmpeg este instalado.")
    return float(result.stdout.strip())


def download_video(url, out_dir, progress=None, live_from_start=False):
    """
    Descarga el video completo de un link (YouTube, TikTok, Kick, etc.)
    usando yt-dlp. Devuelve la ruta del archivo descargado.
    Con live_from_start=True (modo En vivo) baja la transmisión desde
    el principio, como se usa para los en vivo de YouTube.
    """
    os.makedirs(out_dir, exist_ok=True)
    out_template = os.path.join(out_dir, "video_completo.%(ext)s")
    if progress:
        progress(5)
    try:
        import yt_dlp
    except ImportError:
        raise RuntimeError("Falta yt-dlp. Instálalo con: pip install yt-dlp")
    opciones = {
        "format": "bv*+ba/b",
        "merge_output_format": "mp4",
        "outtmpl": out_template,
        "quiet": True,
        "no_warnings": True,
        "live_from_start": live_from_start,
    }
    try:
        with yt_dlp.YoutubeDL(opciones) as ydl:
            ydl.download([url])
    except Exception as e:
        raise RuntimeError("No se pudo descargar el video. Revisa el link.\n" + str(e))
    for name in os.listdir(out_dir):
        if name.startswith("video_completo."):
            if progress:
                progress(30)
            return os.path.join(out_dir, name)
    raise RuntimeError("La descarga termino pero no se encontro el archivo.")


def _escape_drawtext(text):
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


def make_gamer_clips(input_path, out_dir, clip_seconds=30, clip_count=3,
                     cam_position="arriba", watermark_image=None, progress=None):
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

    y_cam = "30" if cam_position == "arriba" else "H-h-30"
    clips = []
    for i, start in enumerate(starts):
        out_path = os.path.join(out_dir, f"clip_gamer_{i + 1}.mp4")
        filter_complex = (
            "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,setsar=1[base];"
            "[0:v]crop=iw/3:ih/3:iw-iw/3:0,scale=360:360,setsar=1[cam];"
            f"[base][cam]overlay=(W-w)/2:{y_cam}[concam]"
        )
        if watermark_image:
            filter_complex += (
                ";[1:v]scale=240:-1,format=rgba[marca];"
                "[concam][marca]overlay=(W-w)/2:H-h-40[out]"
            )
            inputs = ["-i", input_path, "-i", watermark_image]
        else:
            filter_complex += ";[concam]null[out]"
            inputs = ["-i", input_path]
        cmd = [
            "ffmpeg", "-y",
            "-ss", f"{start:.2f}",
            *inputs,
            "-t", str(clip_seconds),
            "-filter_complex", filter_complex,
            "-map", "[out]", "-map", "0:a?",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-c:a", "aac", "-b:a", "160k",
            out_path,
        ]
        _run(cmd)
        clips.append(out_path)
        if progress:
            progress(int((i + 1) / max(1, len(starts)) * 100))
    return clips


def make_clips(input_path, out_dir, clip_seconds=30, clip_count=3,
               vertical=True, watermark_image=None, progress=None):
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
    if total <= clip_seconds:
        starts = [0]
        clip_count = 1
    else:
        # Reparte los inicios de los clips por todo el video
        last_start = total - clip_seconds
        if clip_count <= 1:
            starts = [last_start / 2]
        else:
            starts = [last_start * i / (clip_count - 1) for i in range(clip_count)]

    if vertical:
        w, h = 1080, 1920
    else:
        w, h = 1920, 1080

    vf = (
        f"scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h},setsar=1"
    )

    clips = []
    for i, start in enumerate(starts):
        out_path = os.path.join(out_dir, f"clip_{i + 1}.mp4")
        if watermark_image:
            # La imagen de marca de agua la sube el usuario del programa.
            filter_complex = (
                f"[0:v]{vf}[base];"
                "[1:v]scale=240:-1,format=rgba[marca];"
                "[base][marca]overlay=(W-w)/2:H-h-40[out]"
            )
            cmd = [
                "ffmpeg", "-y",
                "-ss", f"{start:.2f}",
                "-i", input_path,
                "-i", watermark_image,
                "-t", str(clip_seconds),
                "-filter_complex", filter_complex,
                "-map", "[out]", "-map", "0:a?",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                "-c:a", "aac", "-b:a", "160k",
                out_path,
            ]
        else:
            cmd = [
                "ffmpeg", "-y",
                "-ss", f"{start:.2f}",
                "-i", input_path,
                "-t", str(clip_seconds),
                "-vf", vf,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                "-c:a", "aac", "-b:a", "160k",
                out_path,
            ]
        _run(cmd)
        clips.append(out_path)
        if progress:
            progress(30 + int(70 * (i + 1) / len(starts)))
    return clips
