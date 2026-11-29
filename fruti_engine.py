# -*- coding: utf-8 -*-
"""
Fruti Novela — motor de producción de videos (ChipeoClip).

Toma un guion con líneas "PERSONAJE: diálogo" y produce un video vertical
MP4 por capítulo, con voces en español por personaje (edge-tts; respaldo
Google TTS) y subtítulos grandes estilo podcast con la palabra actual
resaltada en amarillo.

ESTILO VISUAL (1.23, formato investigado de las Fruti Novelas
que pegan millones — ver research_notes/fruti-novelas-formatos):
- estilo="animado" (POR DEFECTO desde 1.23): el capítulo se
  planifica en 8 escenas de ~8 s (~64 s), gancho con el
  conflicto en los primeros 3 s, giro al ~60 %, cliffhanger
  final en silencio con «Continuará…» + pregunta, subtítulos
  karaoke con la palabra activa en amarillo, una voz fija por
  personaje y personajes 3D tipo Pixar de cuerpo completo con
  cabeza de fruta. El MOVIMIENTO es real, con dos vías:
  (a) si el usuario configura su clave de video en
  fruti_realista.json, cada escena se genera como CLIP DE
  VIDEO con IA (boca y gestos del propio generador);
  (b) sin clave, animación local de marionetas: los personajes
  (fichas recortadas) se mueven cuadro a cuadro sobre la placa
  del escenario — entran, gesticulan según la emoción, la boca
  sigue la envolvente de su voz, hay lágrimas animadas y
  punch-in en el giro. NADA de foto quieta con zoom.
- estilo="realista" (motor 1.16, LEGADO): cada línea de diálogo se ilustra
  con una imagen REALISTA tipo render 3D de película (frutas con
  cuerpo, ropa y expresiones, escena con ambiente y luz cálida
  cinematográfica), generada por internet con el proveedor
  intercambiable de abajo (ver "Escenas realistas"). La imagen se
  anima con movimiento suave de cámara (zoom/pan, Ken Burns) y el
  subtítulo va directo sobre la imagen, grande, con la palabra
  actual en amarillo — igual que la foto de referencia.
- estilo="clasico": el dibujo vectorial con PIL de antes (frutas
  dibujadas, boca que se mueve). Queda SOLO como respaldo: si una
  escena realista no se puede generar (sin internet, proveedor
  caído), ESA línea sale en clásico y el capítulo no se cae.

Calidades: "1080" = 1080x1920, "2k" = 1440x2560, "4k" = 2160x3840.
Las escenas realistas llegan del proveedor en ~576x1024 y se
ajustan (cover) a la resolución pedida; a 2K/4K se ven más suaves
que un render nativo — es el límite del proveedor gratuito.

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
import time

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
# Formato clásico: «PERSONAJE: diálogo» o «PERSONAJE
# (acotación): diálogo».
_RE_LINEA = re.compile(
    r"^([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ ]{1,20})(?:\s*\([^)]*\))?\s*:\s*(.+)$")
# Formato detallado del dueño: «DIÁLOGO — PERSONAJE
# (acotación):» y el texto, citado, en la línea siguiente
# (la atribución puede partirse en dos líneas).
_RE_DIALOGO = re.compile(r"^DI[ÁA]LOGO\s*[—-]\s*(.+)$",
                         re.IGNORECASE)


# Hablantes que NO son personajes: son ACOTACIONES del
# guion (dónde es la escena, qué plano, qué música suena).
# En el capítulo que el dueño probó con la 1.23, esas
# líneas se NARRABAN como si fueran diálogo («Sala de una
# casa, de día», «Plano medio de los dos», «Música
# dramática sube» salían en voz y en el karaoke). Desde
# la 1.24 las acotaciones NUNCA se hablan ni se
# subtitulan: solo el diálogo de los personajes.
_ACOTACIONES = {
    "ESCENA", "PLANO", "MUSICA", "SONIDO", "CAMARA", "SALA",
    "INTERIOR", "EXTERIOR", "FONDO", "AMBIENTE", "LUZ",
    "TITULO", "NOTA", "ACOTACION", "DESCRIPCION", "ACCION",
    "EFECTO", "TRANSICION", "AMBIENTACION", "DECORADO",
    "LUGAR", "SUBTITULO", "TEXTO", "CABEZA", "CUERPO",
    "VOZ", "BOCA", "FORMATO", "ESTILO", "DURACION",
    "PERSONAJES", "REGLAS", "ACOTACIONES", "MIRADAS",
    "REACCION", "CIERRE", "NOMBRE", "EDAD", "ROPA",
}


def _sin_acentos(s):
    import unicodedata
    return "".join(
        c for c in unicodedata.normalize("NFD", s)
        if unicodedata.category(c) != "Mn")


def _es_acotacion(personaje):
    """True si el «hablante» de la línea es en realidad
    una acotación del guion y no un personaje."""
    p = _sin_acentos(personaje.upper()).strip()
    if not p:
        return True
    if p in _ACOTACIONES:
        return True
    palabras = p.split(" ")
    # «ESCENA 1», «PLANO MEDIO», «MUSICA DE FONDO»…: la
    # primera palabra manda.
    if palabras[0] in _ACOTACIONES:
        return True
    # Un personaje tiene nombre corto (1-3 palabras); una
    # cabecera de guion («TEXTO FINAL EN PANTALLA») no.
    if len(palabras) > 3:
        return True
    return False


def _limpiar_dialogo(texto):
    """El texto que SÍ se dice: fuera acotaciones entre
    paréntesis y fuera las comillas que lo envuelven en
    el guion («"..."», ««...»»)."""
    dialogo = re.sub(r"\([^)]*\)", "", texto)
    dialogo = re.sub(r"\s+", " ", dialogo).strip()
    if len(dialogo) >= 2 and (
            (dialogo[0] == '"' and dialogo[-1] == '"')
            or (dialogo[0] == "«" and dialogo[-1] == "»")
            or (dialogo[0] == "'" and dialogo[-1] == "'")):
        dialogo = dialogo[1:-1].strip()
    return dialogo


def parse_guion(texto):
    """Devuelve (titulo, [(personaje, dialogo), ...]).

    SOLO entra el DIÁLOGO de los personajes: las
    acotaciones (escena, plano, música, miradas entre
    paréntesis) guían lo visual pero jamás se narran ni
    se subtitulan (corrección 1.24). Entiende los dos
    formatos del dueño:
    - «FRESA: ¡Banana!...» (una línea por personaje);
    - el detallado: «DIÁLOGO — FRESA (riendo):» y el
      texto citado en la línea siguiente, con todas sus
      acotaciones alrededor (LUGAR:, CÁMARA:, SONIDO:,
      miradas, reacciones), que se saltan enteras."""
    titulo = ""
    dialogos = []
    pendiente = None      # personaje del «DIÁLOGO —» en curso
    atribucion = None     # atribución DIÁLOGO partida en líneas
    for cruda in texto.splitlines():
        linea = cruda.strip()
        if not linea:
            continue
        # Atribución «DIÁLOGO — ...» que sigue en la línea
        # siguiente (el «:» todavía no llegó).
        if atribucion is not None:
            atribucion += " " + linea
            if ":" not in atribucion:
                continue
            linea = atribucion
            atribucion = None
        m_dial = _RE_DIALOGO.match(linea)
        if m_dial:
            resto = m_dial.group(1)
            if ":" not in resto:
                # La atribución se partió: se sigue en la
                # próxima línea.
                atribucion = linea
                continue
            quien = resto.split(":", 1)[0]
            quien = quien.split("(", 1)[0].strip().upper()
            if quien and not _es_acotacion(quien):
                pendiente = quien
            continue
        if pendiente is not None:
            # La línea siguiente al «DIÁLOGO — X:» es SU
            # texto (normalmente citado). Si en vez de
            # texto viene otra cabecera, se cancela.
            if _RE_LINEA.match(linea) or _RE_DIALOGO.match(linea):
                pendiente = None
            else:
                dialogo = _limpiar_dialogo(linea)
                if dialogo:
                    dialogos.append((pendiente, dialogo))
                pendiente = None
                continue
        if not titulo and "—" in linea and not dialogos:
            titulo = linea
            continue
        if linea.lower().startswith(("personajes", "duración", "duracion",
                                     "continuará", "continuara")):
            continue
        m = _RE_LINEA.match(linea)
        if m:
            personaje = m.group(1).strip()
            if _es_acotacion(personaje):
                continue
            dialogo = _limpiar_dialogo(m.group(2).strip())
            if not dialogo:
                continue
            dialogos.append((personaje, dialogo))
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


# ------------------------------------------------- escenas REALISTAS
# (1.16) El estilo que el dueño aprobó: render 3D realista tipo
# película. Cada línea de diálogo se convierte en un PROMPT
# (personaje + emoción + escenario, leídos del guion) y un
# PROVEEDOR intercambiable genera la imagen:
# 1) Si el usuario configuró su propio servicio en
#    ~/ChipeoClip/fruti_realista.json
#    ({"api_url": "https://.../v1", "api_key": "...",
#      "modelo": "..."}), se usa ese (endpoint tipo OpenAI
#    /images/generations).
# 2) Si no, Pollinations (image.pollinations.ai): gratis, SIN
#    clave, verificado el 2026-11-28. Su límite gratis: 1 imagen
#    cada ~45 s por IP — el proveedor espera y reintenta solo,
#    y cada escena queda en CACHÉ (~/ChipeoClip/fruti_escenas/)
#    para no regenerarla nunca.
# Si ningún proveedor responde, obtener_escena_realista
# devuelve None y esa línea se dibuja en el estilo clásico.

_DESCRIPCION_3D = {
    "FRESA": ("an anthropomorphic strawberry woman character, "
              "glossy red skin covered in tiny seeds, green leafy "
              "hair, feminine figure wearing an elegant silky "
              "nightgown, NOT a human woman, a living fruit "
              "character"),
    "BANANA": ("an anthropomorphic banana man character, tall "
               "slim body with dark banana peel skin, wearing "
               "black pajamas, masculine figure, NOT a human "
               "man, a living fruit character"),
    "NARANJA": ("an anthropomorphic orange woman character, "
                "bright orange skin, curly green leaf hair, "
                "wearing a pretty dress, NOT a human woman, a "
                "living fruit character"),
    "PIÑA": ("an anthropomorphic pineapple woman character, "
             "golden spiky skin, green crown leaves hair, "
             "wearing a tropical dress, NOT a human woman, a "
             "living fruit character"),
    "MELON": ("an anthropomorphic melon man character, round "
              "green striped body, wearing a shirt, NOT a human "
              "man, a living fruit character"),
    "MELÓN": ("an anthropomorphic melon man character, round "
              "green striped body, wearing a shirt, NOT a human "
              "man, a living fruit character"),
}

_ESCENARIOS_3D = (
    (("cama", "cuarto", "dormir", "durmiendo", "almohada",
      "noche", "acostad"), "a cozy bedroom at night, bed with "
     "pillows, warm lamp light, curtains"),
    (("cocina", "cocinar", "comida", "desayuno", "café", "cafe"),
     "a warm kitchen in the morning, table with breakfast"),
    (("sala", "sofá", "sofa", "televisión", "television"),
     "a cozy living room, sofa, warm evening light"),
    (("calle", "parque", "caminando", "fuera"),
     "a quiet street at golden hour, warm sunlight"),
    (("oficina", "trabajo", "computadora"),
     "a small home office, desk and warm lamp light"),
)
_ESCENARIO_DEFECTO_3D = ("a cozy bedroom, bed with pillows, "
                         "warm lamp light, cinematic interior")


def _emocion_3d(texto):
    """Emoción/expresión según la línea del guion (heurística
    simple y honesta: signos y palabras clave del drama)."""
    t = " " + texto.lower() + " "
    if "!" in texto or "¡" in texto:
        return ("angry confrontational expression, arms crossed, "
                "intense eye contact, dramatic tension")
    if "perfume" in t or "otra" in t or "otro" in t \
            or "mentira" in t or "secreto" in t:
        return ("jealous suspicious expression, arms crossed, "
                "dramatic confrontation")
    if "?" in texto:
        return ("surprised questioning expression, raised "
                "eyebrows, dramatic look")
    if any(p in t for p in (" amor ", "quiero", "beso",
                            "perdón", "perdon", "lo siento")):
        return ("emotional tender expression, teary eyes, "
                "romantic drama mood")
    if any(p in t for p in ("jaja", "feliz", "bien")):
        return "happy smiling expression, warm friendly mood"
    return ("serious dramatic expression, soap opera tension, "
            "looking at the other character")


def _escenario_3d(texto):
    t = texto.lower()
    for claves, escenario in _ESCENARIOS_3D:
        if any(c in t for c in claves):
            return escenario
    return _ESCENARIO_DEFECTO_3D


def prompt_escena_realista(personaje, texto, otros=()):
    """El prompt de la escena de UNA línea: personaje con su
    descripción 3D, la emoción y el escenario que tocan, y el
    estilo de la foto de referencia del dueño."""
    desc = _DESCRIPCION_3D.get(
        personaje,
        f"an anthropomorphic {personaje.lower()} fruit "
        "character with a human-like body and clothes, NOT a "
        "human, a living fruit character")
    prompt = (
        "Photorealistic 3D animated movie render, Pixar style, "
        f"cinematic warm lighting, soap opera scene: {desc}, "
        f"{_emocion_3d(texto)}, in {_escenario_3d(texto)}, "
        "expressive realistic face, detailed skin texture, "
        "shallow depth of field, vertical composition")
    if otros:
        prompt += (f", with {' and '.join(otros)} also in the "
                   "scene reacting")
    return prompt


def _dir_escenas():
    d = os.path.join(os.path.expanduser("~"), "ChipeoClip",
                     "fruti_escenas")
    os.makedirs(d, exist_ok=True)
    return d


def _clave_escena(prompt):
    import hashlib
    return hashlib.sha1(prompt.encode("utf-8")).hexdigest()[:16]


def _config_realista():
    """Config opcional del usuario para SU servicio de
    imágenes (~/ChipeoClip/fruti_realista.json). {} si no hay."""
    import json
    ruta = os.path.join(os.path.expanduser("~"), "ChipeoClip",
                        "fruti_realista.json")
    try:
        with open(ruta, encoding="utf-8") as f:
            datos = json.load(f)
        return datos if isinstance(datos, dict) else {}
    except Exception:
        return {}


def _descargar_bytes(url, timeout=120, datos=None, headers=None):
    import urllib.request
    req = urllib.request.Request(
        url, data=datos,
        headers={"User-Agent": "ChipeoClip/1.16",
                 **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), r.status


def _proveedor_pollinations(prompt, ruta_salida, semilla=None):
    """Gratis sin clave. Devuelve True si dejó una imagen
    válida en ruta_salida. Respeta el límite gratis (1 imagen
    cada ~45 s): si el servicio pide esperar, espera y
    reintenta (hasta ~3 esperas). `semilla` permite pedir una
    variante distinta del mismo prompt (las fichas lo usan
    cuando una generación sale mala)."""
    import urllib.parse
    if semilla is None:
        semilla = int(_clave_escena(prompt)[:6], 16) % 100000
    url = ("https://image.pollinations.ai/prompt/"
           + urllib.parse.quote(prompt, safe="")
           + f"?width=720&height=1280&nologo=true&seed={semilla}")
    for _ in range(4):
        try:
            datos, _st = _descargar_bytes(url, timeout=180)
        except Exception as e:
            espera = 0
            try:
                cuerpo = e.read().decode("utf-8", "replace")
                m = re.search(r"Retry after (\d+)", cuerpo)
                if m:
                    espera = min(60, int(m.group(1)) + 3)
            except Exception:
                pass
            if espera:
                time.sleep(espera)
                continue
            return False
        if datos[:2] == b"\xff\xd8" or datos[:8].startswith(
                b"\x89PNG"):
            with open(ruta_salida, "wb") as f:
                f.write(datos)
            return True
        # Respuesta JSON de límite aunque el HTTP haya dado 200.
        try:
            texto = datos.decode("utf-8", "replace")
            m = re.search(r"Retry after (\d+)", texto)
            if m:
                time.sleep(min(60, int(m.group(1)) + 3))
                continue
        except Exception:
            pass
        return False
    return False


def _proveedor_api_config(prompt, ruta_salida):
    """Servicio PROPIO del usuario (endpoint tipo OpenAI
    /images/generations) según fruti_realista.json."""
    import base64
    import json
    cfg = _config_realista()
    api_url = (cfg.get("api_url") or "").rstrip("/")
    api_key = cfg.get("api_key") or ""
    if not api_url or not api_key:
        return False
    cuerpo = json.dumps({
        "model": cfg.get("modelo") or "dall-e-3",
        "prompt": prompt,
        "size": "1024x1792",
        "n": 1,
        "response_format": "b64_json",
    }).encode("utf-8")
    try:
        datos, _st = _descargar_bytes(
            api_url + "/images/generations", timeout=180,
            datos=cuerpo,
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {api_key}"})
        info = json.loads(datos.decode("utf-8"))
        item = (info.get("data") or [{}])[0]
        if item.get("b64_json"):
            with open(ruta_salida, "wb") as f:
                f.write(base64.b64decode(item["b64_json"]))
            return True
        if item.get("url"):
            datos2, _s2 = _descargar_bytes(item["url"],
                                           timeout=120)
            with open(ruta_salida, "wb") as f:
                f.write(datos2)
            return True
    except Exception:
        pass
    return False


def _cover_escena(img, W, H):
    """Ajusta la imagen del proveedor a WxH exactos (cover).
    Se recorta primero la franja de abajo (~6%): ahí el
    proveedor gratuito estampa su loguito, y esa zona la tapa
    el subtítulo de todos modos."""
    img = img.convert("RGB")
    w0, h0 = img.size
    img = img.crop((0, 0, w0, int(h0 * 0.94)))
    w0, h0 = img.size
    escala = max(W / w0, H / h0)
    nw, nh = max(W, int(w0 * escala + 0.5)), max(H, int(h0 * escala + 0.5))
    img = img.resize((nw, nh), Image.LANCZOS)
    x = (nw - W) // 2
    y = (nh - H) // 2
    return img.crop((x, y, x + W, y + H))


def obtener_escena_realista(personaje, texto, W, H, otros=()):
    """La imagen realista de UNA línea, lista a WxH, o None si
    ningún proveedor respondió (esa línea sale en clásico).
    Las escenas quedan en caché por prompt: regenerar el
    mismo capítulo no vuelve a pedirlas."""
    prompt = prompt_escena_realista(personaje, texto, otros)
    ruta = os.path.join(_dir_escenas(),
                        "esc_" + _clave_escena(prompt) + ".jpg")
    if not os.path.isfile(ruta):
        if not _proveedor_api_config(prompt, ruta):
            _proveedor_pollinations(prompt, ruta)
    if not os.path.isfile(ruta):
        return None
    try:
        with Image.open(ruta) as img:
            return _cover_escena(img, int(W * 1.12), int(H * 1.12))
    except Exception:
        return None


def _frame_ken_burns(base, W, H, progreso, variante=0):
    """Movimiento suave de cámara sobre la escena quieta
    (Ken Burns): zoom lento que entra o sale según la línea,
    con una deriva lateral leve. `base` viene a 1.12x."""
    bw, bh = base.size
    p = min(1.0, max(0.0, progreso))
    if variante % 2 == 0:
        frac = 0.115 - 0.075 * p      # zoom entrando
    else:
        frac = 0.04 + 0.075 * p       # zoom saliendo
    win_w = W * (1.0 + frac)
    win_h = win_w * H / W
    max_x = max(0.0, bw - win_w)
    max_y = max(0.0, bh - win_h)
    x = max_x * (0.5 + 0.35 * (p - 0.5))
    y = max_y * 0.45
    return base.crop((int(x), int(y), int(x + win_w),
                      int(y + win_h))).resize((W, H),
                                              Image.LANCZOS)


def _subtitulo_foto(img, texto, progreso):
    """Subtítulo como en la foto de referencia: directo sobre
    la imagen (sin caja ni nombre), grande, centrado abajo,
    blanco con borde, y la palabra actual en amarillo."""
    W, H = img.size
    k = W / 1080.0
    d = ImageDraw.Draw(img, "RGBA")
    fuente = _fuente(64 * k)
    palabras = texto.split()
    if not palabras:
        return
    lineas = _envolver(d, palabras, fuente, W - 120 * k)
    lineas = lineas[:3]
    idx_actual = min(len(palabras) - 1,
                     int(progreso * len(palabras)))
    avance = int(84 * k)
    y = H - 70 * k - avance * len(lineas)
    contador = 0
    for linea_palabras in lineas:
        ancho_linea = sum(
            d.textlength(p + " ", font=fuente)
            for p in linea_palabras)
        x = (W - ancho_linea) / 2
        for p in linea_palabras:
            color = (255, 225, 60) if contador == idx_actual \
                else (255, 255, 255)
            d.text((x, y), p, font=fuente, fill=color,
                   stroke_width=max(2, int(5 * k)),
                   stroke_fill=(0, 0, 0))
            x += d.textlength(p + " ", font=fuente)
            contador += 1
        y += avance


# ---------------------------------------------------------------- motor
def _producir_capitulo_legado(guion_texto, salida_mp4, calidad="1080",
                              titulo="", estilo="realista"):
    """Motor ANTERIOR (1.16): escenas realistas quietas con Ken
    Burns o dibujo clásico. Queda SOLO como respaldo interno:
    el dueño rechazó este resultado porque "son imágenes, no
    se mueve". El motor vigente es producir_capitulo() al
    final de este archivo (formato investigado, 1.23)."""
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
        # Estilo REALISTA (1.16): antes de renderizar se pide
        # la escena de CADA línea (con los demás personajes de
        # la novela también en escena). Las que no lleguen
        # (None) salen en el dibujo clásico de respaldo.
        escenas = []
        if estilo == "realista":
            for personaje, texto, _ini, _dur in tiempos:
                otros = [_DESCRIPCION_3D.get(p, p.lower())
                         for p in personajes
                         if p != personaje][:2]
                escenas.append(obtener_escena_realista(
                    personaje, texto, W, H, otros=otros))
        # posiciones: hasta 3 visibles a la vez (los que hablan en escena)
        fondo = _fondo(W, H)
        fuente_titulo = _fuente(46 * k)

        # Codificación con la GPU si la PC tiene (1.16), vía
        # el detector compartido de clip_engine; si no se
        # puede importar, libx264 de siempre.
        try:
            from clip_engine import args_encoder as _args_enc
            enc = _args_enc(18)
        except Exception:
            enc = ["-c:v", "libx264", "-preset", "veryfast",
                   "-crf", "18"]
        cmd = [_ffmpeg(), "-y", "-v", "error", "-f", "rawvideo",
               "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
               "-i", "-", "-i", audio, *enc, "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "160k", "-t", f"{dur_total:.2f}",
               salida_mp4]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        try:
            total_frames = int(dur_total * FPS)
            for f in range(total_frames):
                tf = f / FPS
                img = fondo.copy()
                # ---- Estilo REALISTA (1.16): la escena manda --
                if estilo == "realista":
                    idx_act = None
                    prog_linea = 0.0
                    for _i, (_pp, _tt, _ini, _dur) in \
                            enumerate(tiempos):
                        if _ini <= tf < _ini + _dur:
                            idx_act = _i
                            prog_linea = ((tf - _ini) / _dur
                                          if _dur else 0.0)
                            break
                    escena = None
                    variante = 0
                    prog_e = 1.0
                    if idx_act is not None:
                        escena = escenas[idx_act]
                        variante = idx_act
                        prog_e = prog_linea
                    else:
                        # Pausa entre líneas o tarjeta final:
                        # se queda la última escena ya vista.
                        for _i in range(len(escenas) - 1, -1, -1):
                            if escenas[_i] is not None \
                                    and tiempos[_i][2] <= tf:
                                escena = escenas[_i]
                                variante = _i
                                break
                    if escena is not None:
                        img = _frame_ken_burns(escena, W, H,
                                               prog_e, variante)
                        if tf >= fin_dialogos + 0.3:
                            from PIL import ImageEnhance
                            img = ImageEnhance.Brightness(
                                img).enhance(0.45)
                            d2 = ImageDraw.Draw(img, "RGBA")
                            fuente_fin = _fuente(105 * k)
                            texto_fin = "Continuará..."
                            ancho_fin = d2.textlength(
                                texto_fin, font=fuente_fin)
                            d2.text(((W - ancho_fin) / 2,
                                     H * 0.44), texto_fin,
                                    font=fuente_fin,
                                    fill=(255, 225, 120))
                            fuente_mini = _fuente(44 * k)
                            mini = "· FRUTI NOVELA ·"
                            ancho_mini = d2.textlength(
                                mini, font=fuente_mini)
                            d2.text(((W - ancho_mini) / 2,
                                     H * 0.44 - 90 * k), mini,
                                    font=fuente_mini,
                                    fill=(255, 255, 255))
                        elif idx_act is not None:
                            _subtitulo_foto(
                                img, tiempos[idx_act][1],
                                prog_linea)
                        proc.stdin.write(img.tobytes())
                        continue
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


# (El arranque como script vive al FINAL del archivo, en el
# motor 1.23; este bloque era el del motor legado.)


# ================================================================
# MOTOR 1.23 — EL FORMATO INVESTIGADO, TAL CUAL
# (research_notes/fruti-novelas-formatos-20261128-0926)
# ================================================================
# Capítulo de ~64 s: 8 escenas de ~8 s (si el guion trae menos
# líneas, variante ultracorta de 4 escenas, también del formato).
# Gancho: el conflicto ya estalló en la escena 1 (primeros 3 s).
# Giro en la escena del ~60 % con punch-in y golpe musical.
# Cierre: primer plano en SILENCIO de ~3.5 s con «Continuará…»
# y pregunta abierta, SIN mostrar la reacción completa.
# Subtítulos karaoke grandes con la palabra activa en amarillo.
# Una voz fija por personaje (ficha de voz pegada en cada TTS).
# Personajes: cuerpo completo, cabeza/cara de su fruta, piel
# del color de la fruta, un poquito llenitos, 3D tipo Pixar.
#
# MOVIMIENTO REAL — dos vías, en este orden por escena:
# (a) VIDEO IA: si fruti_realista.json trae clave de video
#     (video_api_key o api_key, video_api_url, video_modelo),
#     cada escena se pide como CLIP DE VIDEO al generador
#     (gen.pollinations.ai/video: Veo/Seedance/Wan; la boca y
#     los gestos los hace el propio generador). Sin clave ese
#     servicio responde 401: NO hay video IA gratis anónimo.
# (b) ANIMACIÓN LOCAL de marionetas 2.5D: placa del escenario
#     SIN personajes + fichas de personaje recortadas que se
#     mueven cuadro a cuadro (entran a escena, bob de respiro,
#     gestos por emoción: enojo tiembla y se inclina, llanto
#     con lágrimas que caen, risa rebota, sorpresa pega un
#     salto de escala; la BOCA se abre siguiendo la envolvente
#     real de su voz). No es una foto con zoom: los personajes
#     se desplazan, rotan y gesticulan en cada cuadro.
# (c) Si ni la ficha se pudo generar, esa escena cae al
#     dibujo clásico animado (que también se mueve: boca,
#     rebote y parpadeo ya existían ahí).

FPS_N = 24               # el formato se exporta fluido (24 fps)
ESCENAS_OBJETIVO = 8
ESCENA_SEG = 8.0         # 8 escenas x ~8 s = ~64 s por capítulo
PAUSA_EN_ESCENA = 0.35
CLIFF_SEG = 3.5          # silencio final con «Continuará…»

# ---- Fichas de personaje (investigación §3 y §5) -------------
# Descripción visual EXACTA, copiada palabra por palabra en
# cada prompt de imagen y de video: así el personaje no cambia
# de cara entre escenas (el error nº 1 del formato).
FICHAS_3D = {
    "FRESA": ("Fresa, the victim heroine: an anthropomorphic "
              "strawberry woman, full human-like body, slightly "
              "chubby, glossy red skin with tiny seeds, green "
              "leafy hair, big expressive eyes, wearing a modest "
              "elegant dress, one fixed outfit for the whole saga"),
    "BANANA": ("Banana, the unfaithful heartthrob: an "
               "anthropomorphic banana man, full human-like body, "
               "slightly chubby, yellow banana-peel skin with the "
               "peel falling as hair, wearing an open shirt and "
               "dark pants, one fixed outfit for the whole saga"),
    "NARANJA": ("Naranja, the betrayed wife: an anthropomorphic "
                "orange woman, full human-like body, slightly "
                "chubby, bright orange skin, curly green leaf "
                "hair, wearing a pretty floral dress, one fixed "
                "outfit for the whole saga"),
    "PIÑA": ("Piña, the rival: an anthropomorphic pineapple "
             "woman, full human-like body, slightly chubby, "
             "golden spiky skin, green crown leaves as hair, "
             "wearing a tropical dress, one fixed outfit for "
             "the whole saga"),
    "CEREZA": ("Cereza, the scheming rival: an anthropomorphic "
               "cherry woman, full human-like body, slightly "
               "chubby, shiny deep-red skin, a green stem with "
               "two leaves as hair ornament, wearing a red dress, "
               "one fixed outfit for the whole saga"),
    "AGUACATE": ("Aguacate, the rich villain: an anthropomorphic "
                 "avocado man, full human-like body, slightly "
                 "chubby, dark green bumpy skin with a lighter "
                 "green belly, wearing a white suit and gold "
                 "watch, one fixed outfit for the whole saga"),
    "UVA": ("Uva, the grandmother keeper of secrets: an "
            "anthropomorphic grape elderly woman, full "
            "human-like body, slightly chubby, purple skin, "
            "curly cluster hair, wearing glasses and a shawl, "
            "one fixed outfit for the whole saga"),
    "LIMON": ("Limón, the plotter: an anthropomorphic lemon "
              "man, full human-like body, slightly chubby, "
              "bright yellow textured skin, wearing a vest and "
              "bow tie, one fixed outfit for the whole saga"),
    "LIMÓN": ("Limón, the plotter: an anthropomorphic lemon "
              "man, full human-like body, slightly chubby, "
              "bright yellow textured skin, wearing a vest and "
              "bow tie, one fixed outfit for the whole saga"),
    "MANGO": ("Mango, the charming rival: an anthropomorphic "
              "mango man, full human-like body, slightly chubby, "
              "orange-yellow gradient skin, wearing a blue suit, "
              "one fixed outfit for the whole saga"),
    "COCO": ("Coco, the show host: an anthropomorphic coconut "
             "man, full human-like body, slightly chubby, brown "
             "hairy coconut skin, wearing a purple suit and "
             "holding a microphone, one fixed outfit for the "
             "whole saga"),
    "SANDIA": ("Sandía, the mother who hides the family secret: "
               "an anthropomorphic watermelon woman, full "
               "human-like body, slightly chubby, green striped "
               "skin, wearing a house dress and apron, one fixed "
               "outfit for the whole saga"),
    "SANDÍA": ("Sandía, the mother who hides the family secret: "
               "an anthropomorphic watermelon woman, full "
               "human-like body, slightly chubby, green striped "
               "skin, wearing a house dress and apron, one fixed "
               "outfit for the whole saga"),
    "MANZANA": ("Manzana, the green-apple host: an "
                "anthropomorphic green apple woman, full "
                "human-like body, slightly chubby, shiny green "
                "skin with a brown stem and one leaf, wearing a "
                "presenter blazer, one fixed outfit for the "
                "whole saga"),
    "MELON": ("Melón, the father: an anthropomorphic melon man, "
              "full human-like body, slightly chubby, green "
              "striped round skin, wearing a shirt and mustache, "
              "one fixed outfit for the whole saga"),
    "MELÓN": ("Melón, the father: an anthropomorphic melon man, "
              "full human-like body, slightly chubby, green "
              "striped round skin, wearing a shirt and mustache, "
              "one fixed outfit for the whole saga"),
}
# Boca relativa dentro del recorte del personaje (x, y, ancho),
# en fracciones del recorte ya recortado por su alfa. Vale para
# fichas de frente, cuerpo completo: la cabeza va arriba.
BOCA_REL_DEFECTO = (0.50, 0.165, 0.13)
OJOS_REL_Y = 0.115

# Voz fija por personaje (ficha de voz, investigación §5):
# misma voz edge-tts en TODOS los capítulos de la saga.
VOCES.update({
    "FRESA": "es-DO-RamonaNeural",     # dominicana, víctima dulce
    "BANANA": "es-DO-EmilioNeural",    # dominicano, galán
    "CEREZA": "es-ES-ElviraNeural",
    "AGUACATE": "es-ES-AlvaroNeural",  # grave, villano rico
    "UVA": "es-ES-ElviraNeural",
    "LIMON": "es-MX-JorgeNeural",
    "LIMÓN": "es-MX-JorgeNeural",
    "MANGO": "es-MX-JorgeNeural",
    "COCO": "es-ES-AlvaroNeural",
    "SANDIA": "es-MX-BeatrizNeural",
    "SANDÍA": "es-MX-BeatrizNeural",
    "MANZANA": "es-MX-DaliaNeural",
})
_PITCH.update({
    "CEREZA": 1.22, "AGUACATE": 0.78, "UVA": 1.02,
    "LIMON": 0.95, "LIMÓN": 0.95, "MANGO": 0.88, "COCO": 0.92,
    "SANDIA": 1.08, "SANDÍA": 1.08, "MANZANA": 1.12,
})
# Descripción de voz que se pega en el prompt de VIDEO IA.
VOCES_PROMPT = {
    "FRESA": "young woman, sweet and trembling voice",
    "BANANA": "man around 30, nervous charming voice",
    "NARANJA": "adult woman, hurt and dramatic voice",
    "PIÑA": "adult woman, confident theatrical voice",
    "CEREZA": "young woman, cold mocking voice",
    "AGUACATE": "older rich man, deep commanding voice",
    "UVA": "elderly woman, slow solemn voice",
    "LIMON": "older man, slow scheming voice",
    "LIMÓN": "older man, slow scheming voice",
}


def _ficha_desc(personaje):
    return FICHAS_3D.get(
        personaje,
        f"{personaje.title()}, an anthropomorphic "
        f"{personaje.lower()} fruit character, full human-like "
        "body, slightly chubby, skin with the color and texture "
        "of the fruit, one fixed outfit for the whole saga")


# ---- Planificación del capítulo (investigación §2 y §10) -----
def planificar_capitulo(dialogos):
    """Agrupa las líneas en escenas del formato: hasta 2 por
    escena, 8 escenas máx. (variante ultracorta de 4 si el
    guion es corto). Devuelve dict con escenas (índices de
    línea), cuál es el GIRO (~60 %) y los tiempos objetivo."""
    n = len(dialogos)
    n_esc = min(ESCENAS_OBJETIVO, max(1, (n + 1) // 2))
    escenas = [[] for _ in range(n_esc)]
    for i in range(n):
        esc = min(n_esc - 1, i * n_esc // max(1, n))
        escenas[esc].append(i)
    # Giro al ~60 % del capítulo (índice de escena, base 0):
    # en 8 escenas es la escena 5 (índice 4), como la receta;
    # en la ultracorta de 4, la escena 3 (índice 2).
    giro = min(n_esc - 2, max(1, int(n_esc * 0.6))) \
        if n_esc > 2 else None
    return {"escenas": escenas, "giro": giro, "n_escenas": n_esc}


def _emocion_mov(texto):
    """Emoción de MOVIMIENTO según la línea (para los gestos
    de la animación local y el prompt de video)."""
    t = " " + texto.lower() + " "
    if any(p in t for p in ("llor", "lágrima", "lagrima",
                            "triste", "perdí", "perdi")):
        return "llanto"
    if "jaja" in t or "ja ja" in t or "ríe" in t or "rie " in t:
        return "risa"
    if any(p in t for p in (" amor ", "quiero", "beso",
                            "perdón", "perdon", "corazón",
                            "corazon")):
        return "amor"
    if "!" in texto or "¡" in texto:
        return "enojo"
    if "?" in texto:
        return "sorpresa"
    return "normal"


# ---- Audio: envolvente, música y golpes (investigación §5) ---
def _envolvente_wav(ruta_wav, n_frames):
    """RMS por cuadro de video de un wav 16-bit mono, 0..1."""
    import array
    import wave
    try:
        with wave.open(ruta_wav, "rb") as w:
            n = w.getnframes()
            datos = array.array("h")
            datos.frombytes(w.readframes(n))
    except Exception:
        return [0.0] * max(1, n_frames)
    if not len(datos) or n_frames <= 0:
        return [0.0] * max(1, n_frames)
    env = []
    for f in range(n_frames):
        a = int(f * len(datos) / n_frames)
        b = max(a + 1, int((f + 1) * len(datos) / n_frames))
        seg = datos[a:b]
        rms = math.sqrt(sum(int(s) * int(s) for s in seg)
                        / max(1, len(seg))) / 32768.0
        env.append(min(1.0, rms * 2.6))
    # suavizar (media móvil de 3)
    sua = []
    for i, v in enumerate(env):
        vec = env[max(0, i - 1):i + 2]
        sua.append(sum(vec) / len(vec))
    return sua


def _escribir_wav(ruta, muestras, rate=44100):
    import array
    import wave
    datos = array.array("h")
    datos.fromlist([max(-32767, min(32767, int(m))) for m in muestras])
    with wave.open(ruta, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(datos.tobytes())


_SIN_TABLA = [math.sin(2 * math.pi * i / 2048.0) for i in range(2048)]


def _tono(freq, t):
    return _SIN_TABLA[int((freq * t) % 1.0 * 2048) % 2048]


def _musica_novela(ruta, dur_seg):
    """Fondo suave de novela sintetizado en casa (arpegios
    Am–F–C–G con pad), como pide el formato: bajito bajo el
    diálogo. Sin derechos de autor: son tonos generados."""
    rate = 44100
    acordes = [(220.0, 261.63, 329.63), (174.61, 220.0, 261.63),
               (130.81, 164.81, 196.0), (196.0, 246.94, 293.66)]
    paso = 0.42
    n = int(dur_seg * rate)
    muestras = [0.0] * n
    idx_nota = 0
    t0 = 0.0
    while t0 < dur_seg:
        ac = acordes[(idx_nota // 3) % len(acordes)]
        freq = ac[idx_nota % 3] * (2 if idx_nota % 6 >= 3 else 1)
        ini = int(t0 * rate)
        largo = int(paso * 1.8 * rate)
        for j in range(largo):
            pos = ini + j
            if pos >= n:
                break
            env = math.sin(math.pi * j / largo) ** 1.5
            muestras[pos] += 5200 * env * _tono(freq, j / rate)
        idx_nota += 1
        t0 += paso
    # pad grave de cada acorde, muy suave
    for pos in range(n):
        t = pos / rate
        ac = acordes[int(t / (paso * 3)) % len(acordes)]
        muestras[pos] += 900 * _tono(ac[0] / 2, t)
    fundido = int(0.8 * rate)
    for i in range(min(fundido, n)):
        muestras[i] *= i / fundido
        muestras[n - 1 - i] *= i / fundido
    _escribir_wav(ruta, muestras, rate)


def _golpe_dramatico(ruta):
    """Sting de telenovela (0.8 s): racimo disonante que cae.
    Se pone en el giro y en el cliffhanger (investigación §5)."""
    rate = 44100
    n = int(0.8 * rate)
    muestras = []
    for i in range(n):
        t = i / rate
        env = math.exp(-4.5 * t)
        v = sum(_tono(f, t) for f in (466.16, 622.25, 739.99))
        muestras.append(9000 * env * v / 3.0)
    _escribir_wav(ruta, muestras, rate)


def _silencio_wav(ruta, dur_seg):
    subprocess.run([_ffmpeg(), "-y", "-v", "error", "-f", "lavfi",
                    "-i", "anullsrc=r=44100:cl=mono", "-t",
                    f"{max(0.05, dur_seg):.3f}", ruta], check=True)


def _armar_audio_formato(segmentos, plan, tmp):
    """Arma la pista completa del formato: voces con los
    tiempos del plan (cada escena dura lo suyo, con su relleno
    de reacción), música bajita debajo y sting en el giro y
    en el cliffhanger. Devuelve (ruta_wav, lineas_t, total)."""
    piezas = []          # (ruta, dur) en orden
    lineas_t = []        # (personaje, texto, t_ini, dur, wav)
    t = 0.0
    giro_t = None
    for ei, indices in enumerate(plan["escenas"]):
        ini_escena = t
        if ei == plan.get("giro"):
            giro_t = t
        for li in indices:
            personaje, texto, dur, wav = segmentos[li]
            piezas.append((wav, dur))
            lineas_t.append((personaje, texto, t, dur, wav))
            t += dur
            piezas.append((None, PAUSA_EN_ESCENA))
            t += PAUSA_EN_ESCENA
        # relleno de reacción hasta la duración de la escena
        objetivo = ESCENA_SEG
        if ei == len(plan["escenas"]) - 1:
            objetivo = max(objetivo, (t - ini_escena) + CLIFF_SEG)
        relleno = objetivo - (t - ini_escena)
        if relleno > 0.05:
            piezas.append((None, relleno))
            t += relleno
    total = t
    cliff_t = total - CLIFF_SEG
    # concatenar piezas (silencios generados por duración)
    lista = os.path.join(tmp, "lista_formato.txt")
    sil_cache = {}
    with open(lista, "w", encoding="utf-8") as f:
        for ruta, dur in piezas:
            if ruta is None:
                clave = round(dur, 2)
                if clave not in sil_cache:
                    r = os.path.join(tmp, f"sil_{clave}.wav")
                    _silencio_wav(r, dur)
                    sil_cache[clave] = r
                ruta = sil_cache[clave]
            f.write(f"file '{ruta}'\n")
    voz = os.path.join(tmp, "voz_formato.wav")
    subprocess.run([_ffmpeg(), "-y", "-v", "error", "-f", "concat",
                    "-safe", "0", "-i", lista, "-c", "copy", voz],
                   check=True)
    musica = os.path.join(tmp, "musica.wav")
    _musica_novela(musica, total)
    golpe = os.path.join(tmp, "sting.wav")
    _golpe_dramatico(golpe)
    # mezcla: voz manda; música a -20 dB aprox; stings con delay
    entradas = ["-i", voz, "-i", musica]
    filtros = ["[1:a]volume=0.14[mus]"]
    partes = ["[0:a]", "[mus]"]
    n_in = 2
    for momento, vol in ((giro_t, 0.55), (cliff_t, 0.5)):
        if momento is None:
            continue
        entradas += ["-i", golpe]
        ms = int(momento * 1000)
        filtros.append(
            f"[{n_in}:a]adelay={ms}|{ms},volume={vol}[s{n_in}]")
        partes.append(f"[s{n_in}]")
        n_in += 1
    filtros.append(
        "".join(partes) + f"amix=inputs={len(partes)}:"
        "duration=first:dropout_transition=0,"
        "volume=1.6,alimiter=limit=0.94[a]")
    salida = os.path.join(tmp, "audio_formato.wav")
    subprocess.run([_ffmpeg(), "-y", "-v", "error", *entradas,
                    "-filter_complex", ";".join(filtros),
                    "-map", "[a]", "-t", f"{total:.2f}", salida],
                   check=True)
    return salida, lineas_t, total, giro_t, cliff_t


# ---- Placas y fichas (imágenes base de la animación) ----------
def _dir_fichas():
    d = os.path.join(os.path.expanduser("~"), "ChipeoClip",
                     "fruti_fichas")
    os.makedirs(d, exist_ok=True)
    return d


def _dir_placas():
    d = os.path.join(os.path.expanduser("~"), "ChipeoClip",
                     "fruti_placas")
    os.makedirs(d, exist_ok=True)
    return d


def prompt_placa(texto_escena):
    """Placa del escenario SIN personajes (la animación pone
    los personajes encima, moviéndose)."""
    return ("Photorealistic 3D animated movie background plate, "
            "Pixar style, cinematic warm lighting, vertical "
            f"composition: {_escenario_3d(texto_escena)}, EMPTY "
            "scene, absolutely no characters, no people, no "
            "fruit characters, no text, no letters")


def _pedir_imagen(prompt, ruta, intentos=3, semilla=None):
    """Pide una imagen al proveedor gratuito con reintentos:
    su cola a veces devuelve «espera» y a la siguiente entra.
    Devuelve True si el archivo quedó en disco."""
    for i in range(intentos):
        if os.path.isfile(ruta):
            return True
        # primero la vía con clave del usuario (modelos buenos);
        # si no hay clave o falla, la gratuita anónima
        if _proveedor_imagen_gen(prompt, ruta):
            return True
        _proveedor_pollinations(prompt, ruta, semilla=semilla)
        if os.path.isfile(ruta):
            return True
        if i < intentos - 1:
            time.sleep(12)
    return os.path.isfile(ruta)


def obtener_placa(texto_escena, W, H):
    """La placa del escenario a WxH, o None si no se pudo."""
    prompt = prompt_placa(texto_escena)
    ruta = os.path.join(_dir_placas(),
                        "placa_" + _clave_escena(prompt) + ".jpg")
    if not os.path.isfile(ruta):
        _pedir_imagen(prompt, ruta)
    if not os.path.isfile(ruta):
        return None
    try:
        with Image.open(ruta) as img:
            return _cover_escena(img, W, H)
    except Exception:
        return None


# Fruta y ropa en corto, para el prompt de ficha: el modelo
# gratuito anónimo (sana) es pequeño y con prompts largos se
# pierde — devuelve montones de frutas sin cuerpo. El prompt
# corto y directo le funciona mejor; la descripción larga de
# FICHAS_3D queda para los modelos buenos (con clave) y para
# los prompts de video/escena, que sí la aprovechan.
FICHAS_CORTAS = {
    "FRESA": ("strawberry", "a pretty dress"),
    "BANANA": ("banana", "an open shirt and dark pants"),
    "NARANJA": ("orange", "a floral dress"),
    "PIÑA": ("pineapple", "a tropical dress"),
    "CEREZA": ("cherry", "a red dress"),
    "AGUACATE": ("avocado", "a white suit"),
    "UVA": ("grape", "glasses and a shawl"),
    "LIMON": ("lemon", "a vest and a bow tie"),
    "LIMÓN": ("lemon", "a vest and a bow tie"),
    "MANGO": ("mango", "a blue suit"),
    "COCO": ("coconut", "a purple suit"),
    "SANDIA": ("watermelon", "a house dress and apron"),
    "SANDÍA": ("watermelon", "a house dress and apron"),
    "MANZANA": ("green apple", "a presenter blazer"),
    "MELON": ("melon", "a shirt"),
    "MELÓN": ("melon", "a shirt"),
}


def prompt_ficha(personaje):
    """La ficha del personaje (investigación §3/§10): cuerpo
    completo, de frente, fondo blanco puro para recortarlo,
    expresión neutra, la MISMA descripción en toda la saga.
    La cabeza se pide como LA FRUTA GIGANTE: con redacción
    suave el modelo dibuja una persona humana, que es justo
    lo que el dueño rechazó."""
    fruta, ropa = FICHAS_CORTAS.get(
        personaje, (personaje.lower(), "nice clothes"))
    return (f"Cute 3D Pixar character: a {fruta} character "
            f"whose HEAD IS A GIANT {fruta.upper()} with a cute "
            f"face on the fruit, chubby human-like body wearing "
            f"{ropa}, full body front view standing, arms at "
            "the sides, solid pure white background, character "
            "design sheet, no text")


def _recortar_fondo_blanco(img):
    """Quita el fondo de la ficha y devuelve el RGBA del
    personaje recortado por su silueta. El fondo se detecta
    por el COLOR DE LAS ESQUINAS (blanco, gris de estudio o
    el que haya salido) y el alfa es la distancia de color a
    ese fondo, con curva suave y un pelín de desenfoque:
    funciona aunque el generador no dé blanco puro."""
    from PIL import ImageFilter
    rgb = img.convert("RGB")
    w, h = rgb.size
    esquinas = [rgb.getpixel((4, 4)), rgb.getpixel((w - 5, 4)),
                rgb.getpixel((4, h - 5)),
                rgb.getpixel((w - 5, h - 5))]
    fondo = tuple(sorted(c[i] for c in esquinas)[1]
                  for i in range(3))
    px = rgb.load()
    alfa = Image.new("L", (w, h), 0)
    pa = alfa.load()
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            dist = max(abs(r - fondo[0]), abs(g - fondo[1]),
                       abs(b - fondo[2]))
            a = (dist - 18) / (95 - 18)
            pa[x, y] = max(0, min(255, int(a * 255)))
    alfa = alfa.filter(ImageFilter.GaussianBlur(1.2))
    rgba = rgb.convert("RGBA")
    rgba.putalpha(alfa)
    caja = alfa.getbbox()
    if caja:
        rgba = rgba.crop(caja)
    return rgba


def _proveedor_imagen_gen(prompt, ruta_salida):
    """Imágenes por la cuenta del usuario (gen.pollinations.ai
    con su clave, modelos buenos: z-image, flux, gptimage…).
    Es la vía de CALIDAD para fichas y placas cuando el
    usuario configuró su clave en fruti_realista.json
    (api_key / video_api_key e imagen_modelo opcional)."""
    import urllib.parse
    cfg = _config_realista()
    clave = cfg.get("api_key") or cfg.get("video_api_key") or ""
    if not clave:
        return False
    base = (cfg.get("video_api_url")
            or "https://gen.pollinations.ai").rstrip("/")
    modelo = cfg.get("imagen_modelo") or "z-image"
    url = (base + "/image/" + urllib.parse.quote(prompt, safe="")
           + f"?model={modelo}&width=720&height=1280")
    try:
        datos, _st = _descargar_bytes(
            url, timeout=300,
            headers={"Authorization": f"Bearer {clave}"})
    except Exception:
        return False
    if datos[:2] == b"\xff\xd8" or datos[:8].startswith(b"\x89PNG"):
        with open(ruta_salida, "wb") as f:
            f.write(datos)
        return True
    return False


def _recorte_valido(recorte):
    """Un recorte sirve si el fondo SÍ se pudo quitar: al
    menos 10 % de píxeles transparentes y la silueta no ocupa
    todo el cuadro (si ocupa todo, no había fondo blanco y
    la «ficha» es una foto cualquiera)."""
    try:
        alfa = recorte.split()[3]
        hist = alfa.histogram()
        total = recorte.width * recorte.height
        transparentes = sum(hist[:41]) / max(1, total)
        return transparentes >= 0.10
    except Exception:
        return False


def obtener_ficha(personaje):
    """El recorte RGBA del personaje (cuerpo completo), o
    None si ninguna generación sirvió. El modelo gratis a
    veces ignora el fondo blanco o dibuja otra cosa: se
    prueban hasta 3 semillas y solo se acepta un recorte
    válido; la caché lleva la clave del prompt para que un
    cambio de redacción invalide las fichas viejas."""
    prompt = prompt_ficha(personaje)
    clave = _clave_escena(prompt)
    ruta_png = os.path.join(
        _dir_fichas(),
        "ficha_" + personaje.lower() + "_" + clave[:8] + ".png")
    if os.path.isfile(ruta_png):
        try:
            return Image.open(ruta_png).convert("RGBA")
        except Exception:
            pass
    semilla0 = int(clave[:6], 16) % 100000
    for intento in range(3):
        ruta_jpg = os.path.join(
            _dir_fichas(),
            f"ficha_{clave}_{intento}.jpg")
        if not os.path.isfile(ruta_jpg):
            # intentos=1 por semilla: el proveedor ya reintenta
            # por dentro, y si su cola gratis está caída, la
            # escena debe caer al respaldo sin colgar el capítulo
            _pedir_imagen(prompt, ruta_jpg, intentos=1,
                          semilla=semilla0 + intento * 7919)
        if not os.path.isfile(ruta_jpg):
            continue
        try:
            with Image.open(ruta_jpg) as img:
                recorte = _recortar_fondo_blanco(img)
        except Exception:
            continue
        if recorte.width < 40 or recorte.height < 40:
            continue
        if not _recorte_valido(recorte):
            continue
        try:
            recorte.save(ruta_png)
        except Exception:
            pass
        return recorte
    return None


# ---- Vía (a): clips de VIDEO IA por escena --------------------
def _config_video():
    """Clave de video del usuario (fruti_realista.json):
    {"video_api_key": "...", "video_api_url":
     "https://gen.pollinations.ai", "video_modelo": "wan-fast"}
    Sin clave no hay video IA: el servicio responde 401."""
    cfg = _config_realista()
    clave = cfg.get("video_api_key") or cfg.get("api_key") or ""
    return {
        "clave": clave,
        "url": (cfg.get("video_api_url")
                or "https://gen.pollinations.ai").rstrip("/"),
        "modelo": cfg.get("video_modelo") or "wan-fast",
    }


def prompt_clip_video(personajes_escena, lineas, texto_escena):
    """Prompt del clip de UNA escena (investigación §10.7):
    fichas palabra por palabra, acción lenta y estable,
    diálogo entre comillas con su voz, y el cierre literal
    «sin subtítulos, sin música, sin texto»."""
    descs = "; ".join(_ficha_desc(p) for p in personajes_escena)
    dialogo = " ".join(
        f'{p} says in Spanish, '
        f'{VOCES_PROMPT.get(p, "natural voice")}: "{t}"'
        for p, t in lineas)
    return ("3D Pixar style animated soap opera scene, vertical "
            f"9:16, in {_escenario_3d(texto_escena)}: {descs}. "
            "The characters act the scene with expressive faces, "
            "moving mouths in sync with the dialogue, natural "
            f"gestures, slow and stable camera, knees-up framing. "
            f"{dialogo}. No subtitles, no music, no on-screen "
            "text, no letters.")


def _proveedor_video(prompt, ruta_salida, dur_seg):
    """Pide UN clip de video al generador configurado.
    Devuelve True si dejó un MP4 válido en ruta_salida."""
    import urllib.parse
    cfg = _config_video()
    if not cfg["clave"]:
        return False
    dur = max(4, min(10, int(round(dur_seg))))
    url = (cfg["url"] + "/video/"
           + urllib.parse.quote(prompt, safe="")
           + f"?model={cfg['modelo']}&duration={dur}"
             "&aspectRatio=9:16&audio=false")
    try:
        datos, _st = _descargar_bytes(
            url, timeout=600,
            headers={"Authorization": f"Bearer {cfg['clave']}"})
    except Exception:
        return False
    if len(datos) > 50000 and b"ftyp" in datos[:16]:
        with open(ruta_salida, "wb") as f:
            f.write(datos)
        return True
    return False


def obtener_clip_video(ei, personajes_escena, lineas,
                       texto_escena, dur_seg):
    """El clip de video IA de la escena, con caché, o None."""
    prompt = prompt_clip_video(personajes_escena, lineas,
                               texto_escena)
    d = os.path.join(os.path.expanduser("~"), "ChipeoClip",
                     "fruti_clips_video")
    os.makedirs(d, exist_ok=True)
    ruta = os.path.join(d, "clip_" + _clave_escena(prompt)
                        + ".mp4")
    if os.path.isfile(ruta):
        return ruta
    if _proveedor_video(prompt, ruta, dur_seg):
        return ruta
    return None


# ---- Rótulos y subtítulos del formato -------------------------
def _rotulo_superior(img, serie, parte):
    W, H = img.size
    k = W / 1080.0
    d = ImageDraw.Draw(img, "RGBA")
    fuente = _fuente(40 * k)
    texto = f"{serie} · Parte {parte}"
    ancho = d.textlength(texto, font=fuente)
    x0 = (W - ancho) / 2 - 22 * k
    d.rounded_rectangle([x0, 26 * k, x0 + ancho + 44 * k,
                         26 * k + 64 * k], radius=int(30 * k),
                        fill=(0, 0, 0, 130))
    d.text(((W - ancho) / 2, 34 * k), texto, font=fuente,
           fill=(255, 240, 200))


def _overlay_formato(img, t_abs, ctx):
    """Lo que va ENCIMA de cualquier escena (venga de video IA
    o de la animación local): rótulo fijo de la serie, karaoke
    de la línea activa y, en el cliffhanger, el oscurecido con
    «Continuará…» + pregunta (sin mostrar la reacción)."""
    _rotulo_superior(img, ctx["serie"], ctx["parte"])
    if t_abs >= ctx["cliff_t"] + 0.3:
        from PIL import ImageEnhance
        img.paste(ImageEnhance.Brightness(img).enhance(0.45),
                  (0, 0))
        W, H = img.size
        k = W / 1080.0
        d = ImageDraw.Draw(img, "RGBA")
        fuente_fin = _fuente(105 * k)
        texto_fin = "Continuará…"
        ancho_fin = d.textlength(texto_fin, font=fuente_fin)
        d.text(((W - ancho_fin) / 2, H * 0.42), texto_fin,
               font=fuente_fin, fill=(255, 225, 120))
        fuente_p = _fuente(52 * k)
        preg = ctx["pregunta"]
        ancho_p = d.textlength(preg, font=fuente_p)
        d.text(((W - ancho_p) / 2, H * 0.42 + 150 * k), preg,
               font=fuente_p, fill=(255, 255, 255))
        return
    for personaje, texto, ini, dur, _wav in ctx["lineas_t"]:
        if ini <= t_abs < ini + dur:
            _subtitulo_foto(img, texto,
                            (t_abs - ini) / dur if dur else 0.0)
            break


def _args_encoder():
    try:
        from clip_engine import args_encoder as _ae
        return _ae(18)
    except Exception:
        return ["-c:v", "libx264", "-preset", "veryfast",
                "-crf", "18"]


def _abrir_encoder(ruta_seg, W, H):
    cmd = [_ffmpeg(), "-y", "-v", "error", "-f", "rawvideo",
           "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r",
           str(FPS_N), "-i", "-", *_args_encoder(),
           "-pix_fmt", "yuv420p", "-an", ruta_seg]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE)


# ---- Vía (a): segmento desde un clip de video IA --------------
def _segmento_desde_clip(clip, ruta_seg, W, H, dur_seg, ini_abs,
                         ctx):
    """Decodifica el clip (en bucle si es más corto que la
    escena), le quema rótulo + karaoke y lo deja como segmento
    de la escena. El movimiento es el del propio generador."""
    n_frames = int(dur_seg * FPS_N)
    dec = subprocess.Popen(
        [_ffmpeg(), "-v", "error", "-stream_loop", "-1", "-i",
         clip, "-vf",
         f"scale={W}:{H}:force_original_aspect_ratio=increase,"
         f"crop={W}:{H},fps={FPS_N}",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        stdout=subprocess.PIPE)
    enc = _abrir_encoder(ruta_seg, W, H)
    tam = W * H * 3
    try:
        for f in range(n_frames):
            datos = dec.stdout.read(tam)
            if len(datos) < tam:
                break
            img = Image.frombytes("RGB", (W, H), datos)
            _overlay_formato(img, ini_abs + f / FPS_N, ctx)
            enc.stdin.write(img.tobytes())
    finally:
        try:
            dec.stdout.close()
        except Exception:
            pass
        dec.wait()
        enc.stdin.close()
        enc.wait()
    return enc.returncode == 0 and os.path.isfile(ruta_seg)


# ---- Vía (b): animación local de marionetas 2.5D --------------
def _preparar_variante(recorte, alto_px):
    escala = alto_px / recorte.height
    return recorte.resize(
        (max(2, int(recorte.width * escala)), int(alto_px)),
        Image.LANCZOS)


def _dibujar_boca(img, cx, cy, ancho, apertura):
    """Boca animada: se abre según la envolvente de la voz
    (apertura 0..1). Oscura con lengua, como en los hits."""
    if apertura < 0.03:
        alto = max(2.0, ancho * 0.03)
    else:
        alto = ancho * (0.06 + 0.30 * apertura)
    d = ImageDraw.Draw(img, "RGBA")
    d.ellipse([cx - ancho / 2, cy - alto / 2, cx + ancho / 2,
               cy + alto / 2], fill=(80, 20, 25, 255),
              outline=(40, 10, 10, 255))
    if apertura > 0.25:
        d.ellipse([cx - ancho * 0.28, cy + alto * 0.08,
                   cx + ancho * 0.28, cy + alto / 2],
                  fill=(225, 105, 115, 255))


def _dibujar_lagrimas(img, cx_ojos, cy_ojos, sep, t_rel, k):
    """Lágrimas que CAEN de verdad: dos gotas por ojo bajando
    en ciclo mientras dura la línea de llanto."""
    d = ImageDraw.Draw(img, "RGBA")
    for s in (-1, 1):
        for fase in (0.0, 0.5):
            ciclo = (t_rel * 1.4 + fase) % 1.0
            x = cx_ojos + s * sep
            y = cy_ojos + ciclo * 95 * k
            r = (7 - 3 * ciclo) * k
            alfa = int(215 * (1.0 - ciclo * 0.6))
            d.ellipse([x - r, y - r * 1.35, x + r, y + r * 1.35],
                      fill=(150, 205, 255, alfa))


def _segmento_marioneta(ruta_seg, W, H, placa, reparto, lineas,
                        ini_abs, dur_seg, ctx, es_giro):
    """reparto: {personaje: recorte RGBA}. lineas: lista de
    (personaje, texto, t_ini_rel, dur, env[]). Los personajes
    se MUEVEN: entran, respiran, gesticulan por emoción y la
    boca sigue la voz. La placa solo se desplaza un pelín
    (parallax de fondo, no es el movimiento principal)."""
    k = W / 1080.0
    n_frames = int(dur_seg * FPS_N)
    if placa is None:
        placa = _fondo(W, H)
    placa_g = placa.resize((int(W * 1.05), int(H * 1.05)),
                           Image.LANCZOS)
    # variantes por personaje: grande (hablando) y normal
    variantes = {}
    for p, rec in reparto.items():
        variantes[p] = {
            "grande": _preparar_variante(rec, int(H * 0.80)),
            "normal": _preparar_variante(rec, int(H * 0.63)),
        }
    orden = list(reparto.keys())
    enc = _abrir_encoder(ruta_seg, W, H)
    try:
        for f in range(n_frames):
            t_rel = f / FPS_N
            t_abs = ini_abs + t_rel
            en_cliff = t_abs >= ctx["cliff_t"]
            # fondo con parallax mínimo (2 % en toda la escena)
            px = int((placa_g.width - W) * (0.3 + 0.4
                                            * t_rel / max(1e-6, dur_seg)))
            py = int((placa_g.height - H) * 0.4)
            img = placa_g.crop((px, py, px + W, py + H)).copy()
            # quién habla ahora
            hablante = None
            env_act = 0.0
            emocion_act = "normal"
            t_linea = 0.0
            for (p, texto, ini, dur, env) in lineas:
                if ini <= t_rel < ini + dur:
                    hablante = p
                    t_linea = t_rel - ini
                    idx = min(len(env) - 1, int(t_linea * FPS_N))
                    env_act = env[idx] if env else 0.0
                    emocion_act = _emocion_mov(texto)
                    break
            # posiciones: hablante al centro y grande; el resto
            # a los lados, más chicos (máx. 3, como el formato)
            puestos = {}
            otros = [p for p in orden if p != hablante]
            if hablante:
                puestos[hablante] = (0.50, "grande")
            lados = [(0.17, "normal"), (0.83, "normal")]
            for p, (lx, tam) in zip(otros, lados):
                puestos[p] = (lx, tam)
            if not hablante and orden:
                puestos[orden[0]] = (0.50, "grande")
                for p, (lx, tam) in zip(orden[1:], lados):
                    puestos[p] = (lx, tam)
            # dibujar primero los de los lados, el centro encima
            for p in sorted(puestos, key=lambda x:
                            0 if puestos[x][1] == "normal" else 1):
                cx_frac, tam = puestos[p]
                var = variantes[p][tam]
                vw, vh = var.size
                fase = (len(p) % 5) * 0.7
                # entrada a escena: se desliza desde su lado
                entrada = min(1.0, t_rel / 0.7)
                entrada = 1.0 - (1.0 - entrada) ** 2
                dx_entrada = (1.0 - entrada) * (90 if cx_frac < 0.5
                                                else -90) * k
                if cx_frac == 0.5:
                    dx_entrada = 0.0
                es_hablante = (p == hablante)
                bob = math.sin(t_rel * (4.4 if es_hablante
                                        else 1.7) + fase) \
                    * (7 if es_hablante else 4) * k
                tilt = math.sin(t_rel * 1.3 + fase) * 1.0
                dx = dx_entrada
                dy = bob
                if es_hablante and not en_cliff:
                    if emocion_act == "enojo":
                        tilt = 3.0 * math.sin(t_rel * 2.2)
                        dx += math.sin(t_linea * 28.0) * 3.0 * k \
                            * max(0.0, 1.0 - t_linea)
                        dy += 3 * k
                    elif emocion_act == "llanto":
                        dx += math.sin(t_linea * 24.0) * 2.0 * k
                        dy += 9 * k
                    elif emocion_act == "risa":
                        dy -= abs(math.sin(t_linea * 6.0)) * 15 * k
                        tilt = math.sin(t_linea * 6.0) * 3.0
                    elif emocion_act == "sorpresa" and t_linea < 0.22:
                        dy -= 16 * k * (1.0 - t_linea / 0.22)
                    elif emocion_act == "amor":
                        tilt = math.sin(t_rel * 1.8 + fase) * 2.6
                cx = cx_frac * W + dx
                base_y = H * 0.985 + dy
                pieza = var
                if tilt:
                    pieza = var.rotate(tilt, resample=Image.BICUBIC,
                                       center=(var.width / 2,
                                               var.height * 0.85))
                x0 = int(cx - pieza.width / 2)
                y0 = int(base_y - pieza.height)
                img.paste(pieza, (x0, y0), pieza)
                if es_hablante and not en_cliff:
                    bx, by, bw_frac = BOCA_REL_DEFECTO
                    boca_cx = x0 + pieza.width * bx
                    boca_cy = y0 + pieza.height * by
                    _dibujar_boca(img, boca_cx, boca_cy,
                                  pieza.width * bw_frac, env_act)
                    if emocion_act == "llanto":
                        _dibujar_lagrimas(
                            img, boca_cx,
                            y0 + pieza.height * OJOS_REL_Y,
                            pieza.width * 0.085, t_linea, k)
            # punch-in del GIRO: zoom rápido al entrar la escena
            if es_giro and t_rel < 0.30:
                z = 1.0 + 0.10 * (t_rel / 0.30)
                nw, nh = int(W * z), int(H * z)
                img = img.resize((nw, nh), Image.LANCZOS).crop(
                    ((nw - W) // 2, (nh - H) // 2,
                     (nw - W) // 2 + W, (nh - H) // 2 + H))
            _overlay_formato(img, t_abs, ctx)
            enc.stdin.write(img.tobytes())
    finally:
        enc.stdin.close()
        enc.wait()
    return enc.returncode == 0 and os.path.isfile(ruta_seg)


# ---- Vía (c): segmento clásico animado (último respaldo) ------
def _segmento_clasico(ruta_seg, W, H, personajes, lineas,
                      ini_abs, dur_seg, ctx):
    k = W / 1080.0
    n_frames = int(dur_seg * FPS_N)
    fondo = _fondo(W, H)
    enc = _abrir_encoder(ruta_seg, W, H)
    try:
        for f in range(n_frames):
            t_rel = f / FPS_N
            img = fondo.copy()
            hablante = None
            for (p, _t, ini, dur, _e) in lineas:
                if ini <= t_rel < ini + dur:
                    hablante = p
                    break
            visibles = ([hablante] if hablante else []) \
                + [p for p in personajes if p != hablante][:2]
            posiciones = {1: [(0.50, 0.47)],
                          2: [(0.30, 0.47), (0.72, 0.47)],
                          3: [(0.20, 0.47), (0.50, 0.44),
                              (0.80, 0.47)]}
            pos = posiciones[max(1, len(visibles))]
            for (px, py), nombre_p in zip(pos, visibles):
                es = (nombre_p == hablante)
                r = (165 if es else 130) * k
                rebote = math.sin(t_rel * (4.2 if es else 2.0)
                                  + len(nombre_p)) \
                    * (9 if es else 5) * k
                parpadeo = (int(t_rel * 2 + len(nombre_p)) % 7 == 0)
                _dibujar_personaje(img, nombre_p, px * W,
                                   py * H + rebote, r, es, t_rel,
                                   parpadeo)
            _overlay_formato(img, ini_abs + t_rel, ctx)
            enc.stdin.write(img.tobytes())
    finally:
        enc.stdin.close()
        enc.wait()
    return enc.returncode == 0 and os.path.isfile(ruta_seg)


# ---- Motor vigente (1.23) --------------------------------------
class _Progreso:
    """Reporta el avance de la producción de UNO EN UNO
    (0, 1, 2, … 100), como manda la regla del dueño: el
    callback recibe CADA entero hasta la meta, sin
    saltos."""

    def __init__(self, callback):
        self.cb = callback
        self.ultimo = -1

    def a(self, pct):
        if not self.cb:
            return
        objetivo = max(0, min(100, int(pct)))
        while self.ultimo < objetivo:
            self.ultimo += 1
            try:
                self.cb(self.ultimo)
            except Exception:
                pass


def producir_capitulo(guion_texto, salida_mp4, calidad="1080",
                      titulo="", estilo="animado", parte=1,
                      pregunta_final=None, serie="FRUTI NOVELA",
                      progreso=None):
    """Produce el capítulo en el FORMATO INVESTIGADO.

    estilo="animado" (defecto): 8 escenas x ~8 s, gancho en
    los primeros 3 s, giro al ~60 %, cliffhanger en silencio
    con «Continuará…», karaoke amarillo, voces fijas y
    movimiento real (video IA si hay clave configurada;
    si no, animación local de marionetas 2.5D).
    estilo="realista"/"clasico": motor legado 1.16 (respaldo).
    Devuelve dict con datos, incl. "movimiento" por escena.
    """
    if estilo in ("realista", "clasico"):
        return _producir_capitulo_legado(
            guion_texto, salida_mp4, calidad=calidad,
            titulo=titulo, estilo=estilo)
    if isinstance(calidad, (tuple, list)):
        W, H = int(calidad[0]), int(calidad[1])
    else:
        W, H = CALIDADES[str(calidad).lower()]
    titulo_guion, dialogos = parse_guion(guion_texto)
    if not dialogos:
        raise ValueError("El guion no tiene líneas "
                         "'PERSONAJE: diálogo'.")
    titulo = titulo or titulo_guion
    plan = planificar_capitulo(dialogos)
    pregunta = (pregunta_final or "¿QUÉ PASARÁ AHORA?").strip()
    prog = _Progreso(progreso)
    prog.a(2)

    with tempfile.TemporaryDirectory(prefix="fruti23_") as tmp:
        segmentos = generar_voces(dialogos, tmp)
        prog.a(30)
        (audio, lineas_t, total, giro_t,
         cliff_t) = _armar_audio_formato(segmentos, plan, tmp)
        prog.a(38)
        ctx = {"serie": serie, "parte": parte,
               "pregunta": pregunta, "cliff_t": cliff_t,
               "lineas_t": lineas_t}
        # tiempos de cada escena (inicio y duración reales)
        esc_tiempos = []
        t_acum = 0.0
        # recalcular igual que _armar_audio_formato
        for ei, indices in enumerate(plan["escenas"]):
            ini = t_acum
            dur_lineas = sum(
                segmentos[li][2] + PAUSA_EN_ESCENA
                for li in indices)
            objetivo = ESCENA_SEG
            if ei == len(plan["escenas"]) - 1:
                objetivo = max(objetivo, dur_lineas + CLIFF_SEG)
            dur_esc = max(objetivo, dur_lineas)
            esc_tiempos.append((ini, dur_esc))
            t_acum += dur_esc
        # envolventes por línea (para la boca de la marioneta)
        envs = {}
        for (p, texto, ini, dur, wav) in lineas_t:
            envs[(p, round(ini, 3))] = _envolvente_wav(
                wav, max(1, int(dur * FPS_N)))
        hay_clave_video = bool(_config_video()["clave"])
        rutas_seg = []
        movimiento = {}
        for ei, indices in enumerate(plan["escenas"]):
            ini_esc, dur_esc = esc_tiempos[ei]
            pers_escena = []
            lineas_rel = []
            texto_escena = ""
            for li in indices:
                p, texto, t_ini, dur, wav = lineas_t[li]
                if p not in pers_escena:
                    pers_escena.append(p)
                texto_escena += " " + texto
                lineas_rel.append(
                    (p, texto, t_ini - ini_esc, dur,
                     envs.get((p, round(t_ini, 3)), [])))
            ruta_seg = os.path.join(tmp, f"seg_{ei:02d}.mp4")
            hecho = False
            # (a) VIDEO IA por escena
            if hay_clave_video and not hecho:
                clip = obtener_clip_video(
                    ei, pers_escena,
                    [(p, t) for (p, t, _i, _d, _e) in lineas_rel],
                    texto_escena, dur_esc)
                if clip and _segmento_desde_clip(
                        clip, ruta_seg, W, H, dur_esc, ini_esc,
                        ctx):
                    hecho = True
                    movimiento[ei + 1] = "video_ia"
            # (b) ANIMACIÓN LOCAL de marionetas
            if not hecho:
                reparto = {}
                for p in pers_escena[:3]:
                    rec = obtener_ficha(p)
                    if rec is not None:
                        reparto[p] = rec
                if reparto:
                    placa = obtener_placa(texto_escena, W, H)
                    if _segmento_marioneta(
                            ruta_seg, W, H, placa, reparto,
                            lineas_rel, ini_esc, dur_esc, ctx,
                            es_giro=(ei == plan.get("giro"))):
                        hecho = True
                        movimiento[ei + 1] = "animacion_local"
            # (c) clásico animado (último respaldo)
            if not hecho:
                if _segmento_clasico(ruta_seg, W, H, pers_escena,
                                     lineas_rel, ini_esc, dur_esc,
                                     ctx):
                    hecho = True
                    movimiento[ei + 1] = "clasico"
            if not hecho:
                raise RuntimeError(
                    f"No se pudo renderizar la escena {ei + 1}.")
            rutas_seg.append(ruta_seg)
            prog.a(40 + 50 * (ei + 1) / max(1, len(plan["escenas"])))
        prog.a(94)
        # unir segmentos y poner el audio del formato
        lista = os.path.join(tmp, "lista_seg.txt")
        with open(lista, "w", encoding="utf-8") as f:
            for r in rutas_seg:
                f.write(f"file '{r}'\n")
        video_solo = os.path.join(tmp, "video_solo.mp4")
        subprocess.run([_ffmpeg(), "-y", "-v", "error", "-f",
                        "concat", "-safe", "0", "-i", lista,
                        "-c", "copy", video_solo], check=True)
        subprocess.run([_ffmpeg(), "-y", "-v", "error", "-i",
                        video_solo, "-i", audio, "-c:v", "copy",
                        "-c:a", "aac", "-b:a", "160k",
                        "-t", f"{total:.2f}", salida_mp4],
                       check=True)
    prog.a(100)
    return {"salida": salida_mp4, "ancho": W, "alto": H,
            "duracion_seg": round(total, 2),
            "lineas": len(dialogos),
            "escenas": plan["n_escenas"],
            "giro_escena": (plan["giro"] + 1
                            if plan.get("giro") is not None
                            else None),
            "movimiento": movimiento,
            "formato": "investigado_1.23"}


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
