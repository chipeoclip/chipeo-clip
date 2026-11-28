# -*- coding: utf-8 -*-
"""
Fruti Novela — motor de producción de videos (ChipeoClip).

Toma un guion con líneas "PERSONAJE: diálogo" y produce un video vertical
MP4 por capítulo: frutas animadas dibujadas con PIL a la resolución pedida
(la fresa, el banana, la naranja y genéricos), boca que se mueve al hablar,
rebote suave, subtítulos grandes estilo podcast con la palabra actual
resaltada en amarillo y voces en español con edge-tts.

Calidades: "1080" = 1080x1920, "2k" = 1440x2560, "4k" = 2160x3840.
Los dibujos se renderizan a la resolución pedida (no se reescala un video
chico): todo el dibujo se escala desde una base de 1080 de ancho.

INTEGRACIÓN AL BUILD DE WINDOWS (hecha en la versión 1.9):
chipeoclip.py importa este módulo arriba, build-windows.yml instala
`pyinstaller yt-dlp pillow edge-tts` y el comando de PyInstaller lleva
`--collect-all edge_tts`. Las voces de edge-tts necesitan internet en la
PC del usuario al momento de producir el video; si edge-tts falla, el
motor usa el respaldo de Google TTS (también necesita internet).
"""

import asyncio
import math
import os
import re
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw, ImageFont

CALIDADES = {
    "720": (720, 1280),
    "hd": (720, 1280),
    "1080": (1080, 1920),
    "fullhd": (1080, 1920),
    "2k": (1440, 2560),
    "4k": (2160, 3840),
}

FPS = 15
PAUSA_ENTRE_LINEAS = 0.5
COLA_FINAL_SEG = 2.3  # tarjetita de "Continuará..." al final, en silencio

VOCES = {
    "FRESA": "es-MX-DaliaNeural",      # femenina
    "BANANA": "es-MX-JorgeNeural",     # masculina
    "NARANJA": "es-ES-ElviraNeural",   # femenina, otro tono
    "PIÑA": "es-MX-BeatrizNeural",
    "MELON": "es-ES-AlvaroNeural",
    "MELÓN": "es-ES-AlvaroNeural",
}
VOZ_DEFECTO = ["es-MX-DaliaNeural", "es-ES-AlvaroNeural",
               "es-ES-ElviraNeural", "es-MX-JorgeNeural"]

_FUENTES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "C:\\Windows\\Fonts\\arialbd.ttf",
    "C:\\Windows\\Fonts\\segoeuib.ttf",
]


def _fuente(size):
    for ruta in _FUENTES:
        if os.path.isfile(ruta):
            try:
                return ImageFont.truetype(ruta, int(size))
            except Exception:
                pass
    return ImageFont.load_default()


# ---------------------------------------------------------------- guion
_RE_LINEA = re.compile(r"^([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ ]{1,20}):\s*(.+)$")


def parse_guion(texto):
    """Devuelve (titulo, [(personaje, dialogo), ...])."""
    titulo = ""
    dialogos = []
    for cruda in texto.splitlines():
        linea = cruda.strip()
        if not linea:
            continue
        if not titulo and "—" in linea and not dialogos:
            titulo = linea
            continue
        if linea.lower().startswith(("personajes", "duración", "duracion",
                                     "continuará", "continuara")):
            continue
        m = _RE_LINEA.match(linea)
        if m:
            dialogos.append((m.group(1).strip(), m.group(2).strip()))
    return titulo, dialogos


# ---------------------------------------------------------------- audio
async def _tts_async(texto, voz, salida):
    import edge_tts
    # Si el entorno define un proxy HTTPS (ej. esta VM), edge-tts lo necesita
    # explícito; en la PC del usuario normalmente no hay proxy y va directo.
    proxy = (os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
             or os.environ.get("HTTPS_proxy") or None)
    kwargs = {"proxy": proxy} if proxy else {}
    com = edge_tts.Communicate(texto, voz, rate="-12%", **kwargs)
    await com.save(salida)


# --- Respaldo de voces -------------------------------------------------------
# edge-tts habla por websocket (wss). En esta VM el proxy de salida rompe el
# "upgrade" del websocket y edge-tts no puede conectar; en una PC normal con
# internet directo sí funciona. Si edge-tts falla, se usa el TTS público de
# Google Translate (HTTPS normal) y cada personaje se distingue subiendo o
# bajando el tono (pitch) con ffmpeg: Fresa agudo, Banana grave, Naranja más
# agudo y rápido. El motor prueba edge-tts primero en cada línea.
_PITCH = {"FRESA": 1.15, "BANANA": 0.82, "NARANJA": 1.30,
          "PIÑA": 1.05, "MELON": 0.90, "MELÓN": 0.90}


def _tts_google(texto, salida):
    import urllib.parse
    import urllib.request
    # trocear en pedazos de <=180 caracteres por frases
    pedazos, actual = [], ""
    for parte in re.split(r"(?<=[.!?…])\s+", texto):
        if len(actual) + len(parte) + 1 <= 180:
            actual = (actual + " " + parte).strip()
        else:
            if actual:
                pedazos.append(actual)
            actual = parte
    if actual:
        pedazos.append(actual)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler())
    partes_mp3 = []
    for i, pedazo in enumerate(pedazos):
        url = ("https://translate.google.com/translate_tts?ie=UTF-8&"
               + urllib.parse.urlencode(
                   {"q": pedazo, "tl": "es", "client": "tw-ob",
                    "ttsspeed": "0.65"}))
        req = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0)"})
        with opener.open(req, timeout=30) as r:
            datos = r.read()
        if len(datos) < 800:
            raise RuntimeError("Google TTS devolvió un audio vacío.")
        ruta = salida + f".parte{i}.mp3"
        with open(ruta, "wb") as f:
            f.write(datos)
        partes_mp3.append(ruta)
    if len(partes_mp3) == 1:
        os.replace(partes_mp3[0], salida)
    else:
        lista = salida + ".lista.txt"
        with open(lista, "w", encoding="utf-8") as f:
            for p in partes_mp3:
                f.write(f"file '{p}'\n")
        subprocess.run([_ffmpeg(), "-y", "-v", "error", "-f", "concat",
                        "-safe", "0", "-i", lista, "-c", "copy", salida],
                       check=True)


def _ruta_bin(nombre):
    """Busca ffmpeg/ffprobe: primero dentro del programa (.exe, _MEIPASS),
    luego junto al ejecutable o a este archivo, y por último en el PATH.
    Igual que clip_engine._ruta_bin, para que el motor funcione dentro
    del .exe donde ffmpeg.exe no está en el PATH."""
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


def _duracion(ruta, ffmpeg_dir=None):
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", ruta],
        capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def _ffmpeg():
    return FFMPEG


def generar_voces(dialogos, tmp):
    """Genera un wav por línea y devuelve [(personaje, texto, dur, wav)]."""
    os.makedirs(tmp, exist_ok=True)
    segmentos = []
    voces_extra = {}
    for i, (personaje, texto) in enumerate(dialogos):
        voz = VOCES.get(personaje)
        if voz is None:
            if personaje not in voces_extra:
                voces_extra[personaje] = VOZ_DEFECTO[
                    len(voces_extra) % len(VOZ_DEFECTO)]
            voz = voces_extra[personaje]
        mp3 = os.path.join(tmp, f"linea_{i:03d}.mp3")
        filtro = None
        try:
            asyncio.run(_tts_async(texto, voz, mp3))
            if not os.path.isfile(mp3) or os.path.getsize(mp3) < 800:
                raise RuntimeError("edge-tts devolvió un audio vacío.")
        except Exception:
            # Respaldo: Google TTS con tono propio por personaje. Habla
            # rápido, así que se alarga con atempo para un ritmo de novela
            # (~1 minuto por capítulo con este guion).
            _tts_google(texto, mp3)
            partes_filtro = []
            factor = _PITCH.get(personaje, 1.0)
            if factor != 1.0:
                partes_filtro.append(
                    f"asetrate=44100*{factor},aresample=44100,"
                    f"atempo={1.0 / factor:.4f}")
            partes_filtro.append("atempo=0.58")
            filtro = ",".join(partes_filtro)
        wav = os.path.join(tmp, f"linea_{i:03d}.wav")
        cmd = [_ffmpeg(), "-y", "-v", "error", "-i", mp3]
        if filtro:
            cmd += ["-af", filtro]
        cmd += ["-ar", "44100", "-ac", "1", wav]
        subprocess.run(cmd, check=True)
        segmentos.append((personaje, texto, _duracion(wav), wav))
    return segmentos


def armar_audio(segmentos, tmp):
    """Une los wav con pausas cortas en un solo audio.wav."""
    silencio = os.path.join(tmp, "silencio.wav")
    subprocess.run([_ffmpeg(), "-y", "-v", "error", "-f", "lavfi",
                    "-i", "anullsrc=r=44100:cl=mono", "-t",
                    str(PAUSA_ENTRE_LINEAS), silencio], check=True)
    cola = os.path.join(tmp, "cola.wav")
    subprocess.run([_ffmpeg(), "-y", "-v", "error", "-f", "lavfi",
                    "-i", "anullsrc=r=44100:cl=mono", "-t",
                    str(COLA_FINAL_SEG), cola], check=True)
    lista = os.path.join(tmp, "lista.txt")
    with open(lista, "w", encoding="utf-8") as f:
        for i, (_, _, _, wav) in enumerate(segmentos):
            f.write(f"file '{wav}'\n")
            if i < len(segmentos) - 1:
                f.write(f"file '{silencio}'\n")
        f.write(f"file '{cola}'\n")
    salida = os.path.join(tmp, "audio.wav")
    subprocess.run([_ffmpeg(), "-y", "-v", "error", "-f", "concat",
                    "-safe", "0", "-i", lista, "-c", "copy", salida],
                   check=True)
    return salida


# ---------------------------------------------------------------- dibujo
def _fondo(W, H):
    """Fondo de escena: degradado cálido tipo mercado, con piso y banderines."""
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img, "RGBA")
    alto_banda = 8
    for y in range(0, H, alto_banda):
        t = y / H
        r = int(58 + 30 * t)
        g = int(30 + 60 * (1 - t))
        b = int(90 + 40 * t)
        d.rectangle([0, y, W, y + alto_banda], fill=(r, g, b))
    k = W / 1080.0
    # piso
    d.rectangle([0, H * 0.70, W, H], fill=(38, 26, 40))
    d.rectangle([0, H * 0.70, W, H * 0.70 + 6 * k], fill=(255, 190, 90))
    # banderines arriba
    colores = [(255, 99, 132), (255, 205, 86), (75, 220, 160),
               (90, 170, 255), (200, 130, 255)]
    n = 7
    for i in range(n):
        x0 = i * W / n
        x1 = (i + 1) * W / n
        d.polygon([(x0, 30 * k), (x1, 30 * k),
                   ((x0 + x1) / 2, 130 * k)], fill=colores[i % len(colores)])
    return img


def _cara(d, cx, cy, r, hablando, t, parpadeo):
    """Ojos y boca sobre el centro (cx, cy) de una fruta de radio r."""
    ex = 0.36 * r
    ey = -0.08 * r
    for s in (-1, 1):
        exx = cx + s * ex
        eyy = cy + ey
        if parpadeo:
            d.line([exx - 0.16 * r, eyy, exx + 0.16 * r, eyy],
                   fill=(30, 20, 20), width=max(2, int(0.05 * r)))
        else:
            d.ellipse([exx - 0.17 * r, eyy - 0.20 * r,
                       exx + 0.17 * r, eyy + 0.20 * r], fill=(255, 255, 255))
            d.ellipse([exx - 0.08 * r, eyy - 0.09 * r,
                       exx + 0.08 * r, eyy + 0.11 * r], fill=(25, 20, 25))
            d.ellipse([exx - 0.03 * r, eyy - 0.05 * r,
                       exx + 0.03 * r, eyy + 0.01 * r], fill=(255, 255, 255))
    my = cy + 0.34 * r
    if hablando:
        apertura = 0.10 + 0.20 * abs(math.sin(t * 11.0))
        d.ellipse([cx - 0.22 * r, my - apertura * r,
                   cx + 0.22 * r, my + apertura * r],
                  fill=(90, 25, 30), outline=(40, 10, 10),
                  width=max(2, int(0.04 * r)))
        d.ellipse([cx - 0.13 * r, my + 0.02 * r,
                   cx + 0.13 * r, my + apertura * r], fill=(230, 110, 120))
    else:
        d.arc([cx - 0.24 * r, my - 0.18 * r, cx + 0.24 * r, my + 0.16 * r],
              start=15, end=165, fill=(60, 25, 25),
              width=max(2, int(0.05 * r)))


def _fresa(d, cx, cy, r):
    d.polygon([(cx - r, cy - 0.35 * r), (cx + r, cy - 0.35 * r),
               (cx, cy + 1.25 * r)], fill=(225, 35, 55))
    d.ellipse([cx - r, cy - 1.05 * r, cx + r, cy + 0.45 * r],
              fill=(235, 45, 65))
    # semillas
    for fx in (-0.55, -0.2, 0.2, 0.55):
        for fy in (-0.55, -0.1, 0.35):
            sx, sy = cx + fx * r, cy + fy * r
            if fy == 0.35 and abs(fx) > 0.3:
                continue
            d.ellipse([sx - 0.05 * r, sy - 0.08 * r,
                       sx + 0.05 * r, sy + 0.08 * r], fill=(255, 220, 150))
    for fy in (0.75,):
        d.ellipse([cx - 0.05 * r, cy + fy * r - 0.08 * r,
                   cx + 0.05 * r, cy + fy * r + 0.08 * r],
                  fill=(255, 220, 150))
    # hojas
    for s in (-1, 0, 1):
        d.polygon([(cx + s * 0.45 * r, cy - 0.92 * r),
                   (cx + (s - 0.35) * r * 0.9, cy - 1.35 * r),
                   (cx + (s + 0.15) * r * 0.7, cy - 1.10 * r)],
                  fill=(45, 170, 80))
    d.line([cx, cy - 1.05 * r, cx + 0.12 * r, cy - 1.45 * r],
           fill=(45, 150, 70), width=max(3, int(0.09 * r)))


def _banana(d, base, cx, cy, r):
    """Banana como media luna usando una máscara."""
    capa = Image.new("RGBA", base.size, (0, 0, 0, 0))
    dc = ImageDraw.Draw(capa)
    dc.ellipse([cx - 1.15 * r, cy - 1.15 * r, cx + 1.15 * r, cy + 1.15 * r],
               fill=(250, 205, 40, 255))
    dc.ellipse([cx - 0.55 * r, cy - 1.65 * r, cx + 1.55 * r, cy + 0.45 * r],
               fill=(0, 0, 0, 0))
    # el segundo ellipse con alpha 0 no borra en RGBA draw; se usa mascara:
    mascara = Image.new("L", base.size, 0)
    dm = ImageDraw.Draw(mascara)
    dm.ellipse([cx - 1.15 * r, cy - 1.15 * r, cx + 1.15 * r, cy + 1.15 * r],
               fill=255)
    dm.ellipse([cx - 0.50 * r, cy - 1.70 * r, cx + 1.60 * r, cy + 0.40 * r],
               fill=0)
    amarillo = Image.new("RGBA", base.size, (250, 205, 40, 255))
    base.paste(amarillo, (0, 0), mascara)
    d = ImageDraw.Draw(base, "RGBA")
    d.arc([cx - 1.15 * r, cy - 1.15 * r, cx + 1.15 * r, cy + 1.15 * r],
          start=90, end=300, fill=(200, 150, 20), width=max(3, int(0.06 * r)))
    d.ellipse([cx - 1.05 * r, cy + 0.72 * r, cx - 0.82 * r, cy + 0.95 * r],
              fill=(120, 85, 30))
    return d


def _naranja(d, cx, cy, r):
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(250, 145, 25),
              outline=(215, 110, 10), width=max(3, int(0.05 * r)))
    for fx, fy in ((-0.6, -0.5), (0.55, -0.62), (-0.45, 0.6), (0.62, 0.45),
                   (0.05, -0.75)):
        d.ellipse([cx + fx * r - 3, cy + fy * r - 3,
                   cx + fx * r + 3, cy + fy * r + 3], fill=(230, 120, 15))
    d.polygon([(cx, cy - 0.95 * r), (cx + 0.55 * r, cy - 1.30 * r),
               (cx + 0.10 * r, cy - 1.22 * r)], fill=(45, 170, 80))
    d.line([cx, cy - r, cx, cy - 1.12 * r], fill=(120, 85, 30),
           width=max(3, int(0.07 * r)))


def _generica(d, cx, cy, r, nombre):
    if nombre in ("MELON", "MELÓN"):
        d.ellipse([cx - r, cy - 0.85 * r, cx + r, cy + 0.85 * r],
                  fill=(70, 180, 90), outline=(40, 130, 55),
                  width=max(3, int(0.05 * r)))
        for s in (-0.55, 0, 0.55):
            d.arc([cx + (s - 0.28) * r, cy - 0.8 * r,
                   cx + (s + 0.28) * r, cy + 0.8 * r], 270, 90,
                  fill=(45, 140, 60), width=max(2, int(0.04 * r)))
    elif nombre in ("PIÑA", "PINA"):
        d.ellipse([cx - 0.8 * r, cy - 0.9 * r, cx + 0.8 * r, cy + 1.05 * r],
                  fill=(245, 190, 45), outline=(200, 145, 20),
                  width=max(3, int(0.05 * r)))
        for s in (-1, 1):
            d.polygon([(cx, cy - 0.9 * r), (cx + s * 0.5 * r, cy - 1.5 * r),
                       (cx + s * 0.15 * r, cy - 0.95 * r)], fill=(45, 160, 75))
    else:
        d.ellipse([cx - 0.9 * r, cy - 0.9 * r, cx + 0.9 * r, cy + 0.95 * r],
                  fill=(200, 60, 160), outline=(150, 35, 120),
                  width=max(3, int(0.05 * r)))
        d.polygon([(cx + 0.1 * r, cy - 0.85 * r),
                   (cx + 0.6 * r, cy - 1.25 * r),
                   (cx + 0.2 * r, cy - 1.1 * r)], fill=(45, 170, 80))


_DIBUJOS = {"FRESA": _fresa, "NARANJA": _naranja}


def _dibujar_personaje(img, nombre, cx, cy, r, hablando, t, parpadeo):
    d = ImageDraw.Draw(img, "RGBA")
    if nombre == "BANANA":
        d = _banana(d, img, cx, cy, r)
    elif nombre in _DIBUJOS:
        _DIBUJOS[nombre](d, cx, cy, r)
    else:
        _generica(d, cx, cy, r, nombre)
    _cara(d, cx, cy, r, hablando, t, parpadeo)
    return d


# ------------------------------------------------------------- subtítulos
def _envolver(d, palabras, fuente, ancho_max):
    lineas = []
    actual = []
    for p in palabras:
        prueba = actual + [p]
        texto = " ".join(prueba)
        if d.textlength(texto, font=fuente) <= ancho_max or not actual:
            actual = prueba
        else:
            lineas.append(actual)
            actual = [p]
    if actual:
        lineas.append(actual)
    return lineas


def _subtitulo(img, texto, progreso, nombre):
    W, H = img.size
    k = W / 1080.0
    d = ImageDraw.Draw(img, "RGBA")
    y0 = int(H * 0.735)
    d.rounded_rectangle([30 * k, y0, W - 30 * k, H - 40 * k],
                        radius=int(36 * k), fill=(0, 0, 0, 165))
    fuente_nombre = _fuente(44 * k)
    d.text((60 * k, y0 + 22 * k), nombre, font=fuente_nombre,
           fill=(255, 205, 86))
    fuente = _fuente(56 * k)
    palabras = texto.split()
    lineas = _envolver(d, palabras, fuente, W - 140 * k)
    idx_actual = min(len(palabras) - 1,
                     int(progreso * len(palabras))) if palabras else 0
    y = y0 + 88 * k
    avance = int(76 * k)
    contador = 0
    for linea_palabras in lineas[:3]:
        x = 60 * k
        for p in linea_palabras:
            color = (255, 225, 60) if contador == idx_actual else (255, 255, 255)
            d.text((x, y), p, font=fuente, fill=color)
            x += d.textlength(p + " ", font=fuente)
            contador += 1
        y += avance


# ---------------------------------------------------------------- motor
def producir_capitulo(guion_texto, salida_mp4, calidad="1080",
                      titulo=""):
    """Produce el MP4 vertical de un capítulo. Devuelve dict con datos."""
    if isinstance(calidad, (tuple, list)):
        W, H = int(calidad[0]), int(calidad[1])
    else:
        W, H = CALIDADES[str(calidad).lower()]
    k = W / 1080.0
    titulo_guion, dialogos = parse_guion(guion_texto)
    if not dialogos:
        raise ValueError("El guion no tiene líneas 'PERSONAJE: diálogo'.")
    titulo = titulo or titulo_guion

    with tempfile.TemporaryDirectory(prefix="fruti_") as tmp:
        segmentos = generar_voces(dialogos, tmp)
        audio = armar_audio(segmentos, tmp)

        # línea de tiempo
        tiempos = []
        t = 0.0
        for personaje, texto, dur, _ in segmentos:
            tiempos.append((personaje, texto, t, dur))
            t += dur + PAUSA_ENTRE_LINEAS
        fin_dialogos = t - PAUSA_ENTRE_LINEAS
        dur_total = fin_dialogos + COLA_FINAL_SEG

        personajes = []
        for personaje, _, _, _ in tiempos:
            if personaje not in personajes:
                personajes.append(personaje)
        # posiciones: hasta 3 visibles a la vez (los que hablan en escena)
        fondo = _fondo(W, H)
        fuente_titulo = _fuente(46 * k)

        cmd = [_ffmpeg(), "-y", "-v", "error", "-f", "rawvideo",
               "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
               "-i", "-", "-i", audio, "-c:v", "libx264", "-preset",
               "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "160k", "-t", f"{dur_total:.2f}",
               salida_mp4]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        try:
            total_frames = int(dur_total * FPS)
            for f in range(total_frames):
                tf = f / FPS
                img = fondo.copy()
                d = ImageDraw.Draw(img, "RGBA")
                if titulo:
                    tt = titulo if len(titulo) <= 52 else titulo[:52] + "…"
                    fuente_t = fuente_titulo
                    tam = 46 * k
                    while (d.textlength(tt, font=fuente_t) > W - 70 * k
                           and tam > 20 * k):
                        tam -= 4 * k
                        fuente_t = _fuente(tam)
                    ancho_t = d.textlength(tt, font=fuente_t)
                    d.text(((W - ancho_t) / 2, 150 * k), tt,
                           font=fuente_t, fill=(255, 240, 200))
                if tf >= fin_dialogos + 0.3:
                    # tarjetita final: "Continuará..."
                    fuente_fin = _fuente(105 * k)
                    texto_fin = "Continuará..."
                    ancho_fin = d.textlength(texto_fin, font=fuente_fin)
                    d.text(((W - ancho_fin) / 2, H * 0.44), texto_fin,
                           font=fuente_fin, fill=(255, 225, 120))
                    fuente_mini = _fuente(44 * k)
                    mini = "· FRUTI NOVELA ·"
                    ancho_mini = d.textlength(mini, font=fuente_mini)
                    d.text(((W - ancho_mini) / 2, H * 0.44 - 90 * k),
                           mini, font=fuente_mini, fill=(255, 255, 255))
                    proc.stdin.write(img.tobytes())
                    continue
                # segmento actual
                actual = None
                for personaje, texto, inicio, dur in tiempos:
                    if inicio <= tf < inicio + dur:
                        actual = (personaje, texto, inicio, dur)
                        break
                hablante = actual[0] if actual else None
                # reparto visible: hablante al centro + hasta 2 acompañantes
                visibles = []
                if hablante:
                    visibles.append(hablante)
                for p in personajes:
                    if p not in visibles and len(visibles) < 3:
                        visibles.append(p)
                posiciones = {1: [(0.50, 0.47)],
                              2: [(0.30, 0.47), (0.72, 0.47)],
                              3: [(0.20, 0.47), (0.50, 0.44), (0.80, 0.47)]}
                pos = posiciones[len(visibles)]
                # el hablante siempre va al centro si hay 3 en escena
                orden = list(visibles)
                if hablante and len(orden) == 3:
                    otros = [p for p in orden if p != hablante]
                    orden = [otros[0], hablante, otros[1]]
                for (px, py), nombre_p in zip(pos, orden):
                    es = (nombre_p == hablante)
                    r = (165 if es else 130) * k
                    rebote = math.sin(tf * (4.2 if es else 2.0) +
                                      len(nombre_p)) * (9 if es else 5) * k
                    cx, cy = px * W, py * H + rebote
                    parpadeo = (int(tf * 2 + len(nombre_p)) % 7 == 0)
                    _dibujar_personaje(img, nombre_p, cx, cy, r, es,
                                       tf, parpadeo)
                    dn = ImageDraw.Draw(img, "RGBA")
                    fuente_n = _fuente(38 * k)
                    ancho_n = dn.textlength(nombre_p.title(),
                                            font=fuente_n)
                    dn.rounded_rectangle(
                        [cx - ancho_n / 2 - 16 * k, cy + 1.55 * r,
                         cx + ancho_n / 2 + 16 * k, cy + 1.55 * r + 56 * k],
                        radius=int(24 * k),
                        fill=(0, 0, 0, 150) if not es else (120, 70, 0, 190))
                    dn.text((cx - ancho_n / 2, cy + 1.55 * r + 6 * k),
                            nombre_p.title(), font=fuente_n,
                            fill=(255, 255, 255))
                if actual:
                    personaje, texto, inicio, dur = actual
                    _subtitulo(img, texto, (tf - inicio) / dur, personaje)
                proc.stdin.write(img.tobytes())
        finally:
            proc.stdin.close()
            proc.wait()
        if proc.returncode != 0:
            raise RuntimeError("ffmpeg falló al renderizar el video.")

    return {"salida": salida_mp4, "ancho": W, "alto": H,
            "duracion_seg": round(dur_total, 2),
            "lineas": len(dialogos)}


def main():
    if len(sys.argv) < 3:
        print("Uso: python fruti_engine.py <guion.txt> <salida.mp4> "
              "[1080|2k|4k]")
        return 2
    with open(sys.argv[1], encoding="utf-8") as f:
        guion = f.read()
    calidad = sys.argv[3] if len(sys.argv) > 3 else "1080"
    info = producir_capitulo(guion, sys.argv[2], calidad)
    print(info)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
