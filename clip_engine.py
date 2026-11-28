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


def download_video(url, out_dir, progress=None):
    """
    Descarga el video completo de un link (YouTube, TikTok, Kick, etc.)
    usando yt-dlp. Devuelve la ruta del archivo descargado.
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


def make_clips(input_path, out_dir, clip_seconds=30, clip_count=3,
               vertical=True, watermark="", progress=None):
    """
    Corta el video en clips repartidos por todo el video.
    - vertical=True  -> 1080x1920 (Reels/TikTok), recorte central a pantalla completa
    - vertical=False -> 1920x1080
    - watermark: texto que se dibuja abajo en cada clip (tu nombre o tu marca)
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
    if watermark:
        vf += (
            f",drawtext=text='{_escape_drawtext(watermark)}':"
            "fontcolor=white:fontsize=44:borderw=2:bordercolor=black:"
            "x=(w-text_w)/2:y=h-text_h-40"
        )

    clips = []
    for i, start in enumerate(starts):
        out_path = os.path.join(out_dir, f"clip_{i + 1}.mp4")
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
