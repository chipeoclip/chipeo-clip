# -*- coding: utf-8 -*-
"""
ChipeoClip - Programa principal (Fase 1)
Ventana con el diseno azul aprobado:
pega el link o elige un archivo, elige duracion y cantidad de clips,
vertical u horizontal, marca de agua, barra de progreso con %,
panel de Licencia abajo a la izquierda y boton CREAR MIS CLIPS.

Para correrlo:  python chipeoclip.py
Necesita: Python, FFmpeg instalado y yt-dlp (pip install yt-dlp).
"""
import hashlib
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
from tkinter import filedialog, messagebox, ttk

import clip_engine

try:
    # Motor de producción de la Fruti Novela (módulo aparte). Se importa
    # aquí arriba para que PyInstaller lo meta dentro del .exe junto con
    # sus dependencias (Pillow y edge-tts, ver build-windows.yml).
    import fruti_engine
except Exception:  # si faltara el motor, el resto del programa abre igual
    fruti_engine = None

try:
    # Auto-optimización por computadora (1.18): analiza la PC al
    # abrir y calcula el perfil de trabajo ajustado a ESA máquina.
    import optimizador_pc
except Exception:  # sin el módulo, el programa abre como la 1.17
    optimizador_pc = None

try:
    # Seguridad por huella de la computadora (1.18): la licencia
    # y el conteo gratis se amarran al hardware de la PC.
    import seguridad_pc
except Exception:  # sin el módulo, se cae al comportamiento 1.17
    seguridad_pc = None

VERSION = "1.33"
# Las direcciones de actualización se pueden apuntar a
# otro servidor con variables de entorno (lo usa la
# PRUEBA del actualizador, que sirve la versión nueva
# desde local; sin las variables, mandan las oficiales).
URL_VERSION = os.environ.get(
    "CHIPEOCLIP_URL_VERSION") or \
    "https://raw.githubusercontent.com/chipeoclip/chipeo-clip/main/version.txt"
URL_EXE_NUEVO = os.environ.get(
    "CHIPEOCLIP_URL_EXE") or \
    "https://github.com/chipeoclip/chipeo-clip/releases/download/ultima/ChipeoClip.exe"

# Aviso legal para los USUARIOS del programa (1.17, texto exacto
# dictado por el dueño): va en letras pequeñas al pie del área
# principal y en la ventana de Publicar.
AVISO_LEGAL = ("Eres responsable de tener los derechos de los "
               "videos que cortes.")


class _DescargaIncompleta(Exception):
    """La actualización bajó cortada o dañada (1.17).

    Se levanta ANTES de instalar: el programa NO se toca y al
    usuario se le avisa en español que la descarga salió
    incompleta y que revise el antivirus (la causa típica del
    error "Failed to load Python DLL": el exe de la release
    está completo; el daño pasa al bajarlo o al extraerlo en
    la PC, muchas veces porque el antivirus borra el DLL del
    Temp)."""


# Ayuda corta para ese error exacto, en Configuración (1.17).
AYUDA_ERROR_DLL = (
    "¿Te salió el error «Failed to load Python DLL»? Es un "
    "falso positivo clásico de Windows Defender con programas "
    "como este: el antivirus a veces borra un archivo interno "
    "al abrir el programa. Solución: baja el programa otra vez "
    "desde el enlace oficial y ábrelo de nuevo. Si sigue "
    "saliendo, agrega la carpeta donde está el programa a las "
    "exclusiones de tu antivirus y vuelve a intentarlo.")


def _descargar_con_rangos(url, destino, esperado, reportar_bytes,
                          conexiones=8):
    """Descarga un archivo con VARIAS conexiones a la vez:
    el archivo se parte en trozos de 4 MB que una cuadrilla
    de conexiones va bajando y pegando en su sitio. Devuelve
    True si el archivo quedó completo en destino.

    Por qué trozos chicos y no partes grandes: medido en la
    práctica, una conexión larga que se corta a mitad (pasa
    con conexiones inestables) pierde SOLO su trozo de 4 MB,
    que se reintenta hasta 3 veces; la descarga entera solo
    se rinde si un trozo falla las 3 veces. Ante cualquier
    problema mayor (el servidor no acepta rangos, el archivo
    es chico) devuelve False y el llamador cae a la descarga
    de una conexión de siempre: esta vía rápida NUNCA puede
    tumbar la descarga normal. reportar_bytes(n) recibe el
    total bajado, para el % de la ventana."""
    try:
        req = urllib.request.Request(
            url, method="HEAD",
            headers={"User-Agent": "ChipeoClip"})
        with urllib.request.urlopen(req, timeout=30) as r:
            rangos = (r.headers.get("Accept-Ranges")
                      or "").lower()
            final = r.geturl()
            if not esperado:
                cl = r.headers.get("Content-Length")
                esperado = int(cl) if cl else 0
    except Exception:
        return False
    if not esperado or esperado < 16 * 1024 * 1024 \
            or "bytes" not in rangos:
        return False
    trozo = 4 * 1024 * 1024
    n_trozos = (esperado + trozo - 1) // trozo
    try:
        with open(destino, "wb") as f:
            f.truncate(esperado)
    except Exception:
        return False
    estado_r = {"siguiente": 0, "hecho": 0, "fallos": []}
    candado = threading.Lock()

    def trabajador():
        while True:
            with candado:
                i = estado_r["siguiente"]
                estado_r["siguiente"] += 1
            if i >= n_trozos:
                return
            ini = i * trozo
            fin = min(esperado - 1, ini + trozo - 1)
            logrado = False
            ultimo_error = None
            for _intento in range(3):
                try:
                    rq = urllib.request.Request(
                        final, headers={
                            "User-Agent": "ChipeoClip",
                            "Range": f"bytes={ini}-{fin}"})
                    with urllib.request.urlopen(
                            rq, timeout=45) as r:
                        if getattr(r, "status", 200) != 206:
                            raise OSError(
                                "el servidor no aceptó rangos")
                        datos = r.read()
                    if len(datos) != fin - ini + 1:
                        raise OSError("un trozo bajó incompleto")
                    with open(destino, "r+b") as f:
                        f.seek(ini)
                        f.write(datos)
                    with candado:
                        estado_r["hecho"] += len(datos)
                        reportar_bytes(estado_r["hecho"])
                    logrado = True
                    break
                except Exception as e:
                    ultimo_error = e
            if not logrado:
                with candado:
                    estado_r["fallos"].append(ultimo_error)

    obreros = []
    for _ in range(max(2, min(conexiones, n_trozos))):
        h = threading.Thread(target=trabajador)
        h.start()
        obreros.append(h)
    for h in obreros:
        h.join()
    if estado_r["fallos"]:
        try:
            os.remove(destino)
        except OSError:
            pass
        return False
    try:
        return os.path.getsize(destino) == esperado
    except OSError:
        return False


def _version_mayor(remota, local):
    def partes(v):
        return [int(x) for x in v.strip().split(".") if x.isdigit()]
    return partes(remota) > partes(local)

# ---------- Errores en español simple (1.18) ----------
# Regla del dueño tras la falla de la 1.17 (en Podcast, al darle
# a VER, detrás del visor se veía "expected str, bytes or
# os.PathLike object, not NoneType"): NINGÚN error técnico ni
# en inglés puede llegar a la pantalla. error_amable() traduce
# cualquier excepción a un mensaje claro en español; los
# mensajes que ya vienen en español del motor pasan igual.

_MARCAS_ERROR_TECNICO = (
    "expected str", "nonetype", "traceback", "errno", "0x",
    "http error", "urlerror", "ssl", "timed out", "timeout",
    "connection", "failed to", "no such file", "permission",
    "denied", "invalid argument", "typeerror", "valueerror",
    "keyerror", "attributeerror", "runtimeerror", "oserror",
    "decode", "codec", "ffmpeg version", "traceback (most",
)


def error_amable(e, contexto="video"):
    """El texto de error que SÍ puede ver el usuario: en
    español simple. Si el mensaje original parece técnico o
    está en inglés, se cambia por uno claro según el
    contexto; si ya es un mensaje en español del programa,
    se devuelve tal cual."""
    texto = str(e or "").strip()
    bajo = texto.lower()
    if texto and not any(m in bajo for m in _MARCAS_ERROR_TECNICO):
        # Heurística simple: si el mensaje trae palabras
        # típicas del inglés técnico, se traduce; si no, pasa.
        ingles = (" the ", " is ", " not ", "error:", "failed",
                  "unable", "cannot", "could not", "missing")
        if not any(p in " " + bajo + " " for p in ingles):
            return texto
    if contexto == "descarga":
        return ("No se pudo bajar ese video. Revisa que el "
                "link esté completo y que tengas internet, y "
                "vuelve a intentarlo.")
    if contexto == "en vivo":
        return ("No se pudo conectar con ese en vivo. Revisa "
                "el link y tu internet, y vuelve a intentarlo.")
    return ("Algo salió mal con ese video. Revisa el link e "
            "inténtalo de nuevo.")


# ---------- Historial de actividad (logs del programa) ----------
ARCHIVO_HISTORIAL = os.path.expanduser("~/ChipeoClip/historial.jsonl")


def registrar_evento(tipo, detalle="", ruta_historial=None):
    """Agrega un evento al historial (una línea JSON por evento).

    Si el registro falla por lo que sea, el programa sigue como si
    nada: el historial nunca puede tumbar un trabajo (try silencioso).
    """
    try:
        import datetime
        ruta = ruta_historial or ARCHIVO_HISTORIAL
        carpeta = os.path.dirname(ruta)
        if carpeta:
            os.makedirs(carpeta, exist_ok=True)
        evento = {
            "fecha": datetime.datetime.now().isoformat(timespec="seconds"),
            "tipo": tipo,
            "detalle": str(detalle),
        }
        with open(ruta, "a", encoding="utf-8") as f:
            f.write(json.dumps(evento, ensure_ascii=False) + "\n")
        return evento
    except Exception:
        return None


def leer_historial(ruta_historial=None):
    """Lee el historial completo, del evento más viejo al más nuevo."""
    ruta = ruta_historial or ARCHIVO_HISTORIAL
    eventos = []
    try:
        with open(ruta, encoding="utf-8") as f:
            for linea in f:
                linea = linea.strip()
                if not linea:
                    continue
                try:
                    eventos.append(json.loads(linea))
                except ValueError:
                    continue  # línea dañada: se salta, no se cae
    except OSError:
        pass
    return eventos


def resumen_historial(eventos):
    """Resumen para la ventana Historial: ¿sacó clip el programa?

    - total_clips: cuántos clips se han creado (eventos clip_creado).
    - ultimo_clip: el evento del último clip creado, o None.
    - ultimo_trabajo: el último trabajo terminado, con clip
      (trabajo_con_clip) o sin clip (trabajo_sin_clip, con el motivo).
    """
    clips = [e for e in eventos if e.get("tipo") == "clip_creado"]
    trabajos = [e for e in eventos
                if e.get("tipo") in ("trabajo_con_clip", "trabajo_sin_clip")]
    return {
        "total_clips": len(clips),
        "ultimo_clip": clips[-1] if clips else None,
        "ultimo_trabajo": trabajos[-1] if trabajos else None,
    }


# ---------- Mis clips guardados (1.26, punto D) ----------
# La misma regla de la web: los clips GUARDADOS tienen un
# tope según la licencia activa — usuario/free 10,
# administrador 50, dueño 100 — y se quedan 30 días. El
# registro guarda la FICHA de cada clip (ruta, fecha, modo,
# motivo); al pasar el tope sale la ficha más vieja (el
# archivo sigue en su carpeta; lo que se acaba es el cupo
# de guardados, igual que en la página).
ARCHIVO_MIS_CLIPS = os.path.expanduser(
    "~/ChipeoClip/mis_clips.json")
TOPES_MIS_CLIPS = {"dueno": 100, "administrador": 50,
                   "usuario": 10}
DIAS_MIS_CLIPS = 30


def rol_licencia_guardada(ruta_licencia=None):
    """El rol de la licencia guardada en esta computadora
    ("dueno" / "administrador" / "usuario"); sin licencia
    guardada, "usuario" (la regla free)."""
    ruta = ruta_licencia or ARCHIVO_LICENCIA
    try:
        with open(ruta, encoding="utf-8") as f:
            clave = f.read().split("|")[0].strip()
        return rol_de_la_clave(_limpiar_clave(clave))
    except Exception:
        return "usuario"


def tope_mis_clips(ruta_licencia=None):
    """Cuántos clips guardados deja la licencia activa."""
    return TOPES_MIS_CLIPS.get(
        rol_licencia_guardada(ruta_licencia), 10)


def cargar_mis_clips(ruta_registro=None):
    """Las fichas de Mis clips, de la más nueva a la más
    vieja, ya limpias: fuera las de más de 30 días y las
    cuyo archivo ya no existe."""
    import datetime
    ruta = ruta_registro or ARCHIVO_MIS_CLIPS
    try:
        with open(ruta, encoding="utf-8") as f:
            datos = json.load(f)
    except (OSError, ValueError):
        return []
    if not isinstance(datos, list):
        return []
    limite = datetime.datetime.now() - datetime.timedelta(
        days=DIAS_MIS_CLIPS)
    salida = []
    for e in datos:
        if not isinstance(e, dict) or not e.get("ruta"):
            continue
        if not os.path.isfile(e["ruta"]):
            continue
        try:
            fecha = datetime.datetime.fromisoformat(
                e.get("fecha", ""))
        except ValueError:
            continue
        if fecha < limite:
            continue
        salida.append({"ruta": e["ruta"],
                       "fecha": e.get("fecha", ""),
                       "modo": e.get("modo", ""),
                       "motivo": e.get("motivo", "")})
    salida.sort(key=lambda e: e["fecha"], reverse=True)
    return salida


def _guardar_mis_clips(fichas, ruta_registro=None):
    ruta = ruta_registro or ARCHIVO_MIS_CLIPS
    try:
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(fichas, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def registrar_mis_clip(ruta_clip, modo="", motivo="",
                       ruta_registro=None,
                       ruta_licencia=None):
    """Anota un clip en Mis clips y aplica el tope de la
    licencia: si se pasa, salen las fichas más viejas.
    Devuelve (guardados, tope). Nunca tumba un trabajo."""
    import datetime
    try:
        fichas = cargar_mis_clips(ruta_registro)
        fichas = [e for e in fichas
                  if os.path.abspath(e["ruta"])
                  != os.path.abspath(ruta_clip)]
        fichas.insert(0, {
            "ruta": ruta_clip,
            "fecha": datetime.datetime.now().isoformat(
                timespec="seconds"),
            "modo": modo, "motivo": motivo})
        tope = tope_mis_clips(ruta_licencia)
        fichas = fichas[:tope]
        _guardar_mis_clips(fichas, ruta_registro)
        return len(fichas), tope
    except Exception:
        return 0, tope_mis_clips(ruta_licencia)


def poner_motivo_mis_clip(ruta_clip, motivo,
                          ruta_registro=None):
    """Actualiza el motivo de la ficha de un clip (el
    monitor lo afina con los ojos después de cortarlo)."""
    try:
        fichas = cargar_mis_clips(ruta_registro)
        for e in fichas:
            if os.path.abspath(e["ruta"]) \
                    == os.path.abspath(ruta_clip):
                e["motivo"] = motivo
        _guardar_mis_clips(fichas, ruta_registro)
    except Exception:
        pass


# ---------- Panel de clientes (registro local del dueño) ----------
ARCHIVO_CLIENTES = os.path.expanduser("~/ChipeoClip/clientes.json")


def cargar_clientes(ruta_clientes=None):
    """Lee el registro local de clientes; lista vacía si no hay."""
    ruta = ruta_clientes or ARCHIVO_CLIENTES
    try:
        with open(ruta, encoding="utf-8") as f:
            datos = json.load(f)
        if isinstance(datos, list):
            return [c for c in datos if isinstance(c, dict)]
    except (OSError, ValueError):
        pass
    return []


def guardar_clientes(clientes, ruta_clientes=None):
    ruta = ruta_clientes or ARCHIVO_CLIENTES
    carpeta = os.path.dirname(ruta)
    if carpeta:
        os.makedirs(carpeta, exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(clientes, f, ensure_ascii=False, indent=2)
    return clientes


def correo_simple_valido(correo):
    """Validación simple de correo: que tenga '@' y '.' después."""
    correo = (correo or "").strip()
    if "@" not in correo:
        return False
    return "." in correo.split("@", 1)[1]


def agregar_cliente(nombre, clave, correo="", ruta_clientes=None,
                    fecha_registro=None):
    """Agrega un cliente validando su clave de licencia y su correo.

    Devuelve el dict del cliente. Lanza ValueError si el nombre está
    vacío, el correo no pasa la validación simple, la clave no es
    válida o esa serie ya estaba registrada.
    """
    import datetime
    nombre = (nombre or "").strip()
    clave = (clave or "").strip().upper()
    correo = (correo or "").strip()
    if not nombre:
        raise ValueError("Escribe el nombre del cliente.")
    if not correo_simple_valido(correo):
        raise ValueError("Ese correo no se ve válido. Revísalo: debe "
                         "tener @ y un punto, como nombre@correo.com.")
    if not clave_valida(clave):
        raise ValueError("Esa clave de licencia no es válida. Revísala bien.")
    serie = clave.split("-")[1]
    clientes = cargar_clientes(ruta_clientes)
    if any(c.get("serie") == serie for c in clientes):
        raise ValueError(f"Ya hay un cliente con la serie {serie}.")
    fecha = fecha_registro or datetime.date.today()
    cliente = {
        "nombre": nombre,
        "clave": clave,
        "serie": serie,
        "correo": correo,
        "fecha_registro": fecha.isoformat(),
    }
    clientes.append(cliente)
    guardar_clientes(clientes, ruta_clientes)
    return cliente


def correos_de_clientes(clientes):
    """Todos los correos de los clientes, separados por coma."""
    return ", ".join(c["correo"] for c in clientes if c.get("correo"))


def eliminar_cliente(serie, ruta_clientes=None):
    """Borra el cliente con esa serie. Devuelve True si lo borró."""
    clientes = cargar_clientes(ruta_clientes)
    nuevos = [c for c in clientes if c.get("serie") != serie]
    if len(nuevos) == len(clientes):
        return False
    guardar_clientes(nuevos, ruta_clientes)
    return True


def estado_cliente(cliente, hoy=None):
    """Estado de la licencia de un cliente, por su fecha de registro.

    Misma lógica de texto_vigencia: el dueño no vence; los clientes
    tienen los días de su clave desde su registro (los codificados
    en la serie desde la 1.13; 30 si la clave es de las viejas).
    Devuelve dict con activa (bool), vence (fecha o None si no
    vence), dias_restantes (o None) y texto.
    """
    import datetime
    hoy = hoy or datetime.date.today()
    try:
        fecha = datetime.date.fromisoformat(
            str(cliente.get("fecha_registro", "")))
    except ValueError:
        fecha = hoy
    clave = str(cliente.get("clave", ""))
    texto = texto_vigencia(clave, fecha)
    serie = str(cliente.get("serie", ""))
    if serie.startswith("DUENO"):
        return {"activa": True, "vence": None, "dias_restantes": None,
                "texto": texto}
    vence = fecha + datetime.timedelta(days=dias_vigencia_de(clave))
    dias = (vence - hoy).days
    return {"activa": dias >= 0, "vence": vence, "dias_restantes": dias,
            "texto": texto}



# ---------- Patrocinios (registro local del dueño) ----------
ARCHIVO_PATROCINIOS = os.path.expanduser("~/ChipeoClip/patrocinios.json")


def cargar_patrocinios(ruta_patrocinios=None):
    """Lee el registro local de patrocinadores; lista vacía si no hay."""
    ruta = ruta_patrocinios or ARCHIVO_PATROCINIOS
    try:
        with open(ruta, encoding="utf-8") as f:
            datos = json.load(f)
        if isinstance(datos, list):
            return [c for c in datos if isinstance(c, dict)]
    except (OSError, ValueError):
        pass
    return []


def guardar_patrocinios(patrocinios, ruta_patrocinios=None):
    ruta = ruta_patrocinios or ARCHIVO_PATROCINIOS
    carpeta = os.path.dirname(ruta)
    if carpeta:
        os.makedirs(carpeta, exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(patrocinios, f, ensure_ascii=False, indent=2)
    return patrocinios


ANIMACIONES_PATRO = ("suave", "desliza", "izquierda", "sube",
                     "zoom", "fijo", "cintillo")
POSICIONES_PATRO = ("abajo-derecha", "abajo-izquierda",
                    "arriba-derecha", "arriba-izquierda")
# 1.28: entrada y salida del patrocinio por separado (las
# mismas claves que entiende el motor) + posición "libre".
ANIM_ENTRADA_PATRO_GUI = ("fijo", "aparecer", "desde-izquierda",
                          "desde-derecha", "desde-arriba",
                          "desde-abajo", "desliza-esquina",
                          "zoom-entra", "rebote", "giro")
ANIM_SALIDA_PATRO_GUI = ("fijo", "desvanecer", "salir-izquierda",
                         "salir-derecha", "salir-arriba",
                         "salir-abajo")

# Tamaños de la marca de agua del usuario (1.15): fracción del
# ancho del video que ocupa su imagen. "Muy pequeña" es el
# tamaño mínimo que pidió el dueño; "Normal" es el de siempre.
_MARCA_TAMANOS = {"Muy pequeña": 0.07, "Pequeña": 0.12,
                  "Normal": 0.20, "Grande": 0.30}

# Cámara de Gamer EN el video fuente (1.16): esquina elegible
# y tamaño del recorte, con su texto en español para la
# pantalla y su clave para el motor.
_ESQUINA_TXT_A_CLAVE = {
    "Automática": "auto",
    "Arriba a la derecha": "sup_der",
    "Arriba a la izquierda": "sup_izq",
    "Abajo a la derecha": "inf_der",
    "Abajo a la izquierda": "inf_izq",
}
_ESQUINA_CLAVE_A_TXT = {v: k for k, v in _ESQUINA_TXT_A_CLAVE.items()}
_CAM_TAMANOS = {"Chica": 0.25, "Normal": 0.33, "Grande": 0.45}


def _combo_opciones(parent, variable, opciones, width=18, font=None,
                    command=None, formato_libre=None):
    """Lista desplegable (1.24) que reemplaza un grupo de
    circulitos (radio buttons), como pidió el dueño con foto:
    igual que el «Tamaño: Normal» de la marca de agua, él abre
    la lista y selecciona. `opciones` es una lista de
    (texto_visible, valor_interno): la variable sigue
    guardando EXACTAMENTE el mismo valor interno de siempre
    (compatibilidad total con la configuración guardada), y
    si el valor cambia por otro camino (cargar el estado de
    un modo, el campo de segundos escritos), la lista se
    actualiza sola para mostrar lo que vale. `command` se
    llama tras cada elección, como el command de los radios.
    `formato_libre` (opcional) convierte un valor que no
    está en la lista en el texto a mostrar (p. ej. los
    segundos escritos a mano en Duración)."""
    pares = [(str(texto), valor) for texto, valor in opciones]
    textos = [t for t, _v in pares]
    mapa = dict(pares)
    try:
        actual = variable.get()
    except tk.TclError:
        actual = None
    inicial = next((t for t, v in pares if v == actual), None)
    if inicial is None and formato_libre is not None \
            and actual is not None:
        try:
            inicial = formato_libre(actual)
        except Exception:
            inicial = None
    if inicial is None:
        inicial = textos[0] if textos else ""
    txt = tk.StringVar(value=inicial)
    combo = ttk.Combobox(parent, textvariable=txt, values=textos,
                         state="readonly", width=width,
                         font=font or ("Segoe UI", 10))

    def _al_elegir(_e=None):
        elegido = txt.get()
        if elegido in mapa:
            variable.set(mapa[elegido])
            if command is not None:
                command()

    combo.bind("<<ComboboxSelected>>", _al_elegir)

    def _refrescar(*_args):
        try:
            v = variable.get()
        except tk.TclError:
            return
        for t, val in pares:
            if val == v:
                if txt.get() != t:
                    txt.set(t)
                return
        if formato_libre is not None:
            try:
                libre = formato_libre(v)
            except Exception:
                return
            if txt.get() != libre:
                txt.set(libre)

    variable.trace_add("write", _refrescar)
    return combo

# Letras elegibles para los subtítulos/textos (1.22, punto
# G): el listado de fuentes (las que trae Windows), los
# tamaños y los colores. El color va en formato ASS
# (&HAABBGGRR), que es el que quema el motor.
_FUENTES_TEXTO = ["La de siempre", "Arial", "Arial Black",
                  "Verdana", "Tahoma", "Impact", "Georgia",
                  "Trebuchet MS", "Comic Sans MS", "Montserrat"]
_TAMANOS_TEXTO = {"Pequeño": 0.8, "Normal": 1.0,
                  "Grande": 1.35, "Muy grande": 1.7}
_COLORES_TEXTO = {"Blanco": "&HFFFFFF", "Amarillo": "&H00FFFF",
                  "Celeste": "&HF8BD38", "Rojo": "&H3C3CFF",
                  "Verde": "&H3CFF78", "Rosa": "&HB469FF",
                  "Naranja": "&H1E96FF"}
# 1.26: el color de RESALTE del karaoke (la palabra que está
# sonando), elegible como en la web. Valores ASS (AABBGGRR).
_COLORES_RESALTE = {"Azul": "&HFF0000", "Amarillo": "&H00FFFF",
                    "Rojo": "&H0000FF", "Celeste": "&HF8BD38",
                    "Verde manzana": "&H35E6A3",
                    "Rosado": "&HB469FF"}
# 1.26: los encuadres del clip vertical, como en la web.
_ENCUADRES = {"zoom": "Zoom al que habla (pantalla completa)",
              "borroso": "Fondo borroso elegante"}
_CAM_TAMANO_TXT = {v: k for k, v in _CAM_TAMANOS.items()}


def agregar_patrocinador(nombre, enlace, logo="", ruta_patrocinios=None,
                         animacion="suave", posicion="abajo-derecha",
                         segundos=5, repetir=0, en_clips=True,
                         logos=None, rotar_seg=5, anim_entrada="",
                         anim_salida="", pos_x=None, pos_y=None):
    """Agrega un patrocinador validando nombre y enlace (http/https).

    El logo funciona como la marca de agua (imagen con fondo
    transparente sobre el video), pero con animación: animacion,
    posicion (esquina), segundos en pantalla y repetir (cada cuántos
    segundos vuelve a salir; 0 = solo una vez al principio).
    """
    nombre = (nombre or "").strip()
    enlace = (enlace or "").strip()
    logo = (logo or "").strip()
    if not nombre:
        raise ValueError("Escribe el nombre del patrocinador.")
    # 1.27 (falla EN VIVO del dueño): agregar un logo
    # pedía enlace y NO agregaba nada — él no usa
    # ningún enlace; al elegir su imagen desde la PC,
    # la ruta local quedaba en el campo «enlace» y la
    # validación de URL lo bloqueaba. Ahora el enlace
    # es OPCIONAL y jamás bloquea agregar la imagen:
    # si en ese campo hay una RUTA LOCAL, eso es el
    # logo (se mueve a su sitio y el enlace queda
    # vacío); la subida de archivo y el enlace son
    # entradas separadas y una ruta local nunca pasa
    # por la validación de enlace.
    def _es_ruta_local(txt):
        return bool(txt) and (
            os.path.isfile(txt)
            or (len(txt) > 2 and txt[1] == ":")
            or txt.startswith(("\\\\", "/", "~"))
            or txt.lower().endswith(
                (".png", ".jpg", ".jpeg", ".webp", ".gif")))
    if enlace and _es_ruta_local(enlace):
        if not logo:
            logo = enlace
        enlace = ""
    # Un enlace con texto que no es http(s) tampoco
    # bloquea: se guarda tal cual (simplemente no
    # será un enlace navegable) — agregar el logo
    # manda.
    if animacion not in ANIMACIONES_PATRO:
        animacion = "suave"
    if posicion not in POSICIONES_PATRO and posicion != "libre":
        posicion = "abajo-derecha"
    try:
        segundos = int(segundos)
    except (TypeError, ValueError):
        segundos = 5
    try:
        repetir = int(repetir)
    except (TypeError, ValueError):
        repetir = 0
    # 1.28: campos nuevos validados — imágenes del cintillo
    # (solo las que existen), intervalo de rotación, entrada y
    # salida por separado y la posición libre del mouse.
    _logos_ok = []
    for _r in (logos or []):
        _r = str(_r or "").strip()
        if _r and os.path.isfile(_r) and _r not in _logos_ok:
            _logos_ok.append(_r)
    try:
        rotar_seg = int(rotar_seg)
    except (TypeError, ValueError):
        rotar_seg = 5
    if anim_entrada not in ANIM_ENTRADA_PATRO_GUI:
        anim_entrada = ""
    if anim_salida not in ANIM_SALIDA_PATRO_GUI:
        anim_salida = ""
    try:
        pos_x = float(pos_x)
        pos_y = float(pos_y)
        if not (0.0 <= pos_x <= 1.0 and 0.0 <= pos_y <= 1.0):
            pos_x = pos_y = None
    except (TypeError, ValueError):
        pos_x = pos_y = None
    patrocinios = cargar_patrocinios(ruta_patrocinios)
    patrocinador = {"nombre": nombre, "enlace": enlace, "logo": logo,
                    "animacion": animacion, "posicion": posicion,
                    "segundos": max(1, segundos),
                    "repetir": max(0, repetir),
                    "en_clips": bool(en_clips),
                    "logos": _logos_ok,
                    "rotar_seg": max(1, rotar_seg),
                    "anim_entrada": anim_entrada,
                    "anim_salida": anim_salida,
                    "pos_x": pos_x, "pos_y": pos_y}
    patrocinios.append(patrocinador)
    guardar_patrocinios(patrocinios, ruta_patrocinios)
    return patrocinador


def patrocinio_activo_para_clips(patrocinios=None):
    """El primer patrocinador marcado 'Mostrar en los clips' y con un
    logo que exista: ese es el que sale sobre los clips. None si no hay.
    """
    if patrocinios is None:
        patrocinios = cargar_patrocinios()
    for pat in patrocinios:
        if pat.get("en_clips", True) and (
                (pat.get("logo") and os.path.isfile(pat["logo"]))
                or pat.get("nombre")):
            return {
                "logo": pat.get("logo", ""),
                "texto": pat.get("nombre", ""),
                "animacion": pat.get("animacion", "suave"),
                "posicion": pat.get("posicion", "abajo-derecha"),
                "segundos": pat.get("segundos", 5),
                "repetir": pat.get("repetir", 0),
                # 1.28: cintillo rotando, entrada/salida y la
                # posición libre viajan al motor tal cual.
                "logos": [r for r in (pat.get("logos") or [])
                          if r and os.path.isfile(r)],
                "rotar_seg": pat.get("rotar_seg", 5),
                "anim_entrada": pat.get("anim_entrada", ""),
                "anim_salida": pat.get("anim_salida", ""),
                "pos_x": pat.get("pos_x"),
                "pos_y": pat.get("pos_y"),
            }
    return None


def eliminar_patrocinador(nombre, ruta_patrocinios=None):
    patrocinios = cargar_patrocinios(ruta_patrocinios)
    nuevos = [c for c in patrocinios if c.get("nombre") != nombre]
    if len(nuevos) == len(patrocinios):
        return False
    guardar_patrocinios(nuevos, ruta_patrocinios)
    return True


def texto_banner_patrocinios(patrocinios):
    """Texto del encabezado: 'Patrocinado por: A · B'. Vacío si no hay."""
    nombres = [c.get("nombre", "") for c in patrocinios
               if c.get("nombre")]
    if not nombres:
        return ""
    return "Patrocinado por: " + " · ".join(nombres)


def resumen_clientes(clientes, hoy=None):
    """Conteo del panel: total, con licencia activa y vencida."""
    activos = sum(1 for c in clientes if estado_cliente(c, hoy)["activa"])
    return {"total": len(clientes), "activos": activos,
            "vencidos": len(clientes) - activos}


ARCHIVO_LICENCIA = os.path.expanduser("~/ChipeoClip/licencia.txt")
# Configuración vieja (solo la ruta de la carpeta, en texto plano). Se
# sigue leyendo por compatibilidad; la configuración nueva va en JSON.
ARCHIVO_CONFIG = os.path.expanduser("~/ChipeoClip/config.txt")
ARCHIVO_CONFIG_JSON = os.path.expanduser("~/ChipeoClip/config.json")
CARPETA_DEFECTO = os.path.expanduser("~/ChipeoClip")

_CONFIG_DEFECTO = {
    "carpeta": None,
    "iniciar_con_windows": False,
    "iniciar_minimizado": False,
    "tema": "oscuro",
    "correo_programa": "",
    "angulo_podcast": "mitad",
    "marca_tamano": "Normal",
    "limite_videos_dia_free": 3,
    "uso_videos_dia": {"fecha": "", "cantidad": 0},
    # 1.18: perfil de trabajo calculado por la auto-optimización
    # para ESTA computadora (optimizador_pc); None hasta que se
    # analiza la primera vez.
    "perfil_pc": None,
    # 1.18: conteo de videos gratis POR HUELLA de computadora:
    # {huella_corta: {"fecha": ..., "cantidad": ...}}. Borrar el
    # programa y reinstalar NO reinicia la prueba de esa PC,
    # porque la huella sale del hardware, no de este archivo.
    "uso_free_por_huella": {},
    # 1.19: Retransmitir en vivo — el link del canal/live
    # cargado y la clave de retransmisión de Facebook se
    # guardan SOLO en esta computadora (este config local);
    # la clave nunca sale de aquí ni se sube a ningún lado.
    "retransmision_link": "",
    "clave_retransmision": "",
    # 1.22: letras elegibles de los subtítulos/textos
    # (punto G) y la duración escrita del En vivo (punto
    # H). Sin estas claves aquí, guardar_config_datos las
    # DESCARTABA al guardar y la elección se perdía.
    "texto_fuente": "La de siempre",
    "texto_tamano": "Normal",
    "texto_color": "Blanco",
    # 1.26: color de resalte del karaoke y encuadre de los
    # clips verticales, elegibles y guardados como en la
    # web (ver _COLORES_RESALTE y _ENCUADRES).
    "resalte_color": "Amarillo",
    "encuadre": "zoom",
    "duracion_envivo": 30,
    # 1.22 (área de pago): el link de pago de PayPal del
    # dueño, configurable por él (en Clientes). Vacío hasta
    # que cree su cuenta PayPal Business y lo pegue: el
    # programa NUNCA inventa un link de pago.
    "link_pago_paypal": "",
}


def cargar_config_datos(ruta_json=None, ruta_vieja=None):
    """Lee la configuración guardada y devuelve un dict completo.

    Orden: primero el JSON nuevo (config.json). Si no existe o no se
    puede leer, se mira el archivo viejo (config.txt), que guardaba solo
    la ruta de la carpeta en texto plano, y esa ruta se toma como la
    carpeta guardada. Lo que no esté guardado queda con su valor por
    defecto (opciones de inicio apagadas, tema oscuro, sin carpeta).
    """
    ruta_json = ruta_json or ARCHIVO_CONFIG_JSON
    ruta_vieja = ruta_vieja or ARCHIVO_CONFIG
    datos = dict(_CONFIG_DEFECTO)
    datos["uso_videos_dia"] = dict(datos["uso_videos_dia"])
    try:
        with open(ruta_json, encoding="utf-8") as f:
            guardado = json.load(f)
        if isinstance(guardado, dict):
            for clave in datos:
                if clave in guardado:
                    datos[clave] = guardado[clave]
            datos["iniciar_con_windows"] = bool(datos["iniciar_con_windows"])
            datos["iniciar_minimizado"] = bool(datos["iniciar_minimizado"])
            datos["tema"] = ("claro" if str(datos["tema"]).lower() == "claro"
                             else "oscuro")
            datos["correo_programa"] = str(datos["correo_programa"] or "")
            if datos.get("angulo_podcast") not in ("mitad", "duo",
                                                   "grupo",
                                                   "hablante"):
                datos["angulo_podcast"] = "mitad"
            datos["limite_videos_dia_free"] = _limite_dia_valido(
                datos.get("limite_videos_dia_free"))
            datos["uso_videos_dia"] = _uso_dia_valido(
                datos.get("uso_videos_dia"))
            if not isinstance(datos.get("perfil_pc"), dict):
                datos["perfil_pc"] = None
            datos["uso_free_por_huella"] = _uso_huella_valido(
                datos.get("uso_free_por_huella"))
            datos["retransmision_link"] = str(
                datos.get("retransmision_link") or "")
            datos["clave_retransmision"] = str(
                datos.get("clave_retransmision") or "")
            carpeta = datos["carpeta"]
            if not carpeta or not os.path.isdir(str(carpeta)):
                datos["carpeta"] = None
            return datos
    except (OSError, ValueError):
        pass
    # Compatibilidad: el archivo viejo solo traía la ruta de la carpeta.
    try:
        with open(ruta_vieja, encoding="utf-8") as f:
            ruta = f.read().strip()
        if ruta and os.path.isdir(ruta):
            datos["carpeta"] = ruta
    except OSError:
        pass
    return datos


def guardar_config_datos(datos, ruta_json=None):
    """Guarda la configuración en el JSON nuevo. Devuelve el dict final."""
    ruta_json = ruta_json or ARCHIVO_CONFIG_JSON
    salida = dict(_CONFIG_DEFECTO)
    for clave in salida:
        if clave in datos:
            salida[clave] = datos[clave]
    salida["iniciar_con_windows"] = bool(salida["iniciar_con_windows"])
    salida["iniciar_minimizado"] = bool(salida["iniciar_minimizado"])
    salida["tema"] = ("claro" if str(salida["tema"]).lower() == "claro"
                      else "oscuro")
    salida["correo_programa"] = str(salida["correo_programa"] or "")
    if salida.get("angulo_podcast") not in ("mitad", "duo", "grupo",
                                            "hablante"):
        salida["angulo_podcast"] = "mitad"
    if salida.get("marca_tamano") not in _MARCA_TAMANOS:
        salida["marca_tamano"] = "Normal"
    salida["limite_videos_dia_free"] = _limite_dia_valido(
        salida.get("limite_videos_dia_free"))
    salida["uso_videos_dia"] = _uso_dia_valido(salida.get("uso_videos_dia"))
    if not isinstance(salida.get("perfil_pc"), dict):
        salida["perfil_pc"] = None
    salida["uso_free_por_huella"] = _uso_huella_valido(
        salida.get("uso_free_por_huella"))
    salida["retransmision_link"] = str(
        salida.get("retransmision_link") or "")
    salida["clave_retransmision"] = str(
        salida.get("clave_retransmision") or "")
    # 1.22: las letras elegibles solo aceptan valores del
    # listado; la duración del En vivo, entre 5 y 180 s.
    if salida.get("texto_fuente") not in _FUENTES_TEXTO:
        salida["texto_fuente"] = "La de siempre"
    if salida.get("texto_tamano") not in _TAMANOS_TEXTO:
        salida["texto_tamano"] = "Normal"
    if salida.get("texto_color") not in _COLORES_TEXTO:
        salida["texto_color"] = "Blanco"
    if salida.get("resalte_color") not in _COLORES_RESALTE:
        salida["resalte_color"] = "Amarillo"
    if salida.get("encuadre") not in _ENCUADRES:
        salida["encuadre"] = "zoom"
    try:
        salida["duracion_envivo"] = max(
            5, min(180, int(salida.get("duracion_envivo"))))
    except (TypeError, ValueError):
        salida["duracion_envivo"] = 30
    salida["link_pago_paypal"] = str(
        salida.get("link_pago_paypal") or "").strip()
    carpeta_dir = os.path.dirname(ruta_json)
    if carpeta_dir:
        os.makedirs(carpeta_dir, exist_ok=True)
    with open(ruta_json, "w", encoding="utf-8") as f:
        json.dump(salida, f, ensure_ascii=False, indent=2)
    return salida


def carpeta_por_defecto_instalacion():
    """Carpeta por defecto al primer arranque, ligada a la instalación.

    Es una carpeta "ChipeoClip" junto a donde está el programa instalado
    (la carpeta del .exe). Si ahí no se puede escribir (ej. Archivos de
    programa), se cae a la carpeta por defecto del usuario (~/ChipeoClip).
    """
    try:
        if getattr(sys, "frozen", False):
            base = os.path.dirname(sys.executable)
        else:
            base = os.path.dirname(os.path.abspath(__file__))
        candidata = os.path.join(base, "ChipeoClip")
        os.makedirs(candidata, exist_ok=True)
        # Prueba real de escritura antes de aceptarla como carpeta base.
        prueba = os.path.join(candidata, ".prueba_escritura")
        with open(prueba, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(prueba)
        return candidata
    except OSError:
        return CARPETA_DEFECTO


def _aplicar_inicio_con_windows(activo, iniciar_minimizado=False):
    """Crea o borra la entrada de arranque de ChipeoClip en Windows.

    Solo toca el registro en el .exe instalado (sys.frozen). En modo
    prueba (o fuera de Windows) no toca nada y devuelve False: la
    preferencia igual queda guardada en la configuración.
    """
    if not getattr(sys, "frozen", False):
        return False
    try:
        import winreg
    except Exception:
        return False
    ruta_run = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ruta_run, 0,
                            winreg.KEY_SET_VALUE) as clave_reg:
            if activo:
                comando = f'"{sys.executable}"'
                if iniciar_minimizado:
                    comando += " --minimizado"
                winreg.SetValueEx(clave_reg, "ChipeoClip", 0, winreg.REG_SZ,
                                  comando)
            else:
                try:
                    winreg.DeleteValue(clave_reg, "ChipeoClip")
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False
_SAL_LICENCIA = "CHIPEOCLIP::licencia::2026"


def _limpiar_clave(texto):
    """La clave tal como debe compararse: sin la marca BOM
    que el Bloc de notas de Windows mete al principio de los
    archivos de texto, sin espacios ni saltos, en mayúsculas
    (1.25, punto 5: con la BOM pegada, la clave del dueño se
    leía como «\\ufeffCC-…», la firma no coincidía y la
    licencia NO aplicaba aunque la clave era la correcta —
    y el programa se quedaba callado, en «Sin activar»)."""
    return "".join((texto or "").replace("\ufeff", "")
                   .split()).upper()


def generar_clave(serial):
    """Crea una clave de licencia para un número de serie (ej: DUENO1)."""
    serial = _limpiar_clave(serial)
    firma = hashlib.sha256(f"{_SAL_LICENCIA}::{serial}".encode()).hexdigest().upper()[:6]
    return f"CC-{serial}-{firma}"


def clave_valida(clave):
    """Revisa que la clave tenga la firma correcta de su serie."""
    limpia = _limpiar_clave(clave)
    partes = limpia.split("-")
    if len(partes) != 3 or partes[0] != "CC":
        return False
    return generar_clave(partes[1]) == limpia


ARCHIVO_FRUTINOVELA = os.path.expanduser("~/ChipeoClip/frutinovela.txt")
_SAL_FRUTI = "CHIPEOCLIP::frutinovela::2026"


def generar_clave_fruti(serial):
    """Clave del módulo Fruti Novela (se vende aparte de la licencia)."""
    serial = serial.strip().upper()
    firma = hashlib.sha256(f"{_SAL_FRUTI}::{serial}".encode()).hexdigest().upper()[:6]
    return f"FN-{serial}-{firma}"


def clave_fruti_valida(clave):
    partes = clave.strip().upper().split("-")
    if len(partes) != 3 or partes[0] != "FN":
        return False
    return generar_clave_fruti(partes[1]) == clave.strip().upper()


# ---------- Clave de Pollinations del usuario (1.25, punto 13) ----------
# La IA de calidad de Fruti Novela (imágenes buenas y video IA)
# trabaja con la cuenta GRATIS de Pollinations de CADA usuario:
# su clave se guarda en ~/ChipeoClip/fruti_realista.json, que es
# el archivo que fruti_engine ya lee. Los nombres de clave que
# se escriben son EXACTAMENTE los que el motor busca:
# «api_key» (imágenes por su cuenta, _proveedor_imagen_gen y el
# proveedor tipo OpenAI) y «video_api_key» (video IA,
# _config_video; también sirve de respaldo para imágenes).
# Ninguna clave viene precargada en el programa: cada usuario
# crea su cuenta gratis y pega la suya.

ARCHIVO_FRUTI_REALISTA = os.path.expanduser(
    "~/ChipeoClip/fruti_realista.json")
URL_CUENTA_POLLINATIONS = "https://enter.pollinations.ai"
URL_GEN_POLLINATIONS = "https://gen.pollinations.ai"


def _leer_fruti_realista():
    """Lee fruti_realista.json como dict ({} si no hay o falla)."""
    import json
    try:
        with open(ARCHIVO_FRUTI_REALISTA, encoding="utf-8") as f:
            datos = json.load(f)
        return datos if isinstance(datos, dict) else {}
    except Exception:
        return {}


def clave_pollinations_guardada():
    """La clave de Pollinations guardada por el usuario
    («api_key» o «video_api_key» del json). "" si no hay."""
    datos = _leer_fruti_realista()
    return (datos.get("api_key") or datos.get("video_api_key")
            or "").strip()


def guardar_clave_pollinations(clave):
    """Guarda la clave del usuario en fruti_realista.json con
    los nombres que fruti_engine lee («api_key» y
    «video_api_key»), SIN borrar el resto de la configuración
    que ya tuviera el archivo (api_url, modelos…). Devuelve
    la ruta del archivo."""
    import json
    clave = (clave or "").strip()
    if not clave:
        raise ValueError("La clave está vacía.")
    datos = _leer_fruti_realista()
    datos["api_key"] = clave
    datos["video_api_key"] = clave
    os.makedirs(os.path.dirname(ARCHIVO_FRUTI_REALISTA),
                exist_ok=True)
    with open(ARCHIVO_FRUTI_REALISTA, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)
    return ARCHIVO_FRUTI_REALISTA


def probar_clave_pollinations(clave, timeout=20):
    """Comprueba una clave de Pollinations con UNA llamada
    mínima al servicio (el saldo de la cuenta; si ese camino
    no responde, la lista de modelos). Devuelve
    (funciona, mensaje_en_español)."""
    import urllib.error
    import urllib.request
    clave = (clave or "").strip()
    if not clave:
        return False, ("Primero pega tu clave en la casilla "
                       "y después dale a «Probar clave».")
    ultimo_error = ""
    for ruta in ("/account/balance", "/v1/models"):
        req = urllib.request.Request(
            URL_GEN_POLLINATIONS + ruta,
            headers={"Authorization": f"Bearer {clave}",
                     "User-Agent": "ChipeoClip/1.25"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                r.read(200)
            return True, ("¡Tu clave funciona! Tu Fruti Novela "
                          "ya puede usar la IA de calidad.")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                return False, ("Esa clave no funciona: el "
                               "servicio la rechazó. Cópiala "
                               "de nuevo de tu cuenta de "
                               "Pollinations y pégala tal cual.")
            ultimo_error = f"el servicio respondió {e.code}"
        except Exception:
            ultimo_error = "no hubo conexión con el servicio"
    return False, ("No se pudo comprobar tu clave: "
                   f"{ultimo_error}. Revisa tu internet e "
                   "inténtalo de nuevo.")


# ---------- Claves con días codificados (generador del dueño, 1.13) ----------
# Desde la 1.13 el dueño puede GENERAR claves cuya SERIE lleva los días
# de vigencia codificados al final: ...D<dias> (ej: K7X2P9D7 = 7 días).
# El formato de la clave NO cambia (CC-SERIE-FIRMA / FN-SERIE-FIRMA,
# con la misma firma de siempre), así que clave_valida() y
# clave_fruti_valida() no se tocan y TODAS las claves viejas siguen
# validando igual que antes: sin días codificados valen DIAS_LICENCIA
# (30 días); la del dueño (serie DUENO...) sigue siendo de por vida.

def dias_de_la_clave(clave):
    """Días de vigencia codificados en la serie de una clave.

    Devuelve el número de días si la serie termina en D<numero>
    (ej: ...D7, ...D30, ...D365); None si la clave no lleva días
    codificados (las claves viejas) o si es la del dueño.
    """
    import re
    partes = (clave or "").strip().upper().split("-")
    if len(partes) != 3:
        return None
    serial = partes[1]
    if serial.startswith("DUENO"):
        return None
    m = re.search(r"D(\d{1,4})$", serial)
    if not m:
        return None
    if len(serial[:m.start()]) < 3:
        # Antes de la D final debe quedar una serie de verdad.
        return None
    dias = int(m.group(1))
    return dias if dias > 0 else None


def dias_vigencia_de(clave):
    """Días totales de vigencia de una clave: los codificados en su
    serie si los lleva; si no, DIAS_LICENCIA (30, lo de siempre)."""
    dias = dias_de_la_clave(clave)
    return dias if dias is not None else DIAS_LICENCIA


def generar_clave_con_dias(dias, tipo="licencia", rol="usuario",
                           huella=None):
    """Genera una clave NUEVA de cliente con los días codificados en
    la serie (ver dias_de_la_clave), para que el programa respete esa
    duración al activarla. tipo: "licencia" (CC-...) o "fruti"
    (FN-...). La serie es aleatoria (6 caracteres) + "D" + días, y la
    firma es la misma de siempre. Devuelve la clave completa.

    1.18 — dos cosas nuevas, codificadas en la MISMA serie sin
    cambiar el formato CC-SERIE-FIRMA (las claves viejas siguen
    valiendo igual):
    - rol: "usuario" (la de siempre), "administrador" (la serie
      empieza con ADM) o "dueno" (serie DUENO..., de por vida:
      los días no aplican y se ignoran).
    - huella: la huella corta de la computadora del cliente; si
      se pasa, la serie lleva "...H<huella>" antes de los días y
      la clave SOLO se puede activar en ESA computadora (la
      amarra la huella, ver clave_amarrada_a_esta_pc)."""
    import secrets
    rol_txt = str(rol or "usuario").lower().replace("ñ", "n")
    if rol_txt.startswith("dueno"):
        # Clave de DUEÑO: de por vida, como la de siempre.
        base_d = "".join(secrets.choice(
            "ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(4))
        serial = f"DUENO{base_d}"
        return (generar_clave_fruti(serial) if tipo == "fruti"
                else generar_clave(serial))
    try:
        dias = int(dias)
    except (TypeError, ValueError):
        raise ValueError("Los días deben ser un número entero.")
    if dias <= 0 or dias > 9999:
        raise ValueError("Los días deben ser entre 1 y 9999.")
    alfabeto = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    while True:
        base = "".join(secrets.choice(alfabeto) for _ in range(6))
        # La serie generada nunca puede parecer de dueño ni free.
        if not base.startswith(("DUENO", "FREE")):
            break
    if rol_txt.startswith("admin"):
        base = "ADM" + base[3:]
    huella_txt = str(huella or "").strip().upper()
    if huella_txt:
        if len(huella_txt) < 6 or not all(
                c in "0123456789ABCDEF" for c in huella_txt):
            raise ValueError(
                "La huella de la computadora debe tener al menos "
                "6 caracteres de la huella (letras y números).")
        serial = f"{base}H{huella_txt[:8]}D{dias}"
    else:
        serial = f"{base}D{dias}"
    if tipo == "fruti":
        return generar_clave_fruti(serial)
    return generar_clave(serial)


# ---------- Rol y huella DENTRO de la clave (1.18) ----------

def rol_de_la_clave(clave):
    """El rol codificado en la serie de una clave: "dueno"
    (serie DUENO...), "administrador" (serie ADM...) o
    "usuario" (todo lo demás, incluidas TODAS las claves
    viejas: el rol por defecto de siempre)."""
    partes = (clave or "").strip().upper().split("-")
    serial = partes[1] if len(partes) == 3 else ""
    if serial.startswith("DUENO"):
        return "dueno"
    if serial.startswith("ADM"):
        return "administrador"
    return "usuario"


def huella_de_la_clave(clave):
    """La huella corta de computadora codificada en la serie
    (el tramo H<huella> antes de los días), o None si la clave
    no está amarrada a ninguna computadora (las viejas)."""
    import re
    partes = (clave or "").strip().upper().split("-")
    if len(partes) != 3:
        return None
    # La huella embebida son EXACTAMENTE 8 caracteres seguidos
    # del marcador de días D<dias> (así la escribe el
    # generador). El largo fijo importa: la "D" y los dígitos
    # también son caracteres hex, y sin el fijo la lectura se
    # comería el marcador de días como parte de la huella.
    m = re.search(r"H([0-9A-F]{8})D\d{1,4}$", partes[1])
    return m.group(1) if m else None


def clave_amarrada_a_esta_pc(clave, huella=None):
    """True si la clave se puede usar en ESTA computadora:
    - si no lleva huella codificada, se puede usar en cualquiera
      (compatibilidad con todas las claves viejas);
    - si la lleva, solo en la computadora cuya huella coincide.
    `huella` permite pasar la huella local ya calculada (en las
    pruebas, una simulada); si no, se lee la de esta PC."""
    amarrada = huella_de_la_clave(clave)
    if not amarrada:
        return True
    local = str(huella or "").strip().upper() or huella_corta_local()
    if not local:
        # No se pudo leer la huella de esta PC: no se bloquea al
        # cliente por un fallo de lectura (la amarra fuerte es
        # cuando la huella SÍ se puede comprobar).
        return True
    return local.startswith(amarrada) or amarrada.startswith(
        local[:len(amarrada)])


def registrar_licencia_generada(clave, nombre="", correo="",
                                ruta_clientes=None, fecha_registro=None):
    """Registra en clientes.json una clave recién generada por el
    dueño (con generar_clave_con_dias). El correo es OPCIONAL aquí;
    el vencimiento sale de los días codificados en la propia clave
    (estado_cliente/texto_vigencia ya los leen). Devuelve el dict del
    cliente. Lanza ValueError si la clave no es válida, el correo
    (cuando se escribe) no se ve válido, o esa serie ya estaba."""
    import datetime
    clave = (clave or "").strip().upper()
    nombre = (nombre or "").strip()
    correo = (correo or "").strip()
    if clave.startswith("FN-"):
        if not clave_fruti_valida(clave):
            raise ValueError("Esa clave de Fruti Novela no es válida.")
        tipo = "fruti"
    elif clave_valida(clave):
        tipo = "licencia"
    else:
        raise ValueError("Esa clave de licencia no es válida.")
    if correo and not correo_simple_valido(correo):
        raise ValueError("Ese correo no se ve válido. Revísalo: debe "
                         "tener @ y un punto, como nombre@correo.com.")
    serie = clave.split("-")[1]
    clientes = cargar_clientes(ruta_clientes)
    if any(c.get("serie") == serie for c in clientes):
        raise ValueError(f"Ya hay un cliente con la serie {serie}.")
    fecha = fecha_registro or datetime.date.today()
    cliente = {
        "nombre": nombre or "(sin nombre)",
        "clave": clave,
        "serie": serie,
        "correo": correo,
        "tipo": tipo,
        # 1.18: el rol elegido en el generador y, si la clave va
        # amarrada, la huella de la computadora del cliente.
        "rol": rol_de_la_clave(clave),
        "huella": huella_de_la_clave(clave) or "",
        "fecha_registro": fecha.isoformat(),
    }
    clientes.append(cliente)
    guardar_clientes(clientes, ruta_clientes)
    return cliente


# Separadores que el usuario puede poner en su guion para marcar dónde
# termina un capítulo y empieza el otro: una línea de guiones/iguales, o
# una línea que empiece con "CAPÍTULO 2", "CAPITULO 2:", etc.
_RE_SEPARADOR_CAPITULO = None


def dividir_guion_en_capitulos(guion, n):
    """Divide el guion en n capítulos.

    Si el guion trae separadores, se corta por ahí. Si trae menos partes
    que capítulos pedidos, se REUTILIZA el guion completo para los
    capítulos que falten (así el botón siempre produce los N archivos
    capitulo_1.mp4 ... capitulo_N.mp4 que el usuario pidió).
    """
    import re
    global _RE_SEPARADOR_CAPITULO
    if _RE_SEPARADOR_CAPITULO is None:
        _RE_SEPARADOR_CAPITULO = re.compile(
            r"^\s*(?:-{3,}|={3,}|#{2,}|CAP[IÍ]TULO\s+\d+\s*:?.*)$",
            re.IGNORECASE)
    partes, actual = [], []
    for linea in guion.splitlines():
        if _RE_SEPARADOR_CAPITULO.match(linea):
            if any(l.strip() for l in actual):
                partes.append("\n".join(actual).strip())
            actual = []
            # La línea "CAPÍTULO 2: título" se conserva como título de
            # la parte siguiente; los separadores de guiones no.
            if linea.strip() and linea.strip()[0].isalpha():
                actual.append(linea)
        else:
            actual.append(linea)
    if any(l.strip() for l in actual):
        partes.append("\n".join(actual).strip())
    partes = [p for p in partes if p]
    if not partes:
        return [guion] * n
    if len(partes) >= n:
        # Si hay más partes que capítulos, las sobrantes se juntan en el
        # último capítulo para no perder guion.
        return partes[:n - 1] + ["\n".join(partes[n - 1:])]
    # Menos partes que capítulos: se reutiliza el guion completo en los
    # capítulos restantes (comportamiento simple y predecible por ahora).
    return partes + [guion] * (n - len(partes))


DIAS_LICENCIA = 30
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


def texto_vigencia(clave, fecha_activacion):
    """Texto de vigencia: si vence y cuánto queda, o si es de por vida."""
    import datetime
    partes = clave.strip().upper().split("-")
    serial = partes[1] if len(partes) == 3 else ""
    if serial.startswith("DUENO"):
        return "No vence · Es de por vida"
    vence = fecha_activacion + datetime.timedelta(
        days=dias_vigencia_de(clave))
    quedan = (vence - datetime.date.today()).days
    fecha_txt = f"{vence.day} de {MESES[vence.month - 1]} de {vence.year}"
    if quedan < 0:
        return f"Vencida el {fecha_txt}"
    if quedan == 0:
        return f"Vence hoy, {fecha_txt}"
    return f"Vence el {fecha_txt} · Quedan {quedan} días"


def es_licencia_dueno(clave):
    """True si la clave es la del DUEÑO: la misma condición que usa
    texto_vigencia para 'No vence · Es de por vida' (serie DUENO...)."""
    partes = (clave or "").strip().upper().split("-")
    serial = partes[1] if len(partes) == 3 else ""
    return serial.startswith("DUENO")


def licencia_guardada_es_dueno(ruta_licencia=None):
    """Lee la licencia guardada en esta computadora y dice si es la
    del dueño (clave válida con serie DUENO)."""
    ruta = ruta_licencia or ARCHIVO_LICENCIA
    try:
        with open(ruta, encoding="utf-8-sig") as f:
            contenido = f.read().strip()
    except OSError:
        return False
    clave = _limpiar_clave(contenido.split("|", 1)[0])
    return bool(clave) and clave_valida(clave) \
        and es_licencia_dueno(clave)

# ---------- Límite de videos por día (versión gratis) ----------
# Anti-abuso aprobado por el dueño: la versión gratis/prueba tiene
# un tope de videos por día (configurable, 3 por defecto), además
# del total de prueba. El conteo se guarda con su fecha en el
# config.json y se reinicia solo al cambiar el día. La licencia
# del dueño y la licencia paga de cliente NO tienen tope diario.

def _limite_dia_valido(valor):
    """Normaliza el tope diario guardado: entero entre 0 y 999;
    si no se puede leer, 3 (el valor por defecto)."""
    try:
        return max(0, min(999, int(valor)))
    except (TypeError, ValueError):
        return 3


def _uso_dia_valido(uso):
    """Normaliza el conteo de uso diario guardado."""
    if not isinstance(uso, dict):
        return {"fecha": "", "cantidad": 0}
    try:
        cantidad = max(0, int(uso.get("cantidad", 0)))
    except (TypeError, ValueError):
        cantidad = 0
    return {"fecha": str(uso.get("fecha") or ""), "cantidad": cantidad}


def _uso_huella_valido(uso):
    """Normaliza el conteo gratis por huella guardado en el
    config: {huella_corta: {"fecha": ..., "cantidad": ...}}."""
    if not isinstance(uso, dict):
        return {}
    salida = {}
    for huella, datos_uso in uso.items():
        if isinstance(datos_uso, dict):
            salida[str(huella)] = _uso_dia_valido(datos_uso)
    return salida


# ---------- Huella de ESTA computadora (1.18) ----------
# La huella sale del módulo seguridad_pc (procesador + placa +
# disco + MachineGuid, hash SHA-256). Aquí solo hay envoltorios
# que NUNCA lanzan: si el módulo falta o la PC no deja leer sus
# componentes, devuelven "" y el programa sigue como la 1.17.

def huella_corta_local():
    """La huella corta (12) de ESTA computadora, o ""."""
    if seguridad_pc is None:
        return ""
    try:
        return seguridad_pc.huella_corta()
    except Exception:
        return ""


def huella_local_coincide(huella_guardada):
    """True si la huella guardada es de ESTA computadora
    (acepta la completa, la de hardware o la corta)."""
    if seguridad_pc is None or not huella_guardada:
        return False
    try:
        return seguridad_pc.misma_computadora(huella_guardada)
    except Exception:
        return False


def leer_clave_guardada(ruta_licencia=None):
    """La clave de licencia guardada en esta computadora (o '')."""
    ruta = ruta_licencia or ARCHIVO_LICENCIA
    try:
        with open(ruta, encoding="utf-8-sig") as f:
            contenido = f.read().strip()
    except OSError:
        return ""
    return _limpiar_clave(contenido.split("|", 1)[0])


def licencia_vencida(ruta_licencia=None, hoy=None):
    """True si la licencia guardada ya pasó su fecha de
    vencimiento (1.22, auditoría): la fecha de activación
    guardada junto a la clave, más los días codificados en
    ella. La del dueño nunca vence. Sin fecha guardada
    (archivos viejos) se usa la fecha del archivo. Este
    chequeo NO existía en el candado: el vencimiento se
    mostraba en pantalla («Vencida el…») pero el programa
    seguía tratando la llave vencida como paga para
    siempre — una llave regalada de 7 días duraba de por
    vida."""
    import datetime
    hoy = hoy or datetime.date.today()
    ruta = ruta_licencia or ARCHIVO_LICENCIA
    try:
        with open(ruta, encoding="utf-8-sig") as f:
            contenido = f.read().strip()
    except OSError:
        return False
    if "|" in contenido:
        clave, fecha_txt = contenido.split("|", 1)
        clave = _limpiar_clave(clave)
        try:
            fecha = datetime.date.fromisoformat(fecha_txt.strip())
        except ValueError:
            fecha = hoy
    else:
        clave = contenido
        try:
            fecha = datetime.date.fromtimestamp(
                os.path.getmtime(ruta))
        except OSError:
            fecha = hoy
    if not clave or not clave_valida(clave) \
            or es_licencia_dueno(clave):
        return False
    vence = fecha + datetime.timedelta(
        days=dias_vigencia_de(clave))
    return hoy > vence


def tipo_licencia_actual(ruta_licencia=None):
    """'dueno', 'paga' o 'free' según la clave guardada.

    - dueno: clave válida con serie DUENO (de por vida, sin topes).
    - paga: clave válida de cliente (cualquier serie que no sea
      FREE...) Y VIGENTE: es la licencia que se vende, sin
      tope diario. Una llave VENCIDA cae a 'free' (1.22).
    - free: sin clave, clave inválida, clave vencida o clave
      con serie FREE...: la versión gratis/prueba, con tope
      de videos por día.
    """
    clave = leer_clave_guardada(ruta_licencia)
    if clave and clave_valida(clave):
        # 1.18: una clave amarrada a OTRA computadora no cuenta
        # como licencia en esta PC (la amarra la huella).
        if not clave_amarrada_a_esta_pc(clave):
            return "free"
        if es_licencia_dueno(clave):
            return "dueno"
        if licencia_vencida(ruta_licencia):
            return "free"
        serial = clave.strip().upper().split("-")[1]
        if not serial.startswith("FREE"):
            return "paga"
    return "free"


def uso_videos_hoy(datos=None, hoy=None, huella=None):
    """Cuántos videos van hoy según el conteo guardado. Si la
    fecha guardada no es hoy, el conteo de hoy es 0.

    1.18: el conteo de la versión gratis se lee del registro
    POR HUELLA de esta computadora (uso_free_por_huella): cada
    PC lleva SU cuenta, amarrada a su hardware. Si no hay
    huella legible, se cae al conteo de siempre."""
    import datetime
    if datos is None:
        datos = cargar_config_datos()
    hoy = hoy or datetime.date.today()
    huella = (huella if huella is not None
              else huella_corta_local())
    if huella:
        por_huella = _uso_huella_valido(datos.get("uso_free_por_huella"))
        uso = _uso_dia_valido(por_huella.get(huella))
    else:
        uso = _uso_dia_valido(datos.get("uso_videos_dia"))
    if uso["fecha"] != hoy.isoformat():
        return 0
    return uso["cantidad"]


def puede_crear_video_hoy(datos=None, ruta_licencia=None, hoy=None,
                          huella=None):
    """(se_puede, info) para producir un video más hoy.

    info trae: tipo de licencia, tope del día, videos usados hoy
    y cuántos quedan (None cuando no hay tope). El dueño y la
    licencia paga siempre pueden; la versión gratis, solo hasta
    llegar a su tope del día (contado contra la huella de ESTA
    computadora desde la 1.18).
    """
    if datos is None:
        datos = cargar_config_datos()
    tipo = tipo_licencia_actual(ruta_licencia)
    limite = _limite_dia_valido(datos.get("limite_videos_dia_free"))
    usados = uso_videos_hoy(datos, hoy, huella)
    info = {"tipo": tipo, "limite": limite, "usados": usados,
            "restantes": None}
    if tipo != "free":
        return True, info
    info["restantes"] = max(0, limite - usados)
    return usados < limite, info


def registrar_video_creado_hoy(ruta_json=None, hoy=None, huella=None):
    """Suma 1 al conteo de videos de hoy en el config.json y
    devuelve el nuevo conteo. Lee y guarda el archivo en el
    momento, para que el conteo quede bien aunque el programa
    se cierre justo después. Si cambió el día, empieza de 0.

    1.18: la suma va al registro POR HUELLA de esta computadora
    (y, por compatibilidad, también al conteo general de
    siempre). Reinstalar el programa no reinicia la cuenta de
    la versión gratis: la huella sale del hardware."""
    import datetime
    hoy = hoy or datetime.date.today()
    huella = (huella if huella is not None
              else huella_corta_local())
    datos = cargar_config_datos(ruta_json)
    nuevos = uso_videos_hoy(datos, hoy, huella) + 1
    if huella:
        por_huella = _uso_huella_valido(datos.get("uso_free_por_huella"))
        por_huella[huella] = {"fecha": hoy.isoformat(),
                              "cantidad": nuevos}
        datos["uso_free_por_huella"] = por_huella
    datos["uso_videos_dia"] = {"fecha": hoy.isoformat(),
                               "cantidad": nuevos}
    guardar_config_datos(datos, ruta_json)
    return nuevos


# ---------- Alerta de vencimiento: 7 días antes (1.18) ----------
# Pedido del dueño: al abrir el programa, si a la licencia
# guardada le quedan 7 días o menos para vencer, hay que
# AVISAR (no esperar a que se venza en silencio).

def alerta_vencimiento(ruta_licencia=None, hoy=None):
    """Dict con el aviso si a la licencia guardada le quedan
    entre 0 y 7 días para vencer; None si no aplica (no hay
    licencia, es del dueño/de por vida, le falta más de una
    semana o ya venció hace más de un día... lo vencido se
    sigue viendo en el texto de vigencia de siempre).
    El dict trae: clave, dias_restantes y vence (fecha)."""
    import datetime
    hoy = hoy or datetime.date.today()
    ruta = ruta_licencia or ARCHIVO_LICENCIA
    try:
        with open(ruta, encoding="utf-8-sig") as f:
            contenido = f.read().strip()
    except OSError:
        return None
    partes = contenido.split("|")
    clave = _limpiar_clave(partes[0])
    if not clave or not clave_valida(clave) or es_licencia_dueno(clave):
        return None
    try:
        activada = datetime.date.fromisoformat(partes[1].strip())
    except (IndexError, ValueError):
        activada = hoy
    vence = activada + datetime.timedelta(days=dias_vigencia_de(clave))
    quedan = (vence - hoy).days
    if 0 <= quedan <= 7:
        return {"clave": clave, "dias_restantes": quedan,
                "vence": vence}
    return None


# ---------- Aviso automático de clip listo (1.18) ----------
# Cuando el programa termina un clip, deja un AVISO en disco
# con la ruta del video: un archivo por clip en la carpeta
# "avisos" junto a los clips, y el aviso del último clip
# siempre en ~/ChipeoClip/avisos/ultimo_clip_listo.json. Es el
# mecanismo local y verificable con el que Muse (o quien
# vigile esa carpeta) se entera solo de que hay un clip listo
# y lo puede jalar para publicarlo: el dueño no tiene que
# avisar a mano. Sin conexión remota inventada: es un archivo.

ARCHIVO_ULTIMO_CLIP = os.path.expanduser(
    "~/ChipeoClip/avisos/ultimo_clip_listo.json")


def avisar_clip_listo(ruta_clip, modo="", carpeta_avisos=None):
    """Deja el aviso de 'clip listo' para un video terminado.

    Escribe avisos/clip_listo_<fecha-hora>.json junto al clip
    (o en carpeta_avisos si se pasa) y actualiza
    ultimo_clip_listo.json. Devuelve la ruta del aviso escrito
    (o None si no se pudo). Nunca lanza: un fallo del aviso no
    puede tumbar el clip que ya se hizo."""
    import datetime
    try:
        if not ruta_clip or not os.path.isfile(ruta_clip):
            return None
        ahora = datetime.datetime.now()
        aviso = {
            "listo": True,
            "fecha": ahora.isoformat(timespec="seconds"),
            "ruta_clip": os.path.abspath(ruta_clip),
            "nombre": os.path.basename(ruta_clip),
            "modo": str(modo or ""),
            "tamano_bytes": os.path.getsize(ruta_clip),
            "pendiente_de_publicar": True,
        }
        base = (carpeta_avisos or os.path.join(
            os.path.dirname(os.path.abspath(ruta_clip)), "avisos"))
        os.makedirs(base, exist_ok=True)
        nombre = ("clip_listo_" +
                  ahora.strftime("%Y%m%d_%H%M%S_%f")[:21] + ".json")
        ruta_aviso = os.path.join(base, nombre)
        with open(ruta_aviso, "w", encoding="utf-8") as f:
            json.dump(aviso, f, ensure_ascii=False, indent=2)
        carpeta_global = os.path.dirname(ARCHIVO_ULTIMO_CLIP)
        os.makedirs(carpeta_global, exist_ok=True)
        with open(ARCHIVO_ULTIMO_CLIP, "w", encoding="utf-8") as f:
            json.dump(aviso, f, ensure_ascii=False, indent=2)
        registrar_evento("clip_listo_aviso", aviso["ruta_clip"])
        # 1.20: el clip listo también es un EVENTO más del
        # registro general de avisos (ultimo_evento.json).
        _escribir_ultimo_evento({
            "evento": "clip_creado",
            "fecha": aviso["fecha"],
            "detalle": "Clip listo: " + aviso["nombre"],
            "ruta_archivo": aviso["ruta_clip"],
            "nombre": aviso["nombre"],
            "modo": aviso["modo"],
        })
        return ruta_aviso
    except Exception:
        return None


def leer_ultimo_clip_listo(ruta=None):
    """El último aviso de clip listo (dict) o None si no hay."""
    ruta = ruta or ARCHIVO_ULTIMO_CLIP
    try:
        with open(ruta, encoding="utf-8") as f:
            datos = json.load(f)
        return datos if isinstance(datos, dict) else None
    except (OSError, ValueError):
        return None


# ---------- Avisos de TODO lo que hace el programa (1.20) ----------
# Ampliación pedida por el dueño: no solo el clip listo —
# TODO lo que haga el programa tiene que avisar: descarga
# terminada, clip creado, trabajo completado, error en
# cualquier trabajo, retransmisión conectada y detenida.
# Mismo mecanismo verificable de la 1.18: un archivo JSON
# por evento en ~/ChipeoClip/avisos/ y el último evento
# siempre en ~/ChipeoClip/avisos/ultimo_evento.json, que es
# el archivo que Muse vigila para enterarse solo y avisarle
# al dueño. Cada evento trae: tipo ("evento"), fecha,
# detalle en español simple y la ruta del archivo cuando
# aplica. Y cada uno queda también en el historial.

ARCHIVO_ULTIMO_EVENTO = os.path.expanduser(
    "~/ChipeoClip/avisos/ultimo_evento.json")
CARPETA_AVISOS = os.path.expanduser("~/ChipeoClip/avisos")


def _escribir_ultimo_evento(aviso):
    """Deja `aviso` (dict) como el último evento en
    ultimo_evento.json. Nunca lanza."""
    try:
        os.makedirs(CARPETA_AVISOS, exist_ok=True)
        with open(ARCHIVO_ULTIMO_EVENTO, "w",
                  encoding="utf-8") as f:
            json.dump(aviso, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def avisar_evento(tipo, detalle="", ruta_archivo=None, modo="",
                  carpeta_avisos=None):
    """Registra un evento del programa con el mecanismo de
    avisos: escribe avisos/evento_<tipo>_<fecha>.json, lo
    deja como ultimo_evento.json y lo anota en el historial.

    Tipos usados: descarga_terminada, clip_creado (ese lo
    escribe avisar_clip_listo), trabajo_completado,
    trabajo_sin_clip, error, retransmision_conectada,
    retransmision_detenida, limpieza. Devuelve la ruta del
    aviso o None. Nunca lanza: un fallo del aviso no puede
    tumbar el trabajo que lo originó."""
    import datetime
    try:
        ahora = datetime.datetime.now()
        aviso = {
            "evento": str(tipo or ""),
            "fecha": ahora.isoformat(timespec="seconds"),
            "detalle": str(detalle or ""),
            "ruta_archivo": (os.path.abspath(ruta_archivo)
                             if ruta_archivo else ""),
            "nombre": (os.path.basename(ruta_archivo)
                       if ruta_archivo else ""),
            "modo": str(modo or ""),
        }
        base = carpeta_avisos or CARPETA_AVISOS
        os.makedirs(base, exist_ok=True)
        nombre = (f"evento_{aviso['evento']}_" +
                  ahora.strftime("%Y%m%d_%H%M%S_%f")[:21] +
                  ".json")
        ruta_aviso = os.path.join(base, nombre)
        with open(ruta_aviso, "w", encoding="utf-8") as f:
            json.dump(aviso, f, ensure_ascii=False, indent=2)
        _escribir_ultimo_evento(aviso)
        registrar_evento("aviso_" + aviso["evento"],
                         aviso["detalle"] or aviso["ruta_archivo"])
        return ruta_aviso
    except Exception:
        return None


def leer_ultimo_evento(ruta=None):
    """El último evento avisado (dict) o None si no hay."""
    ruta = ruta or ARCHIVO_ULTIMO_EVENTO
    try:
        with open(ruta, encoding="utf-8") as f:
            datos = json.load(f)
        return datos if isinstance(datos, dict) else None
    except (OSError, ValueError):
        return None


# Paletas de tema. El oscuro es el estilo "dashboard" azul marino
# pedido por el dueño (2026-11-27): fondo azul marino profundo,
# tarjetas/paneles en azul más claro y acento celeste brillante.
# El claro es su equivalente con los mismos azules, para leer bien
# con luz.
_TEMAS = {
    "oscuro": {
        "BG": "#0a1230", "PANEL": "#12204a", "AZUL": "#38bdf8",
        "AZUL_OSCURO": "#16265c", "TEXTO": "#eaf2ff", "SUAVE": "#93a7d4",
        "LIC_BG": "#16265c", "SOBRE_AZUL": "#06283d",
    },
    "claro": {
        "BG": "#edf2f8", "PANEL": "#d9e5f2", "AZUL": "#2f6fd0",
        "AZUL_OSCURO": "#2f6fd0", "TEXTO": "#16222e", "SUAVE": "#4d637c",
        "LIC_BG": "#e2ebf6", "SOBRE_AZUL": "white",
    },
}

BG = "#0a1230"
PANEL = "#12204a"
AZUL = "#38bdf8"
AZUL_OSCURO = "#16265c"
TEXTO = "#eaf2ff"
SUAVE = "#93a7d4"
LIC_BG = "#16265c"
SOBRE_AZUL = "#06283d"


def clave_retransmision_valida(clave):
    """La clave de retransmisión de Facebook empieza por FB-
    (se copia del Live Producer de la página) y viene completa.
    Es OTRA cosa que el link de YouTube: nunca se pegan en el
    mismo campo."""
    if not isinstance(clave, str):
        return False
    clave = clave.strip()
    return clave.startswith("FB-") and len(clave) > 3


def guardar_clave_retransmision(clave, ruta_json=None):
    """Guarda la clave de Facebook SOLO en esta computadora
    (el config local del programa). Si la clave no sirve, se
    avisa en español simple y no se guarda nada."""
    clave = (clave or "").strip()
    if not clave_retransmision_valida(clave):
        raise ValueError(
            "La clave no está bien: debe empezar por FB- y "
            "pegarse completa, tal como sale en el Live "
            "Producer de tu página.")
    datos = cargar_config_datos(ruta_json)
    datos["clave_retransmision"] = clave
    guardar_config_datos(datos, ruta_json)
    return clave


def leer_clave_retransmision(ruta_json=None):
    """La clave de Facebook guardada en esta computadora."""
    return str(cargar_config_datos(ruta_json).get(
        "clave_retransmision") or "")


def guardar_link_retransmision(link, ruta_json=None):
    """Guarda el link del canal/live de la sección Retransmitir
    (campo APARTE del de la clave). Si lo que se pegó parece la
    clave de Facebook, se rechaza: la clave no va en este campo."""
    link = (link or "").strip()
    if clave_retransmision_valida(link):
        raise ValueError(
            "Eso que pegaste es la clave de Facebook (empieza "
            "por FB-). La clave NO va en el campo del link: va "
            "en su propio campo, el de abajo.")
    datos = cargar_config_datos(ruta_json)
    datos["retransmision_link"] = link
    guardar_config_datos(datos, ruta_json)
    return link


def leer_link_retransmision(ruta_json=None):
    """El link de canal/live guardado de la sección Retransmitir."""
    return str(cargar_config_datos(ruta_json).get(
        "retransmision_link") or "")


def aplicar_tema(tema):
    """Ajusta los colores globales según el tema guardado.

    Se llama ANTES de construir la ventana, porque los widgets toman
    estos colores al crearse. Cambiar el tema en Configuración se guarda
    y se aplica al cerrar y abrir de nuevo el programa.
    """
    global BG, PANEL, AZUL, AZUL_OSCURO, TEXTO, SUAVE, LIC_BG, SOBRE_AZUL
    paleta = _TEMAS.get(str(tema).lower(), _TEMAS["oscuro"])
    BG = paleta["BG"]
    PANEL = paleta["PANEL"]
    AZUL = paleta["AZUL"]
    AZUL_OSCURO = paleta["AZUL_OSCURO"]
    TEXTO = paleta["TEXTO"]
    SUAVE = paleta["SUAVE"]
    LIC_BG = paleta["LIC_BG"]
    SOBRE_AZUL = paleta["SOBRE_AZUL"]


# Modos que trabajan con un link/video. Cada uno tiene su PROPIO
# estado (link, progreso, estado, hilo, carpeta): ver App.modos_estado.
MODOS_TRABAJO = ("normal", "envivo", "gamer", "podcast",
                 "caricatura", "fotonovela")

# Etiqueta del botón principal según el modo (dictada por el
# dueño palabra por palabra, 1.15). Fruti Novela no recibió
# etiqueta nueva: se queda con la de siempre. Fruti Novela no
# usa este botón (tiene el suyo propio, CREAR MI FRUTI NOVELA).
_ETIQUETA_BOTON_MODO = {
    "normal": "CREAR MIS CLIPS",
    "envivo": "VER EN VIVO",
    "gamer": "CREAR VIDEO",
    "podcast": "CREAR VIDEO",
    "caricatura": "CREAR CARICATURA",
    "fotonovela": "CREAR MIS CLIPS",
}


def _estado_modo_nuevo(texto=""):
    return {"link": "", "archivo": None, "progreso": 0,
            "estado": texto, "resultado": "", "stop_event": None,
            "hilo": None, "duracion": 30, "cantidad": 3,
            "formato": "vertical", "calidad": "maxima",
            "cam_pos": "arriba", "angulo": "mitad", "marca": None,
            "marca_frac": 0.20,
            # Podcast de dos personas (1.17): qué zona del video
            # va ARRIBA en el ángulo "duo" ("izquierda"/"derecha").
            "duo_arriba": "izquierda",
            # Texto en pantalla por modo (1.16): interruptor y
            # animación propios de CADA modo.
            "texto_si": True, "texto_anim": "color",
            # Encuadre de los clips verticales (1.26):
            # "zoom" al que habla o "borroso" elegante;
            # arranca de la preferencia guardada.
            "encuadre": "zoom",
            # Pedazos del En vivo (1.26): de cuántos
            # minutos se baja y se presenta el en vivo
            # (5 o 10, elegible).
            "pedazo_min": 10,
            # Motivo de cada clip de los resultados (1.26):
            # ruta -> motivo (los automáticos del En vivo).
            "motivos_resultado": {},
            # Cámara de Gamer (1.16): esquina/tamaño del
            # recorte en el video fuente, último aviso de
            # detección y resultados con miniaturas (1.16).
            "cam_esquina": "auto", "cam_frac": 0.33,
            "cam_info": "", "cam_para": None,
            "clips_resultado": [],
            "live_tiempo": "", "clips_live": [], "visor": None}


# ---------- Previsualización ANIMADA de patrocinios (1.15) ----------
# En la ventana de Patrocinios el efecto elegido se VE moviéndose
# en un recuadro tipo video, no solo con el nombre en letras. Esta
# función dibuja con PIL el frame del instante `t` (en segundos)
# de un ciclo que se repite, con la misma lógica de movimiento
# que clip_engine.agregar_patrocinio aplica en los clips de
# verdad: suave (fundido), desliza (entra desde su esquina),
# izquierda (entra por la izquierda y sale por la derecha), sube
# (sube desde abajo y se va por arriba), zoom (entra
# agrandándose), fijo (quieto) y cintillo (franja de texto que
# cruza abajo). Devuelve una Image de PIL de 480x270.

_CICLO_PREVIEW_PATRO = 4.0


def _fuente_pil(size, bold=False):
    from PIL import ImageFont
    nombres = (["DejaVuSans-Bold.ttf"] if bold else []) + \
        ["DejaVuSans.ttf"]
    for nombre in nombres:
        try:
            return ImageFont.truetype(nombre, size=size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def _logo_preview_pil(logo_img, ancho=110):
    """El logo a mostrar en la previsualización: el del
    patrocinador si se pasó; si no, un recuadro 'TU LOGO'."""
    from PIL import Image, ImageDraw
    if logo_img is not None:
        im = logo_img.convert("RGBA")
        if im.width != ancho:
            im = im.resize(
                (ancho, max(20, int(im.height * ancho / im.width))),
                Image.LANCZOS)
        return im
    im = Image.new("RGBA", (ancho, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([1, 1, ancho - 2, 62], radius=12,
                        fill=(245, 197, 66, 255),
                        outline=(255, 255, 255, 255), width=2)
    d.text((ancho // 2, 32), "TU LOGO", font=_fuente_pil(20, bold=True),
           fill=(20, 20, 20, 255), anchor="mm")
    return im


def frame_preview_patrocinio(anim, posicion, t, logo_img=None,
                             nombre="", es_ejemplo=False,
                             pos_libre=None, anim_entrada=None,
                             anim_salida=None, logos=None,
                             rotar_seg=5.0):
    """Un frame (PIL Image 480x270) de la previsualización del
    efecto de patrocinio en el instante t. Se exporta sin el
    guion bajo para que las pruebas la puedan llamar directo.

    1.28: pos_libre=(fx, fy) pone el logo donde el mouse lo dejó;
    anim_entrada/anim_salida mandan si vienen; logos (lista de
    imágenes PIL) rota el cintillo cada rotar_seg segundos."""
    from PIL import Image, ImageDraw
    W, H = 480, 270
    ciclo = _CICLO_PREVIEW_PATRO
    tt = float(t) % ciclo
    entra, sale = 0.7, ciclo - 0.7
    img = Image.new("RGB", (W, H), (18, 32, 74))
    d = ImageDraw.Draw(img, "RGBA")
    # Escena sencilla tipo video: cielo, montañas y suelo.
    d.rectangle([0, int(H * 0.62), W, H], fill=(23, 66, 46))
    d.polygon([(0, int(H * 0.62)), (120, int(H * 0.30)),
               (240, int(H * 0.62))], fill=(35, 80, 58))
    d.polygon([(180, int(H * 0.62)), (330, int(H * 0.24)),
               (W, int(H * 0.62))], fill=(28, 70, 50))
    d.ellipse([W - 84, 22, W - 34, 72], fill=(245, 205, 90))
    d.rectangle([0, 0, W, H], outline=(90, 130, 200), width=2)

    if anim == "cintillo":
        texto = (nombre or "Patrocinador").strip() or "Patrocinador"
        fuente = _fuente_pil(17, bold=True)
        caja = d.textbbox((0, 0), texto, font=fuente)
        ancho_txt = (caja[2] - caja[0]) + 44
        # Entra por la derecha y cruza toda la pantalla (igual
        # que el cintillo de verdad en los clips).
        x = W - (tt / ciclo) * (W + ancho_txt)
        y = H - 52
        d.rounded_rectangle([x, y, x + ancho_txt, y + 36], radius=10,
                            fill=(10, 14, 20, 210))
        d.text((x + ancho_txt / 2, y + 18), texto, font=fuente,
               fill=(255, 255, 255, 255), anchor="mm")
    else:
        # 1.28: cintillo con varias imágenes — la que toca según
        # el tiempo y el intervalo elegido.
        if logos:
            try:
                _intervalo = float(rotar_seg) or 5.0
            except (TypeError, ValueError):
                _intervalo = 5.0
            logo_img = logos[int(float(t) // max(1.0, _intervalo))
                             % len(logos)]
        logo = _logo_preview_pil(logo_img)
        LW, LH = logo.size
        margen = 18
        destinos = {
            "abajo-derecha": (W - LW - margen, H - LH - margen),
            "abajo-izquierda": (margen, H - LH - margen),
            "arriba-derecha": (W - LW - margen, margen),
            "arriba-izquierda": (margen, margen),
        }
        X, Y = destinos.get(posicion, destinos["abajo-derecha"])
        if pos_libre:
            try:
                _fx, _fy = float(pos_libre[0]), float(pos_libre[1])
                X = int(min(max(_fx * W - LW / 2, 0), W - LW))
                Y = int(min(max(_fy * H - LH / 2, 0), H - LH))
            except (TypeError, ValueError, IndexError):
                pass
        x, y, alfa, escala = float(X), float(Y), 1.0, 1.0
        if anim_entrada is not None or anim_salida is not None:
            # 1.28: entrada y salida por separado, igual que el
            # motor: la entrada dura 0.7 s y la salida los
            # últimos 0.7 s del ciclo.
            ent = anim_entrada or "fijo"
            sal = anim_salida or "fijo"
            if tt < entra:
                p = tt / entra
                if ent == "desde-izquierda":
                    x = -LW + (X + LW) * p
                elif ent == "desde-derecha":
                    x = W - (W - X) * p
                elif ent == "desde-abajo":
                    y = H - (H - Y) * p
                elif ent == "desde-arriba":
                    y = -LH + (Y + LH) * p
                elif ent == "desliza-esquina":
                    x0 = W if X + LW / 2 >= W / 2 else -LW
                    y0 = H if Y + LH / 2 >= H / 2 else -LH
                    x = x0 + (X - x0) * p
                    y = y0 + (Y - y0) * p
                elif ent == "rebote":
                    import math as _m
                    x = (-LW + (X + LW) * p
                         + _m.sin(p * 3.14159) * 14 * (1 - p))
                elif ent == "aparecer":
                    alfa = p
                elif ent == "zoom-entra":
                    escala = 0.6 + 0.8 * p
                    alfa = min(1.0, p / 0.6) if p < 0.6 else 1.0
                elif ent == "giro":
                    ang = (1 - p) * 360
                    logo = logo.rotate(ang, expand=False,
                                       resample=Image.BICUBIC)
            elif tt > sale:
                q = (tt - sale) / (ciclo - sale)
                if sal == "salir-derecha":
                    x = X + (W - X) * q
                elif sal == "salir-izquierda":
                    x = X - (X + LW) * q
                elif sal == "salir-arriba":
                    y = Y - (Y + LH) * q
                elif sal == "salir-abajo":
                    y = Y + (H - Y) * q
                elif sal == "desvanecer":
                    alfa = max(0.0, 1.0 - q)
        elif anim == "suave":
            if tt < 0.6:
                alfa = tt / 0.6
            elif tt > ciclo - 0.6:
                alfa = max(0.0, (ciclo - tt) / 0.6)
        elif anim == "desliza":
            if tt < entra:
                p = tt / entra
                x0 = W if "derecha" in posicion else -LW
                y0 = H if "abajo" in posicion else -LH
                x = x0 + (X - x0) * p
                y = y0 + (Y - y0) * p
        elif anim == "izquierda":
            if tt < entra:
                x = -LW + (X + LW) * (tt / entra)
            elif tt > sale:
                x = X + (W - X) * ((tt - sale) / (ciclo - sale))
        elif anim == "sube":
            if tt < entra:
                y = H - (H - Y) * (tt / entra)
            elif tt > sale:
                y = Y - (Y + LH) * ((tt - sale) / (ciclo - sale))
        elif anim == "zoom":
            escala = 0.6 + 0.8 * min(1.0, tt / entra)
            if tt < 0.6:
                alfa = tt / 0.6
            elif tt > ciclo - 0.6:
                alfa = max(0.0, (ciclo - tt) / 0.6)
        # "fijo": quieto en su esquina, sin fundido.
        if escala != 1.0:
            nw, nh = max(8, int(LW * escala)), max(8, int(LH * escala))
            logo = logo.resize((nw, nh), Image.LANCZOS)
            if "derecha" in posicion:
                x = X + LW - nw
            if "abajo" in posicion:
                y = Y + LH - nh
        if alfa < 1.0:
            a = logo.split()[3].point(lambda v: int(v * max(0.0, alfa)))
            logo.putalpha(a)
        img.paste(logo, (int(x), int(y)), logo)
    if es_ejemplo:
        d.rounded_rectangle([8, 8, 108, 32], radius=6,
                            fill=(0, 0, 0, 170))
        d.text((58, 20), "EJEMPLO", font=_fuente_pil(13, bold=True),
               fill=(255, 220, 120, 255), anchor="mm")
    return img


def frame_preview_modo(modo, vertical, t, cam_pos="arriba",
                       encuadre="zoom", logo_img=None,
                       pos_libre=None, posicion="abajo-derecha",
                       color_resalte=(255, 255, 0), con_subs=True,
                       logos=None, rotar_seg=5.0,
                       anim_entrada="fijo", anim_salida="fijo"):
    """1.28 — «Así va a quedar»: un frame de cómo saldrá el clip
    del modo con las opciones elegidas (orientación, distribución
    del modo, letras con su color, logo/cintillo en su posición
    con su animación). Canvas 270x480 (vertical) o 480x270."""
    from PIL import Image, ImageDraw, ImageFilter
    W, H = (270, 480) if vertical else (480, 270)
    ciclo = 5.0
    tt = float(t) % ciclo

    def escena(ancho, alto):
        im = Image.new("RGB", (ancho, alto), (18, 32, 74))
        dd = ImageDraw.Draw(im, "RGBA")
        dd.rectangle([0, int(alto * 0.62), ancho, alto],
                     fill=(23, 66, 46))
        dd.polygon([(0, int(alto * 0.62)),
                    (int(ancho * 0.25), int(alto * 0.30)),
                    (int(ancho * 0.5), int(alto * 0.62))],
                   fill=(35, 80, 58))
        dd.polygon([(int(ancho * 0.37), int(alto * 0.62)),
                    (int(ancho * 0.69), int(alto * 0.24)),
                    (ancho, int(alto * 0.62))], fill=(28, 70, 50))
        return im, dd

    def persona(dd, cx, cy, r, tono=(240, 200, 150)):
        dd.ellipse([cx - r, cy - r, cx + r, cy + r], fill=tono)
        dd.pieslice([cx - int(r * 1.5), cy + int(r * 0.7),
                     cx + int(r * 1.5), cy + int(r * 2.4)],
                    180, 360, fill=(56, 120, 200))

    img, d = escena(W, H)
    if modo == "podcast":
        if vertical:
            d.rectangle([0, H // 2 - 1, W, H // 2 + 1],
                        fill=(240, 240, 240))
            persona(d, W // 2, int(H * 0.22), max(18, W // 9))
            persona(d, W // 2, int(H * 0.72), max(18, W // 9),
                    tono=(200, 170, 140))
        else:
            d.rectangle([W // 2 - 1, 0, W // 2 + 1, H],
                        fill=(240, 240, 240))
            persona(d, int(W * 0.25), int(H * 0.42), max(16, H // 9))
            persona(d, int(W * 0.75), int(H * 0.42), max(16, H // 9),
                    tono=(200, 170, 140))
    elif modo == "gamer":
        franja = int(H * 0.32)
        y0 = 0 if cam_pos == "arriba" else H - franja
        d.rectangle([0, y0, W, y0 + franja], fill=(12, 20, 44))
        persona(d, W // 2, y0 + franja // 3, max(14, franja // 4))
        yg = franja if cam_pos == "arriba" else 0
        d.rectangle([int(W * 0.08), yg + int(H * 0.12),
                     int(W * 0.5), yg + int(H * 0.3)],
                    fill=(90, 60, 140))
        d.rectangle([int(W * 0.55), yg + int(H * 0.2),
                     int(W * 0.9), yg + int(H * 0.42)],
                    fill=(140, 90, 50))
    elif modo == "envivo" and encuadre == "borroso":
        fondo = img.filter(ImageFilter.GaussianBlur(8))
        img = fondo
        d = ImageDraw.Draw(img, "RGBA")
        inset_w, inset_h = int(W * 0.8), int(H * 0.6)
        x0, y0 = (W - inset_w) // 2, (H - inset_h) // 2
        mini, dm = escena(inset_w, inset_h)
        persona(dm, inset_w // 2, int(inset_h * 0.4),
                max(14, inset_w // 9))
        img.paste(mini, (x0, y0))
        d.rectangle([x0, y0, x0 + inset_w, y0 + inset_h],
                    outline=(240, 240, 240), width=2)
    else:
        persona(d, W // 2, int(H * 0.4), max(16, min(W, H) // 8))
    if modo == "envivo":
        d.ellipse([12, 12, 24, 24], fill=(230, 40, 40))
        d.text((30, 12), "EN VIVO", font=_fuente_pil(13, bold=True),
               fill=(255, 255, 255))
    d.rectangle([0, 0, W, H], outline=(90, 130, 200), width=2)
    # Las letras de lo que se habla, con su color de resalte.
    if con_subs:
        fuente = _fuente_pil(15 if vertical else 14, bold=True)
        parte1, parte2 = "Lo que están ", "hablando"
        c1 = d.textbbox((0, 0), parte1, font=fuente)
        c2 = d.textbbox((0, 0), parte2, font=fuente)
        ancho = (c1[2] - c1[0]) + (c2[2] - c2[0]) + 24
        x0 = (W - ancho) // 2
        y0 = H - (64 if vertical else 52)
        d.rounded_rectangle([x0, y0, x0 + ancho, y0 + 30], radius=8,
                            fill=(0, 0, 0, 170))
        d.text((x0 + 12, y0 + 15), parte1, font=fuente,
               fill=(255, 255, 255), anchor="lm")
        d.text((x0 + 12 + (c1[2] - c1[0]), y0 + 15), parte2,
               font=fuente,
               fill=tuple(color_resalte) + (255,), anchor="lm")
    # El logo / cintillo del patrocinio, en su sitio y animado.
    logo_src = logo_img
    if logos:
        try:
            _iv = float(rotar_seg) or 5.0
        except (TypeError, ValueError):
            _iv = 5.0
        logo_src = logos[int(float(t) // max(1.0, _iv)) % len(logos)]
    if logo_src is not None:
        logo = _logo_preview_pil(logo_src)
        LW, LH = logo.size
        escala_v = W / 480.0
        if escala_v != 1.0:
            logo = logo.resize(
                (max(20, int(LW * escala_v)),
                 max(12, int(LH * escala_v))), Image.LANCZOS)
            LW, LH = logo.size
        margen = max(8, int(18 * escala_v))
        destinos = {
            "abajo-derecha": (W - LW - margen, H - LH - margen),
            "abajo-izquierda": (margen, H - LH - margen),
            "arriba-derecha": (W - LW - margen, margen),
            "arriba-izquierda": (margen, margen),
        }
        X, Y = destinos.get(posicion, destinos["abajo-derecha"])
        if pos_libre:
            try:
                X = int(min(max(float(pos_libre[0]) * W - LW / 2, 0),
                            W - LW))
                Y = int(min(max(float(pos_libre[1]) * H - LH / 2, 0),
                            H - LH))
            except (TypeError, ValueError, IndexError):
                pass
        x, y, alfa = float(X), float(Y), 1.0
        if tt < 0.7:
            p = tt / 0.7
            if anim_entrada == "desde-izquierda":
                x = -LW + (X + LW) * p
            elif anim_entrada == "desde-derecha":
                x = W - (W - X) * p
            elif anim_entrada == "desde-abajo":
                y = H - (H - Y) * p
            elif anim_entrada == "desde-arriba":
                y = -LH + (Y + LH) * p
            elif anim_entrada in ("aparecer", "zoom-entra"):
                alfa = p
        elif tt > ciclo - 0.7:
            q = (tt - (ciclo - 0.7)) / 0.7
            if anim_salida == "salir-derecha":
                x = X + (W - X) * q
            elif anim_salida == "salir-izquierda":
                x = X - (X + LW) * q
            elif anim_salida == "salir-arriba":
                y = Y - (Y + LH) * q
            elif anim_salida == "salir-abajo":
                y = Y + (H - Y) * q
            elif anim_salida == "desvanecer":
                alfa = max(0.0, 1.0 - q)
        if alfa < 1.0:
            a = logo.split()[3].point(
                lambda v: int(v * max(0.0, alfa)))
            logo.putalpha(a)
        img.paste(logo, (int(x), int(y)), logo)
    return img


class VisorVideo:
    """Ventana del botón VER (1.15): el video o el en vivo se VE
    moviéndose DENTRO del programa.

    No es un reproductor nativo: muestra frames extraídos con
    ffmpeg (clip_engine.extraer_frame_visor / frame_en_buffer) que se
    refrescan cada ~350 ms (unas 3 imágenes por segundo; el
    refresco real depende de lo que ffmpeg tarde en sacar cada
    frame). Alcanza para ver el movimiento, saber si pasó algo
    emocionante y ubicar el momento.

    - Video (archivo local o link ya descargado por el modo): se
      reproduce desde el archivo; el reloj avanza con after() y
      los botones saltan -30 s, -5 min, -30 min. (El botón de
      +30 s hacia adelante se quitó en la 1.16: el dueño nunca
      lo pidió.)
    - En vivo: se alimenta del buffer rodante del monitor_live
      (segmentos MPEG-TS en <clips del modo>/_buffer_en_vivo,
      últimos 35 min; el .ts se lee a medio escribir, así la
      primera imagen llega en segundos, no al minuto). Muestra el
      borde en vivo y los mismos saltos hacia atrás dentro de lo
      que el buffer haya acumulado; el salto máximo real es el
      tiempo que el monitor lleva viendo. Si un salto pide más
      de lo que el buffer tiene, el visor lo DICE en su barra de
      estado ("Llevas 0:15 viendo; el salto de 5 min funciona
      cuando hayan pasado 5:00") en vez de fallar en silencio, y
      el indicador de posición muestra "Viendo −M:SS del en
      vivo" cuando se está viendo para atrás, o "En vivo
      (borde)" cuando se está en el borde. Mientras no hay
      imagen, la barra de estado cuenta qué está pasando
      (conectando / esperando la primera imagen / error del
      monitor, en español).
    - "Crear clip desde aquí" crea el clip desde el punto que se
      está viendo (en archivo, desde 15 s antes del punto; en
      vivo, desde el punto en el buffer).
    - Cada modo tiene SU visor (vive en el dict de estado del
      modo). Cerrar el visor NO detiene el monitor del en vivo.
    """

    ANCHO = 480
    ALTO = 300
    PASO_MS = 350
    _NOMBRES = {"normal": "Cortar", "envivo": "En vivo",
                "gamer": "Gamer", "podcast": "Podcast",
                "caricatura": "Caricatura", "fotonovela": "Fruti Novela"}

    @staticmethod
    def _fmt(segundos):
        s = max(0, int(segundos))
        return f"{s // 3600}:{(s % 3600) // 60:02d}:{s % 60:02d}"

    def _al_cambiar_tamano(self, evento=None):
        """La ventana del visor cambió de tamaño: el área
        de imagen manda (con un respiro de 500 ms para no
        recalcular en cada píxel del arrastre)."""
        if self.cerrado:
            return
        if self._resize_id is not None:
            try:
                self.win.after_cancel(self._resize_id)
            except Exception:
                pass
        self._resize_id = self.win.after(
            500, self._aplicar_tamano_vista)

    def _aplicar_tamano_vista(self):
        self._resize_id = None
        if self.cerrado:
            return
        try:
            w = self.marco_img.winfo_width()
            h = self.marco_img.winfo_height()
        except Exception:
            return
        if w < 50 or h < 50:
            return
        self.ALTO = h
        nuevo_ancho = max(360, min(1080, w))
        if abs(nuevo_ancho - self.ANCHO) >= 60:
            self.ANCHO = nuevo_ancho
            # El canal de frames extrae al ancho viejo: se
            # reinicia para extraer al ancho nuevo (grande).
            if self._pipe_dir and not self.es_vivo:
                self._iniciar_pipeline()

    @staticmethod
    def _fmt_ms(segundos):
        """M:SS (0:30, 5:00, 30:00): el formato de los avisos y
        del indicador "Viendo −M:SS del en vivo"."""
        s = max(0, int(round(segundos)))
        return f"{s // 60}:{s % 60:02d}"

    def __init__(self, app, modo, fuente_directa=None):
        self.app = app
        self.modo = modo
        # fuente_directa (1.16): el visor se abre SOBRE un
        # archivo concreto (un clip de los resultados con su
        # botón Ver), no sobre la fuente del modo.
        self.fuente_directa = fuente_directa
        self.est = app._estado_modo(modo)
        self.cerrado = False
        self.reproduciendo = True
        self.reloj = 0.0          # archivo: segundo que se está viendo
        self.duracion = 0.0       # archivo: duración total
        self.edad = 0.0           # en vivo: segundos detrás del borde
        self.total_buffer = 0.0   # en vivo: segundos acumulados
        self.posicion_buffer = 0.0
        self.fuente = None
        self.es_vivo = False
        self.buffer_dir = None
        self._extrayendo = False
        self._foto = None
        # Entrega hilo→pantalla por COLA (1.20). Causa raíz
        # del «Cargando…» eterno de la 1.19: los hilos del
        # visor llamaban win.after() desde fuera del hilo
        # principal, y Tk NO es seguro entre hilos: la
        # llamada se bloqueaba para siempre, el frame se
        # extraía pero nunca se pintaba. Ahora los hilos
        # SOLO dejan el resultado en esta cola y el bucle
        # principal (que sí corre en el hilo de la ventana)
        # lo recoge y lo pinta.
        self._cola_ui = queue.Queue()
        self._frame_gen = 0        # generación del pedido actual
        self._frame_inicio = None  # cuándo salió el pedido actual
        self._ultimo_frame_ok = None
        # Reproducción fluida de archivos (1.16): canal de
        # frames pre-extraídos por UN ffmpeg continuo.
        self._pipe_dir = None
        self._pipe_proc = None
        # Fluidez (1.24, punto G): el canal extrae a 24 fps
        # (antes 15) y el bucle pinta cada 40 ms: el video se
        # ve a su velocidad normal, no como fotos sueltas.
        self._pipe_fps = 24
        self._pipe_idx = -1
        self._pipe_disponibles = 0
        self._pipe_ultima_lista = 0.0
        self._ultimo_tick = None
        self._hilo_clip = None
        self._tick_id = None
        self._t_apertura = time.monotonic()
        carpeta = os.path.join(app._carpeta_clips(), modo)
        os.makedirs(carpeta, exist_ok=True)
        self._frame_png = os.path.join(carpeta, "_visor_frame.png")
        # Sonido del visor (1.24, punto C/G): el visor era
        # MUDO — solo mostraba frames — y por eso los clips
        # «no se oían» dentro del programa aunque el archivo
        # sí trae su audio. Ahora el audio del video suena
        # DENTRO del visor, sincronizado con el reloj: se
        # extrae a un .wav por tramos y se reproduce con el
        # reproductor del sistema operativo (winsound en
        # Windows, sin ventanas ni programas externos).
        self._audio_wav = os.path.join(carpeta, "_visor_audio.wav")
        self._audio_inicio = None   # reloj donde empezó el tramo
        self._audio_dur = 0.0       # segundos del tramo actual
        self._audio_extrayendo = False
        self._fuente_tiene_audio = None
        try:
            import winsound as _ws
            self._winsound = _ws
        except Exception:
            self._winsound = None

        win = tk.Toplevel(app)
        self.win = win
        win.title(f"Ver · {self._NOMBRES.get(modo, modo)}"
                  if not fuente_directa else
                  f"Ver · {os.path.basename(fuente_directa)}")
        win.configure(bg=BG)
        # Visor GRANDE (1.22, pedido del dueño): la ventana
        # nace ALTA, con forma de teléfono largo, para ver
        # la CALIDAD real del clip; el área de la imagen se
        # estira con la ventana (responsivo) y la extracción
        # de frames sigue ese ancho.
        self.ANCHO = 700
        self.ALTO = 760
        try:
            alto_ventana = min(
                900, max(680, win.winfo_screenheight() - 60))
        except Exception:
            alto_ventana = 900
        win.geometry(f"720x{alto_ventana}")
        win.minsize(480, 620)
        win.protocol("WM_DELETE_WINDOW", self.cerrar)
        self.marco_img = tk.Frame(win, bg="black")
        self.marco_img.pack(fill="both", expand=True,
                            padx=12, pady=(12, 4))
        self.lbl_img = tk.Label(self.marco_img, bg="black",
                                fg="white", text="Cargando…",
                                font=("Segoe UI", 11))
        self.lbl_img.pack(fill="both", expand=True)
        self._resize_id = None
        self.marco_img.bind("<Configure>",
                            self._al_cambiar_tamano)
        self.lbl_tiempo = tk.Label(win, bg=BG, fg=TEXTO,
                                   font=("Segoe UI", 12, "bold"))
        self.lbl_tiempo.pack(anchor="w", padx=12)
        self.lbl_estado = tk.Label(win, bg=BG, fg=SUAVE,
                                   font=("Segoe UI", 10),
                                   wraplength=510, justify="left")
        self.lbl_estado.pack(anchor="w", padx=12, pady=(0, 6))

        fila = tk.Frame(win, bg=BG)
        fila.pack(fill="x", padx=12, pady=2)
        self.btn_play = tk.Button(
            fila, text="⏸ Pausa", bg=PANEL, fg=TEXTO, relief="flat",
            command=self._play_pausa)
        self.btn_play.pack(side="left")
        # SOLO los saltos que el dueño dictó: para atrás. El de
        # +30 s hacia adelante se quitó en la 1.16 ("Yo no te
        # mandé a poner eso").
        # 1.26: en EN VIVO los de 30 s y 5 min se esconden
        # (pedido del dueño: junto a Pausa no van; para el
        # en vivo mandan los botones por número de abajo).
        self.btns_salto = []
        for texto, delta in [("⏪ 30 s", -30), ("⏪ 5 min", -300),
                             ("⏪ 30 min", -1800)]:
            _bs = tk.Button(fila, text=texto, bg=PANEL, fg=TEXTO,
                            relief="flat",
                            command=lambda d=delta: self._saltar(d))
            _bs.pack(side="left", padx=(6, 0))
            self.btns_salto.append((delta, _bs))
        self.btn_vivo = tk.Button(
            fila, text="🔴 Volver al en vivo", bg=AZUL_OSCURO,
            fg="white", relief="flat", command=self._volver_al_vivo)
        # Solo se muestra en modo en vivo (ver _preparar).
        # Botones de clip rápido DESDE PARA ATRÁS (1.15): sacan el
        # clip de los últimos N minutos ya transcurridos del
        # buffer, de una vez, sin dejar de ver ni de monitorear.
        # Son otra cosa que los saltos de arriba: los saltos son
        # para VER para atrás; estos son para SACAR el clip.
        self.fila_vivo = tk.Frame(win, bg=BG)
        fila_nums = tk.Frame(self.fila_vivo, bg=BG)
        fila_nums.pack(fill="x")
        tk.Label(fila_nums, text="Sacar clip de lo que "
                                 "ya pasó:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 10)).pack(side="left")
        self.btns_clip_ult = []
        # 1.26: SOLO números, como en la web — 1, 2, 3, 4,
        # 5, 10, 30 — con el rótulo «minutos» debajo. Cada
        # número mira ese tiempo para atrás y la IA elige
        # el mejor sitio dentro; el clip dura los segundos
        # elegidos en el modo.
        for minutos in (1, 2, 3, 4, 5, 10, 30):
            b = tk.Button(
                fila_nums, text=str(minutos), bg=AZUL,
                fg=SOBRE_AZUL, relief="flat",
                font=("Segoe UI", 12, "bold"),
                command=lambda m=minutos: self._crear_clip_ultimos(m))
            b.pack(side="left", padx=(4, 0), ipadx=4)
            self.btns_clip_ult.append(b)
        tk.Label(self.fila_vivo, text="minutos para atrás",
                 bg=BG, fg=SUAVE,
                 font=("Segoe UI", 8)).pack(anchor="w")
        # fila_vivo solo se empaqueta en modo en vivo (_preparar).
        fila2 = tk.Frame(win, bg=BG)
        fila2.pack(fill="x", padx=12, pady=(8, 2))
        self.btn_clip = tk.Button(
            fila2, text="🎬 Crear clip desde aquí", bg=AZUL,
            fg=SOBRE_AZUL, relief="flat",
            font=("Segoe UI", 11, "bold"), command=self._crear_clip)
        self.btn_clip.pack(side="left")
        self.btn_detener = tk.Button(
            fila2, text="⏹ Detener el en vivo", bg=PANEL, fg=TEXTO,
            relief="flat", command=self._detener_en_vivo)
        # Solo en vivo (ver _preparar).
        tk.Button(fila2, text="Cerrar", bg=PANEL, fg=TEXTO,
                  relief="flat",
                  command=self.cerrar).pack(side="left", padx=(8, 0))
        # Marcar tramo (1.16): mientras se VE el video (en
        # cualquier modo, también con el trabajo de fondo
        # corriendo), se marca el inicio y el fin del tramo
        # bueno y se crea el clip EXACTO de ahí a ahí, con el
        # acabado del modo. Si solo se marca el inicio, el clip
        # dura lo configurado en el modo desde ese punto.
        self.marca_inicio = None
        self.marca_fin = None
        fila_marca = tk.Frame(win, bg=BG)
        fila_marca.pack(fill="x", padx=12, pady=(8, 2))
        tk.Button(fila_marca, text="🚩 Marcar inicio", bg=PANEL,
                  fg=TEXTO, relief="flat",
                  command=self._marcar_inicio).pack(side="left")
        tk.Button(fila_marca, text="🏁 Marcar fin", bg=PANEL,
                  fg=TEXTO, relief="flat",
                  command=self._marcar_fin).pack(side="left",
                                                 padx=(6, 0))
        self.btn_clip_marcado = tk.Button(
            fila_marca, text="🎬 Crear clip con lo marcado",
            bg=AZUL_OSCURO, fg="white", relief="flat",
            font=("Segoe UI", 10, "bold"),
            command=self._crear_clip_marcado)
        self.btn_clip_marcado.pack(side="left", padx=(6, 0))
        self.lbl_marcas = tk.Label(
            win, text="Sin marcas todavía: mientras ves, marca "
                      "el inicio (y el fin, si quieres) del "
                      "tramo bueno.", bg=BG, fg=SUAVE,
            font=("Segoe UI", 9))
        self.lbl_marcas.pack(anchor="w", padx=12)
        # Visor web (1.26 → retirado en la 1.33): la ventana
        # Chromium aparte ya no se abre en ningún camino;
        # estos campos quedan en su valor neutro porque el
        # bucle los consulta, y _drenar_web/_web_chequeo
        # salen al momento con _web_activo en False.
        self._web_vid = None
        self._web_proc = None
        self._web_cola = None
        self._web_activo = False
        self._preparar()
        self._bucle()

    # ---------- Visor web Chromium (1.26) ----------
    def _intentar_visor_web(self, es_vivo, archivo=None):
        """Intenta abrir la ventana Chromium del visor.
        En vivo: la página reproduce los PEDAZOS locales
        que el monitor va cerrando (la arquitectura que
        aprobó el dueño: fluido porque es archivo, con el
        retraso del pedazo). Archivo: el video se sirve
        local y se ve fluido igual. True si la ventana
        quedó lanzada (la de Tk se esconde); si el motor
        no está o el proceso muere al abrir, se cae al
        visor de fotogramas de siempre."""
        try:
            import visor_web
            if not visor_web.disponible():
                return False
            vid = f"v{id(self)}"
            self._web_vid = vid
            ped_min = int(self.est.get("pedazo_min", 10) or 10)
            if es_vivo:
                # 1.28: la carpeta de pedazos va registrada:
                # la página los adopta también desde el
                # disco, no solo por el aviso en cola (la
                # falla del dueño: pedazos cerrados que el
                # visor nunca adoptó).
                _dir_ped = None
                if getattr(self, "buffer_dir", None):
                    _dir_ped = os.path.join(
                        os.path.dirname(self.buffer_dir),
                        "_pedazos")
                self._web_cola = visor_web.registrar_visor(
                    vid, fuente={"tipo": "pedazos",
                                 "en_vivo": True},
                    pedazo_min=ped_min,
                    dir_pedazos=_dir_ped)
            else:
                self._web_cola = visor_web.registrar_visor(
                    vid, archivo=archivo)
                visor_web.poner_fuente(vid, {
                    "tipo": "archivo",
                    "src": f"/media?id={vid}",
                    "en_vivo": False})
            titulo = "ChipeoClip · " + self._NOMBRES.get(
                self.modo, "Visor")
            self._web_proc = visor_web.lanzar_ventana(
                vid, titulo)
            self._web_activo = True
            self._web_inicio = time.monotonic()
            self.win.withdraw()
            self.win.after(1800, self._web_chequeo)
            return True
        except Exception:
            self._web_activo = False
            self._web_proc = None
            return False

    def _web_chequeo(self):
        """Si el proceso del visor web murió al abrir (sin
        WebView2, por ejemplo), se vuelve al visor de
        fotogramas: la ventana de Tk reaparece tal cual."""
        if self.cerrado or not self._web_activo:
            return
        if self._web_proc is not None \
                and self._web_proc.poll() is not None:
            self._web_activo = False
            self._web_proc = None
            try:
                import visor_web
                visor_web.desregistrar_visor(self._web_vid)
            except Exception:
                pass
            try:
                self.win.deiconify()
            except Exception:
                pass

    def _drenar_web(self):
        """Aplica lo que la página del visor web pidió
        (botones por número, detener) y le devuelve el
        estado vivo. Corre en el bucle, en el hilo de la
        ventana."""
        if not self._web_activo:
            return
        if self._web_proc is not None \
                and self._web_proc.poll() is not None:
            if time.monotonic() - getattr(
                    self, "_web_inicio", 0) < 2.5:
                # Murió AL ABRIR (el motor no está en esta
                # computadora): caída al visor de
                # fotogramas, NO cierre.
                self._web_activo = False
                self._web_proc = None
                try:
                    import visor_web
                    visor_web.desregistrar_visor(
                        self._web_vid)
                except Exception:
                    pass
                try:
                    self.win.deiconify()
                except Exception:
                    pass
                return
            # El dueño cerró la ventana web: el visor se
            # cierra (el monitor del en vivo NO se detiene).
            self.cerrar()
            return
        try:
            import visor_web
            while self._web_cola is not None:
                try:
                    accion, datos = self._web_cola.get_nowait()
                except queue.Empty:
                    break
                if accion == "clip_ultimos":
                    self._crear_clip_ultimos(
                        int(datos.get("minutos", 1)))
                elif accion == "detener":
                    self._detener_en_vivo()
            # 1.28: el estado que ve la página sale del
            # estado CRUDO del monitor y del progreso del
            # pedazo (frescos siempre), no de la etiqueta
            # del visor de fotogramas — en modo web esa
            # etiqueta casi no cambia y la página se
            # quedaba con un texto viejo y fijo.
            _estado_vivo = (self.est.get("live_estado")
                            or "").strip()
            _prog_vivo = (self.est.get("live_progreso_txt")
                          or "").strip()
            _txt_estado = " · ".join(
                x for x in (_estado_vivo, _prog_vivo) if x) \
                or self.lbl_estado.cget("text")
            visor_web.poner_estado(
                self._web_vid, _txt_estado,
                clips=len(self.est.get("clips_live") or []),
                progreso=_prog_vivo)
        except Exception:
            pass

    # ---------- Preparación según la fuente del modo ----------
    def _preparar(self):
        app = self.app
        if getattr(self, "fuente_directa", None):
            # Ver un clip terminado: en el visor de
            # fotogramas del propio programa. 1.33: la
            # ventana Chromium aparte ya NO se abre en
            # ningún camino de ver video o clips (dictado
            # del dueño: nada fuera del programa).
            self._adoptar_archivo(self.fuente_directa)
            return
        tipo, fuente = app._fuente_para_visor(self.modo)
        if self.modo == "envivo" and fuente:
            self.es_vivo = True
            self.fuente = fuente
            # 1.25: el área de imagen NUNCA abre como una
            # ventana en blanco: desde el primer segundo dice
            # qué está pasando, en grande, dentro de la misma
            # imagen (el dueño reportó «Ver en En vivo me abre
            # una pestaña aparte sin imagen, en blanco»: era
            # esta ventana esperando sin decir nada en el área
            # grande mientras el en vivo conectaba).
            self.lbl_img.config(
                text="🔴 Conectando con el en vivo…\n"
                     "La imagen aparece aquí mismo en unos "
                     "segundos.")
            salida = os.path.join(app._carpeta_clips(), "envivo")
            self.buffer_dir = os.path.join(salida, "_buffer_en_vivo")
            self.btn_vivo.pack(side="left", padx=(6, 0))
            self.btn_detener.pack(side="left", padx=(8, 0))
            self.fila_vivo.pack(fill="x", padx=12, pady=(8, 0))
            # 1.26: junto a Pausa NO van los saltos de 30 s
            # ni de 5 min en el en vivo (pedido del dueño);
            # queda el de 30 min y mandan los números.
            for delta_s, btn_s in self.btns_salto:
                if delta_s in (-30, -300):
                    btn_s.pack_forget()
            error = app._arrancar_monitor_en_vivo(fuente)
            if error:
                self.lbl_estado.config(text=error)
                self.reproduciendo = False
            else:
                self.lbl_estado.config(
                    text="Mirando el en vivo. Cuando pase algo "
                         "emocionante, echa para atrás con los "
                         "botones y crea el clip desde ahí.")
            # 1.33: el en vivo se ve en la VENTANA PRINCIPAL
            # (vista fija de arriba); este visor ya no se
            # abre para el en vivo y la ventana Chromium
            # aparte quedó retirada de todos los caminos.
            # El análisis (IA, clips, letras) corre por
            # debajo igual que siempre.
            return
        if tipo == "archivo" and fuente:
            self._adoptar_archivo(fuente)
            return
        self.reproduciendo = False
        self.btn_play.config(state="disabled")
        self.btn_clip.config(state="disabled")
        self.btn_clip_marcado.config(state="disabled")
        hilo = self.est.get("hilo")
        trabajando = hilo is not None and hilo.is_alive()
        if tipo == "link":
            self.lbl_img.config(text="Sin video todavía")
            if trabajando:
                # El modo está generando/analizando AHORA: el
                # visor se queda esperando y adopta el video solo
                # en cuanto esté en la computadora (ver _bucle),
                # sin detener el trabajo de fondo.
                self.lbl_estado.config(
                    text="Este modo está trabajando ahora: el "
                         "video se verá aquí en cuanto esté en "
                         "tu computadora, sin detener el trabajo.")
            else:
                # 1.18 (falla de la 1.17 en Podcast): antes el
                # visor se quedaba VACÍO con un link pegado. Hoy
                # VER baja el video DENTRO del programa y lo
                # muestra en este mismo visor cuando está listo.
                self._descargar_para_ver(fuente)
        else:
            self.lbl_img.config(text="Sin video todavía")
            self.lbl_estado.config(
                text="Primero pega un link o elige un archivo "
                     "en este modo, y después ábrelo aquí con Ver.")

    def _descargar_para_ver(self, link):
        """VER con un link pegado (1.18): el video se baja
        DENTRO del programa, en la carpeta de descargas de
        este modo, y se muestra en ESTE visor en cuanto está
        en la computadora. Nada de navegador, nada de ventana
        vacía: mientras baja, el visor dice que está bajando
        y cuánto va; si falla, el aviso sale en español
        simple (error_amable), nunca el error técnico."""
        if getattr(self, "_descargando_para_ver", False):
            return
        self._descargando_para_ver = True
        self.lbl_img.config(text="Bajando el video…")
        self.lbl_estado.config(
            text="Bajando el video para que lo veas aquí "
                 "dentro del programa…")
        carpeta = os.path.join(
            self.app._carpeta_descargas(), self.modo)

        _ultimo_pct_ver = [-1]

        def progreso(v):
            # 1.20: el progreso va por la cola; el hilo de la
            # descarga NUNCA toca la ventana directamente.
            # 1.25 (punto 10): el % baja de 1 en 1 también
            # aquí: si el motor reporta un salto (5 → 23), se
            # encolan todos los enteros del medio.
            if self.cerrado:
                return
            v = max(0, min(100, int(v)))
            for x in range(_ultimo_pct_ver[0] + 1, v + 1):
                self._cola_ui.put(
                    ("descarga_progreso",
                     f"Bajando el video para verlo aquí… "
                     f"{x}%"))
            if v > _ultimo_pct_ver[0]:
                _ultimo_pct_ver[0] = v

        def trabajo():
            try:
                ruta = clip_engine.download_video(
                    link, carpeta, progress=progreso)
            except Exception as e:
                self._descargando_para_ver = False
                registrar_evento("error", f"Visor, descarga: {e}")
                if not self.cerrado:
                    self._cola_ui.put(
                        ("descarga_error",
                         error_amable(e, "descarga")))
                return
            self._descargando_para_ver = False
            if not self.cerrado:
                self._cola_ui.put(("descarga_ok", ruta))

        threading.Thread(target=trabajo, daemon=True).start()

    def _adoptar_archivo(self, fuente):
        """El visor toma este archivo como su video: lee su
        duración en un hilo y habilita los controles. Lo usa
        _preparar y también el bucle cuando el trabajo de fondo
        del modo termina de bajar el video (el visor lo adopta
        solo, sin cerrarse ni detener el trabajo)."""
        if not fuente:
            # 1.18: adoptar "nada" era el camino del error en
            # inglés de la 1.17; se avisa en español y no se
            # toca nada más.
            self.lbl_estado.config(
                text="Todavía no hay video para mostrar aquí. "
                     "Pega un link o elige un archivo en este "
                     "modo.")
            return
        self.fuente = fuente
        self.reproduciendo = True
        self.btn_play.config(state="normal", text="⏸ Pausa")
        self.btn_clip.config(state="normal")
        self.btn_clip_marcado.config(state="normal")

        def leer_duracion():
            try:
                self.duracion = clip_engine.video_duration_seconds(
                    fuente)
            except Exception:
                self.duracion = 0.0

        threading.Thread(target=leer_duracion, daemon=True).start()
        self.lbl_estado.config(
            text="Viendo el video de este modo. Echa para "
                 "atrás con los botones y crea el clip desde "
                 "el momento que quieras.")
        self._iniciar_pipeline()
        self._audio_sincronizar()

    # ---------- Reproducción fluida de archivos (1.16) -------
    # Antes el visor sacaba UN frame por proceso de ffmpeg
    # cada ~350 ms: con un video local se veía "pausado", como
    # fotos sueltas (~2-3 fps). Ahora, al adoptar un archivo,
    # UN SOLO ffmpeg continuo va dejando los frames ya
    # extraídos a 12 fps en una carpeta temporal, y el bucle
    # solo PINTA el frame que toca según el reloj: la
    # reproducción se ve moviéndose de verdad. La extracción
    # va por delante de la reproducción (a 480 px, ffmpeg
    # extrae mucho más rápido que el tiempo real).
    def _iniciar_pipeline(self, con_hwaccel=True):
        self._detener_pipeline()
        if not self.fuente or self.es_vivo:
            return
        import tempfile
        try:
            self._pipe_dir = tempfile.mkdtemp(
                prefix="chipeo_visor_")
            patron = os.path.join(self._pipe_dir, "f_%06d.jpg")
            # 1.22 (punto C2): el canal de frames también
            # decodifica con la GRÁFICA (hwaccel del perfil)
            # si la hay; si el proceso muere sin dar frames,
            # _mostrar_frame_pipeline lo reintenta por CPU
            # y el motivo queda en el historial.
            hw = []
            if con_hwaccel:
                try:
                    hw = clip_engine.args_decodificador_gpu()
                except Exception:
                    hw = []
            self._pipe_con_hwaccel = bool(hw)
            cmd = [clip_engine.FFMPEG, "-y", "-v", "error"] \
                + hw + [
                   "-i", self.fuente,
                   "-vf", f"fps={self._pipe_fps},"
                          f"scale={self.ANCHO}:-2,setsar=1",
                   "-q:v", "5", "-t", "1800", patron]
            self._pipe_proc = clip_engine._popen_registrado(
                cmd, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
            self._pipe_idx = -1
            self._pipe_disponibles = 0
        except Exception:
            self._pipe_dir = None
            self._pipe_proc = None

    def _detener_pipeline(self):
        if self._pipe_proc is not None:
            try:
                self._pipe_proc.terminate()
                self._pipe_proc.wait(timeout=2)
            except Exception:
                try:
                    self._pipe_proc.kill()
                except Exception:
                    pass
            self._pipe_proc = None
        if self._pipe_dir:
            import shutil
            shutil.rmtree(self._pipe_dir, ignore_errors=True)
            self._pipe_dir = None

    # ---------- Sonido del visor (1.24) ----------
    # Tramos de 60 s: extraer un tramo largo tardaba más
    # que el margen de desfase y el sonido no arrancaba
    # nunca (bucle de re-extracción); 60 s se extraen en
    # ~1 s y el vigilante encadena el siguiente tramo.
    _AUDIO_TRAMO = 60.0  # segundos por tramo de audio

    def _audio_parar(self):
        """Detiene el sonido del visor (si está sonando)."""
        if self._winsound is not None:
            try:
                self._winsound.PlaySound(None, 0)
            except Exception:
                pass
        self._audio_inicio = None
        self._audio_dur = 0.0

    def _audio_sincronizar(self):
        """(Re)arranca el sonido en el punto del reloj: se
        extrae el tramo de audio desde ahí en un hilo y,
        cuando está listo, la cola lo pone a sonar. En vivo
        no lleva sonido por esta vía (el buffer se ve, como
        siempre). Sin winsound (fuera de Windows) no suena
        nada y el visor sigue igual que siempre."""
        self._audio_parar()
        if self._winsound is None or self.es_vivo \
                or not self.fuente or not self.reproduciendo \
                or self.cerrado:
            return
        if self._fuente_tiene_audio is None:
            try:
                self._fuente_tiene_audio = \
                    clip_engine._tiene_audio(self.fuente)
            except Exception:
                self._fuente_tiene_audio = False
        if not self._fuente_tiene_audio:
            return
        if self._audio_extrayendo:
            return
        self._audio_extrayendo = True
        inicio = max(0.0, self.reloj)
        fuente, wav = self.fuente, self._audio_wav

        def extraer():
            try:
                subprocess.run(
                    [clip_engine.FFMPEG, "-y", "-v", "error",
                     "-ss", f"{inicio:.2f}", "-i", fuente,
                     "-vn", "-t", f"{self._AUDIO_TRAMO:.0f}",
                     "-c:a", "pcm_s16le", "-ar", "44100",
                     "-ac", "2", wav],
                    check=True, capture_output=True,
                    creationflags=clip_engine._sin_ventana())
                self._cola_ui.put(("audio_listo", inicio))
            except Exception:
                pass
            finally:
                self._audio_extrayendo = False

        threading.Thread(target=extraer, daemon=True).start()

    def _audio_vigilar(self):
        """Si el tramo de audio se está acabando y el video
        sigue, se extrae el siguiente tramo desde el reloj
        (el sonido no se corta a mitad de un clip largo)."""
        if self._audio_inicio is None or not self.reproduciendo:
            return
        if self.reloj > self._audio_inicio + self._audio_dur - 1.5 \
                and (self.duracion <= 0
                     or self.reloj < self.duracion - 0.5):
            self._audio_sincronizar()

    def _mostrar_frame_pipeline(self):
        """Pinta el frame pre-extraído que toca según el
        reloj. Si el extractor aún no llegó a ese frame,
        pinta el último que tenga (la imagen se queda un
        instante y sigue cuando el extractor lo alcanza)."""
        if not self._pipe_dir:
            return False
        # Respaldo hwaccel (1.22): si el canal arrancó con
        # la gráfica y el proceso murió SIN dar ni un frame,
        # la gráfica no sirvió para decodificar: se registra
        # el motivo y se reintenta por el procesador.
        if getattr(self, "_pipe_con_hwaccel", False) \
                and self._pipe_proc is not None \
                and self._pipe_proc.poll() is not None \
                and self._pipe_disponibles == 0:
            self._pipe_con_hwaccel = False
            registrar_evento(
                "visor_hwaccel",
                "La decodificación por gráfica del visor "
                "falló; el visor sigue con el procesador.")
            self._iniciar_pipeline(con_hwaccel=False)
            return True
        ahora = time.monotonic()
        if ahora - self._pipe_ultima_lista > 0.4:
            self._pipe_ultima_lista = ahora
            try:
                self._pipe_disponibles = len(
                    os.listdir(self._pipe_dir))
            except OSError:
                pass
        idx = int(self.reloj * self._pipe_fps)
        if self._pipe_disponibles:
            idx = min(idx, self._pipe_disponibles - 1)
        if idx < 0 or idx == self._pipe_idx:
            return True
        ruta = os.path.join(self._pipe_dir,
                            f"f_{idx + 1:06d}.jpg")
        if not os.path.isfile(ruta):
            return True
        try:
            from PIL import Image, ImageTk
            with Image.open(ruta) as im:
                # Los frames ya salen del extractor al ancho
                # del visor y en RGB: convertir/copiar de más
                # en cada frame era parte de la lentitud.
                if im.mode != "RGB":
                    im = im.convert("RGB")
                if im.width > self.ANCHO or im.height > self.ALTO:
                    im.thumbnail((self.ANCHO, self.ALTO))
                # Pegar sobre la MISMA imagen de Tk en vez
                # de crear una PhotoImage nueva por frame:
                # crearla era el cuello de botella del
                # pintado (la imagen se veía a tirones).
                if self._foto is not None \
                        and self._foto.width() == im.width \
                        and self._foto.height() == im.height:
                    self._foto.paste(im)
                else:
                    self._foto = ImageTk.PhotoImage(im)
            self.lbl_img.config(image=self._foto, text="")
            self._pipe_idx = idx
            self.lbl_tiempo.config(
                text=f"{self._fmt(self.reloj)} / "
                     f"{self._fmt(self.duracion)}")
        except Exception:
            pass
        return True

    def _reintentar_fuente(self):
        """Sin video todavía (modo de archivo): cada ~1 s se
        revisa si el trabajo de fondo ya dejó el video en la
        carpeta del modo, y si apareció, el visor lo adopta."""
        self._reintentos = getattr(self, "_reintentos", 0) + 1
        if self._reintentos % 3:
            return
        tipo, fuente = self.app._fuente_para_visor(self.modo)
        if tipo == "archivo" and fuente:
            self._adoptar_archivo(fuente)

    # ---------- Reproducción por frames ----------
    def _actualizar_estado_espera(self):
        """En vivo SIN imagen todavía (1.16): la barra de estado
        dice QUÉ está pasando, en vivo, en vez de un "Cargando…"
        eterno: conectando, ya conectado esperando la primera
        imagen (con los segundos que van), o el error del
        monitor en español si no se pudo conectar."""
        error = self.est.get("live_error")
        if error:
            self.lbl_img.config(text="No se pudo conectar")
            self.lbl_estado.config(
                text=f"No se pudo conectar con ese en vivo: {error}")
            return
        crudo = self.est.get("live_estado") or ""
        van = int(time.monotonic() - self._t_apertura)
        # 1.25: también en los primeros segundos el aviso va
        # DENTRO del área de imagen (antes solo cambiaba la
        # letra chiquita de estado y el área grande quedaba
        # con un «Cargando…» que se leía como ventana en
        # blanco).
        if van < 25:
            if crudo.startswith("Viendo"):
                self.lbl_img.config(
                    text="🔴 Ya conectado.\nEsperando la "
                         f"primera imagen (van {van} s)…")
            elif crudo:
                self.lbl_img.config(
                    text="🔴 " + (crudo if crudo.endswith("…")
                                  else crudo + "…"))
        if van >= 25:
            # Espera LARGA (1.20): nada de «Cargando…» eterno
            # sin explicación. Se dice el motivo que se puede
            # saber (la señal no ha llegado / llegó pero la
            # imagen no sale) y que se sigue intentando solo.
            self.lbl_img.config(text="Sin imagen todavía")
            try:
                info = clip_engine.info_buffer_en_vivo(
                    self.buffer_dir)
                total = info.get("total", 0)
            except Exception:
                total = 0
            if total and total > 0:
                detalle = ("El en vivo está llegando (ya van "
                           f"{self._fmt_ms(total)} guardados), "
                           "pero la primera imagen está tardando "
                           "en salir.")
            else:
                detalle = ("La señal del en vivo está tardando "
                           "en llegar.")
            _prog25 = (self.est.get("live_progreso_txt")
                       or "").strip()
            self.lbl_estado.config(
                text=detalle
                       + (f" {_prog25}." if _prog25 else "")
                       + " Sigo intentando solo; si el "
                       "en vivo es de YouTube, revisa que el "
                       "link sea del en vivo que está al aire "
                       "ahora.")
            return
        if crudo.startswith("Viendo"):
            texto = ("Ya conectado, esperando la primera imagen "
                     f"(van {van} s)…")
        elif crudo:
            texto = crudo if crudo.endswith("…") else crudo + "…"
        else:
            texto = "Conectando con el en vivo…"
        _prog_t = (self.est.get("live_progreso_txt")
                   or "").strip()
        if _prog_t:
            texto += " · " + _prog_t
        self.lbl_estado.config(text=texto)

    def _drenar_cola_ui(self):
        """Recoge lo que los hilos dejaron en la cola y lo
        aplica EN EL HILO DE LA VENTANA (1.20): frames,
        progreso y fin de la descarga para ver, avisos de
        clip creado. Sin esto, los hilos se bloqueaban al
        tocar la ventana y el visor no pintaba nunca."""
        while True:
            try:
                evento = self._cola_ui.get_nowait()
            except queue.Empty:
                return
            tipo = evento[0]
            try:
                if tipo == "pedazo":
                    # 1.26: el monitor cerró un pedazo del
                    # en vivo: la página del visor web lo
                    # ofrece al momento y el estado dice la
                    # verdad (pedazo listo, con su retraso).
                    _t, numero_p, ruta_p, dur_p = evento
                    if self._web_activo and self._web_vid:
                        try:
                            import visor_web
                            visor_web.poner_pedazo(
                                self._web_vid, numero_p, ruta_p)
                            # El mapa se resincroniza con
                            # el disco: el buffer rodante
                            # borra los pedazos viejos y la
                            # página deja de ofrecerlos.
                            dir_ped = os.path.join(
                                os.path.dirname(
                                    self.buffer_dir or ""),
                                "_pedazos")
                            mapa_p = {}
                            if os.path.isdir(dir_ped):
                                for n_p in os.listdir(dir_ped):
                                    if n_p.startswith(
                                            "pedazo_") \
                                            and n_p.endswith(
                                                ".mp4"):
                                        try:
                                            mapa_p[int(
                                                n_p[7:10])] \
                                                = os.path.join(
                                                    dir_ped, n_p)
                                        except ValueError:
                                            pass
                            if mapa_p:
                                visor_web.poner_pedazos(
                                    self._web_vid, mapa_p)
                        except Exception:
                            pass
                    self.lbl_estado.config(
                        text=f"Pedazo {numero_p} listo "
                             f"({dur_p / 60.0:.0f} min): se está "
                             f"viendo con el retraso del "
                             f"pedazo. Los clips salen de este "
                             f"material.")
                elif tipo == "frame":
                    _t, gen, error = evento
                    if gen == self._frame_gen:
                        self._mostrar_frame(error)
                elif tipo == "descarga_progreso":
                    self.lbl_estado.config(text=evento[1])
                elif tipo == "descarga_ok":
                    # Aviso de todo (1.20): la descarga del
                    # visor también deja su evento.
                    avisar_evento(
                        "descarga_terminada",
                        "Descarga terminada: "
                        + os.path.basename(evento[1]),
                        evento[1], self.modo)
                    self._adoptar_archivo(evento[1])
                elif tipo == "descarga_error":
                    self.lbl_img.config(text="No se pudo bajar")
                    self.lbl_estado.config(text=evento[1])
                elif tipo == "audio_listo":
                    # El tramo de audio ya se extrajo: a
                    # sonar desde su punto, si el visor sigue
                    # reproduciendo y el reloj no se fue muy
                    # lejos del inicio del tramo.
                    _t, inicio = evento
                    if self.reproduciendo and not self.cerrado \
                            and self._winsound is not None \
                            and abs(self.reloj - inicio) < \
                            self._AUDIO_TRAMO:
                        desfase = max(0.0, self.reloj - inicio)
                        self._audio_inicio = inicio
                        self._audio_dur = self._AUDIO_TRAMO
                        if desfase > 4.0:
                            # Llegó MUY tarde (extracción
                            # lenta): se re-extrae desde el
                            # reloj. Con tramos de 60 s esto
                            # es raro; el margen viejo de 1 s
                            # hacía que el sonido no arrancara
                            # nunca en PCs lentas.
                            self._audio_sincronizar()
                        else:
                            self._winsound.PlaySound(
                                self._audio_wav,
                                self._winsound.SND_FILENAME
                                | self._winsound.SND_ASYNC
                                | self._winsound.SND_NODEFAULT)
                elif tipo == "aviso_clip":
                    _t, texto, cual = evento
                    self.lbl_estado.config(text=texto)
                    if cual == "ult":
                        for b in self.btns_clip_ult:
                            b.config(state="normal")
                    elif cual == "clip":
                        self.btn_clip.config(state="normal")
                    elif cual == "marcado":
                        self.btn_clip_marcado.config(
                            state="normal")
            except Exception:
                pass

    def _bucle(self):
        if self.cerrado:
            return
        self._drenar_cola_ui()
        if self._web_activo:
            # La ventana Chromium manda: no se extraen
            # fotogramas (para eso está el motor web); solo
            # se atienden sus botones y su estado.
            self._drenar_web()
            if self.cerrado:
                return
            try:
                self._tick_id = self.win.after(400, self._bucle)
            except Exception:
                self._tick_id = None
            return
        # Vigilante anti-cuelgue (1.20): si un pedido de
        # frame lleva más de 20 s sin volver (un proceso
        # pegado), se da por perdido y se pide otro; el
        # resultado viejo, si llega, se ignora por su
        # número de generación.
        if (self._extrayendo and self._frame_inicio is not None
                and time.monotonic() - self._frame_inicio > 20):
            self._extrayendo = False
            self._frame_gen += 1
            self._frame_inicio = None
        # El reloj avanza por TIEMPO REAL transcurrido entre
        # ticks (1.16), no por un paso fijo: así la velocidad
        # de reproducción es la del video aunque el tick sea
        # más rápido para pintar más frames por segundo.
        ahora = time.monotonic()
        dt = 0.0 if self._ultimo_tick is None \
            else min(1.0, ahora - self._ultimo_tick)
        self._ultimo_tick = ahora
        if self.es_vivo and self._foto is None:
            self._actualizar_estado_espera()
        if not self.es_vivo and not self.fuente:
            # El trabajo de fondo del modo puede estar bajando
            # el video: si ya apareció, el visor lo adopta solo.
            self._reintentar_fuente()
        if self.reproduciendo and (self.es_vivo or self.fuente):
            if not self.es_vivo:
                if self.duracion > 0:
                    self.reloj = min(self.reloj + dt,
                                      self.duracion)
                else:
                    self.reloj += dt
                self._audio_vigilar()
            elif self.edad > 0:
                # Viendo algo de atrás: el borde en vivo se va
                # acercando en tiempo real.
                self.edad = max(0.0, self.edad - dt)
            if not self.es_vivo and self._pipe_dir:
                # Archivo con canal de frames: se pinta el
                # frame pre-extraído (fluido, ~15 fps).
                self._mostrar_frame_pipeline()
            else:
                self._pedir_frame()
        # Con archivo el tick es corto (más frames pintados
        # por segundo). En vivo (1.22, punto C): el tick
        # baja de 350 a 200 ms — junto con la cola de «solo
        # el frame más reciente» y la decodificación por
        # gráfica, el en vivo se ve fluido en vez de
        # frizado.
        paso = 40 if (not self.es_vivo and self.fuente) \
            else (200 if self.es_vivo else self.PASO_MS)
        try:
            self._tick_id = self.win.after(paso, self._bucle)
        except Exception:
            self._tick_id = None

    def _frame_actual_sync(self):
        """Extrae el frame del punto actual (síncrono; lo usa el
        hilo de refresco y las pruebas). Devuelve (png, info)."""
        if self.es_vivo:
            png, info = clip_engine.frame_en_buffer(
                self.buffer_dir, self.edad, self._frame_png,
                ancho=self.ANCHO)
            self.total_buffer = info["total"]
            self.posicion_buffer = info["posicion"]
            self.edad = info["edad_real"]
            return png, info
        if not self.fuente:
            # 1.18: sin video todavía NO se llama al motor con
            # la ruta en None (eso era el error en inglés que
            # se veía detrás del visor en la 1.17).
            raise RuntimeError("Todavía no hay video para "
                               "mostrar aquí.")
        clip_engine.extraer_frame_visor(self.fuente, self.reloj,
                                        self._frame_png,
                                        ancho=self.ANCHO)
        return self._frame_png, {}

    def _pedir_frame(self):
        if self._extrayendo or self.cerrado:
            return
        self._extrayendo = True
        self._frame_gen += 1
        gen = self._frame_gen
        self._frame_inicio = time.monotonic()

        def trabajo():
            error = None
            try:
                self._frame_actual_sync()
            except Exception as e:
                error = str(e)
            self._extrayendo = False
            # 1.20: el resultado va a la COLA; lo pinta el
            # hilo de la ventana en el próximo tick. Llamar
            # win.after() desde aquí bloqueaba el visor en
            # «Cargando…» para siempre.
            if not self.cerrado:
                self._cola_ui.put(("frame", gen, error))

        threading.Thread(target=trabajo, daemon=True).start()

    def _mostrar_frame(self, error=None):
        if self.cerrado:
            return
        if error:
            # En vivo y aún sin primera imagen: el estado de
            # espera (conectando / esperando / error del monitor)
            # manda en la barra; no se tapa con el error crudo de
            # "todavía no hay imágenes".
            if self.es_vivo and self._foto is None:
                self._actualizar_estado_espera()
                return
            # 1.18: nunca el error técnico crudo en pantalla.
            self.lbl_estado.config(text=error_amable(error))
            return
        try:
            from PIL import Image, ImageTk
            with Image.open(self._frame_png) as im:
                im = im.convert("RGB")
                im.thumbnail((self.ANCHO, self.ALTO))
                self._foto = ImageTk.PhotoImage(im)
            self.lbl_img.config(image=self._foto, text="")
            self._ultimo_frame_ok = time.monotonic()
        except Exception:
            return
        if self.es_vivo:
            # Indicador de posición (1.16): se VE dónde se está
            # parado dentro del en vivo.
            if self.edad < 1:
                self.lbl_tiempo.config(
                    text=f"🔴 En vivo (borde) · buffer acumulado: "
                         f"{self._fmt_ms(self.total_buffer)}")
            else:
                self.lbl_tiempo.config(
                    text=f"⏪ Viendo −{self._fmt_ms(self.edad)} "
                         f"del en vivo · buffer acumulado: "
                         f"{self._fmt_ms(self.total_buffer)}")
        else:
            self.lbl_tiempo.config(
                text=f"{self._fmt(self.reloj)} / "
                     f"{self._fmt(self.duracion)}")

    # ---------- Controles ----------
    def _play_pausa(self):
        self.reproduciendo = not self.reproduciendo
        self.btn_play.config(
            text="⏸ Pausa" if self.reproduciendo else "▶ Seguir")
        if self.reproduciendo:
            self._pedir_frame()
            self._audio_sincronizar()
        else:
            self._audio_parar()

    _NOMBRES_SALTO = {30: "30 s", 300: "5 min", 1800: "30 min"}

    def _saltar(self, delta):
        """delta: segundos en la línea de tiempo del video
        (negativo = para atrás). En vivo se traduce a edad.

        1.16: nada de fallos en silencio. Si el salto pide más
        atrás de lo que el buffer ha acumulado, el visor lo DICE
        en su barra de estado y se va hasta lo más viejo que
        haya, para que se note que el botón sí respondió."""
        if self.es_vivo:
            try:
                info = clip_engine.info_buffer_en_vivo(
                    self.buffer_dir)
                self.total_buffer = info["total"]
            except Exception:
                pass
            total = self.total_buffer
            if total <= 0:
                self.lbl_estado.config(
                    text="Todavía no hay nada del en vivo "
                         "guardado: espera unos segundos a que "
                         "llegue la primera imagen y prueba "
                         "de nuevo.")
                return
            pedida = self.edad - delta
            if pedida > total:
                nombre = self._NOMBRES_SALTO.get(
                    abs(int(delta)), f"{abs(int(delta))} s")
                self.lbl_estado.config(
                    text=f"Llevas {self._fmt_ms(total)} viendo; "
                         f"el salto de {nombre} funciona cuando "
                         f"hayan pasado "
                         f"{self._fmt_ms(abs(delta))}. Te muestro "
                         f"lo más viejo que hay por ahora.")
                self.edad = max(0.0, total - 0.1)
            else:
                self.edad = max(0.0, pedida)
        else:
            tope = self.duracion if self.duracion > 0 else 1e9
            self.reloj = min(max(0.0, self.reloj + delta), tope)
            if self.reproduciendo:
                # El sonido salta con la imagen.
                self._audio_sincronizar()
        self._pedir_frame()

    def _volver_al_vivo(self):
        self.edad = 0.0
        self.reproduciendo = True
        self.btn_play.config(text="⏸ Pausa")
        self._pedir_frame()

    def _detener_en_vivo(self):
        stop = self.est.get("stop_event")
        if stop is not None:
            stop.set()
            self.lbl_estado.config(text="Deteniendo el en vivo…")
        else:
            self.lbl_estado.config(
                text="El en vivo de este modo no está corriendo.")

    def _subs_del_modo(self):
        """(ruta_srt, animación) del texto en pantalla del modo
        dueño de este visor: el .srt que el modo bajó de su
        video, si su interruptor está en Sí; (None, animación)
        si no hay subtítulos o el modo lo tiene apagado."""
        anim = self.est.get("texto_anim", "color")
        if not self.est.get("texto_si", True):
            return None, anim
        try:
            cand = os.path.join(self.app._carpeta_descargas(),
                                self.modo, "subs.srt")
        except Exception:
            return None, anim
        if os.path.isfile(cand):
            return cand, anim
        # IA (1.23): el interruptor está en Sí pero el video
        # no trajo subtítulos: la IA transcribe lo que se
        # habla (Whisper local) y crea el subs.srt de
        # verdad, para que el texto SÍ salga — la queja
        # del dueño en la 1.16 era justo esta: subtítulos
        # activados que no salían. Si la IA no está o no
        # pudo, se devuelve None como siempre.
        try:
            fuente = getattr(self, "fuente", None)
            if fuente and os.path.isfile(fuente):
                gen = clip_engine.subtitulos_ia(
                    fuente, os.path.dirname(cand))
                if gen:
                    return gen, anim
        except Exception:
            pass
        return None, anim

    # ---------- Crear el clip desde el punto visto ----------
    def _crear_clip_sync(self):
        """Crea el clip desde el punto actual (síncrono; lo usa
        el hilo del botón y las pruebas). Devuelve la ruta."""
        est = self.est
        salida = os.path.join(self.app._carpeta_clips(), self.modo)
        if self.es_vivo:
            return clip_engine.clip_desde_buffer(
                self.buffer_dir, self.posicion_buffer,
                clip_seconds=est["duracion"], out_dir=salida,
                # 1.22 (punto A): del en vivo, siempre
                # vertical (para redes).
                vertical=True,
                watermark_image=est["marca"],
                watermark_frac=est.get("marca_frac", 0.20),
                calidad=est["calidad"],
                patrocinio=patrocinio_activo_para_clips(),
                encuadre=est.get("encuadre", "zoom"))
        subs, anim = self._subs_del_modo()
        return clip_engine.make_clip_desde(
            self.fuente, salida, max(0.0, self.reloj - 15),
            clip_seconds=est["duracion"],
            vertical=est["formato"] == "vertical",
            watermark_image=est["marca"],
            watermark_frac=est.get("marca_frac", 0.20),
            calidad=est["calidad"],
            patrocinio=patrocinio_activo_para_clips(),
            subtitle_file=subs, animacion_sub=anim,
            encuadre=est.get("encuadre", "zoom"))

    def _clip_ultimos_sync(self, minutos):
        """El botón por número (1.26): mira `minutos` minutos
        para atrás dentro del material bajado y saca el clip
        de la duración ELEGIDA en el modo (los segundos del
        selector), con la IA eligiendo el mejor sitio de
        ese tramo (personas, movimiento, energía) — no el
        centro a ciegas ni todo el tramo. Si el buffer aún
        no acumuló tanto, trabaja con lo que haya. Devuelve
        (ruta, segundos_de_ventana_que_habia)."""
        info = clip_engine.info_buffer_en_vivo(self.buffer_dir)
        total = info["total"]
        if total <= 0:
            raise RuntimeError(
                "Todavía no hay nada del en vivo en el buffer: "
                "espera unos segundos y prueba de nuevo.")
        est = self.est
        salida = os.path.join(self.app._carpeta_clips(), self.modo)
        ventana = min(float(minutos) * 60, total)
        duracion = max(5, int(est.get("duracion", 30)))
        if ventana > duracion:
            mejor = clip_engine.mejor_posicion_buffer(
                self.buffer_dir, ventana, duracion)
            posicion = (total - ventana) + mejor
        else:
            posicion = total
            duracion = max(5, int(min(duracion, ventana)))
        ruta = clip_engine.clip_desde_buffer(
            self.buffer_dir, posicion, clip_seconds=duracion,
            # 1.22 (puntos A e I): el clip de «jalar pa'
            # atrás» sale VERTICAL siempre.
            out_dir=salida, vertical=True,
            watermark_image=est["marca"],
            watermark_frac=est.get("marca_frac", 0.20),
            calidad=est["calidad"],
            patrocinio=patrocinio_activo_para_clips(),
            encuadre=est.get("encuadre", "zoom"))
        return ruta, ventana

    def _crear_clip_ultimos(self, minutos):
        """Botones 'Clip último(s) N min' del visor en vivo: el
        clip se procesa en su hilo, en la carpeta del modo, SIN
        detener el monitor ni la visualización."""
        if self._hilo_clip is not None and self._hilo_clip.is_alive():
            # 1.22 (punto I): el botón RESPONDE: antes este
            # regreso era en silencio y parecía que el botón
            # no servía.
            self.lbl_estado.config(
                text="Ya se está creando un clip; espera a "
                     "que termine y vuelve a darle.")
            return
        puede, info = puede_crear_video_hoy(self.app.config_datos)
        if not puede:
            self.lbl_estado.config(
                text="Llegaste al límite de hoy: la versión "
                     "gratis deja crear hasta "
                     f"{info['limite']} videos por día. Vuelve "
                     "mañana o activa tu licencia.")
            return
        for b in self.btns_clip_ult:
            b.config(state="disabled")

        def trabajo():
            try:
                ruta, reales = self._clip_ultimos_sync(minutos)
            except Exception as e:
                if not self.cerrado:
                    self._cola_ui.put((
                        "aviso_clip",
                        f"No se pudo crear el clip: "
                        f"{error_amable(e)}", "ult"))
                return
            registrar_evento("clip_creado", ruta)
            avisar_clip_listo(ruta, self.modo)
            registrar_video_creado_hoy()
            # 1.22 (punto D): el clip aparece AL MOMENTO en
            # la galería del modo, con su miniatura y su
            # botón Ver, sin ir a buscarlo a la carpeta.
            try:
                self.app._registrar_resultados_modo(
                    self.modo, [ruta], anexar=True)
            except Exception:
                pass
            self.app._set_resultado_modo(
                self.modo,
                f"Clip de los últimos {minutos} min creado "
                f"desde el visor:\n{ruta}")
            if reales < minutos * 60 - 1:
                aviso = (f"✅ Clip creado con lo que había "
                         f"({self._fmt(reales)} de en vivo; "
                         f"todavía no van {minutos} min): "
                         + os.path.basename(ruta))
            else:
                aviso = (f"✅ Clip de los últimos {minutos} min "
                         f"creado: " + os.path.basename(ruta))
            if not self.cerrado:
                self._cola_ui.put(("aviso_clip", aviso, "ult"))

        self._hilo_clip = threading.Thread(target=trabajo,
                                           daemon=True)
        self._hilo_clip.start()

    def _crear_clip(self):
        if self._hilo_clip is not None and self._hilo_clip.is_alive():
            # 1.22 (punto I): el botón RESPONDE: antes este
            # regreso era en silencio y parecía que el botón
            # no servía.
            self.lbl_estado.config(
                text="Ya se está creando un clip; espera a "
                     "que termine y vuelve a darle.")
            return
        puede, info = puede_crear_video_hoy(self.app.config_datos)
        if not puede:
            self.lbl_estado.config(
                text="Llegaste al límite de hoy: la versión "
                     "gratis deja crear hasta "
                     f"{info['limite']} videos por día. Vuelve "
                     "mañana o activa tu licencia.")
            return
        self.btn_clip.config(state="disabled")

        def trabajo():
            try:
                ruta = self._crear_clip_sync()
            except Exception as e:
                if not self.cerrado:
                    self._cola_ui.put((
                        "aviso_clip",
                        f"No se pudo crear el clip: "
                        f"{error_amable(e)}", "clip"))
                return
            registrar_evento("clip_creado", ruta)
            avisar_clip_listo(ruta, self.modo)
            registrar_video_creado_hoy()
            # 1.22 (punto D): el clip aparece AL MOMENTO en
            # la galería del modo, con su miniatura y su
            # botón Ver, sin ir a buscarlo a la carpeta.
            try:
                self.app._registrar_resultados_modo(
                    self.modo, [ruta], anexar=True)
            except Exception:
                pass
            self.app._set_resultado_modo(
                self.modo,
                "Clip creado desde el visor:\n" + ruta)
            if not self.cerrado:
                self._cola_ui.put((
                    "aviso_clip",
                    "✅ Clip creado desde aquí: "
                    + os.path.basename(ruta), "clip"))

        self._hilo_clip = threading.Thread(target=trabajo,
                                           daemon=True)
        self._hilo_clip.start()

    # ---------- Marcar tramo y crear el clip marcado ----------
    def _posicion_actual(self):
        """El punto que se está viendo, en la línea de tiempo
        que usan los clips: segundos del video (archivo) o
        posición dentro del buffer (en vivo)."""
        return self.posicion_buffer if self.es_vivo else self.reloj

    def _pintar_marcas(self):
        i = ("—" if self.marca_inicio is None
             else self._fmt(self.marca_inicio))
        f = "—" if self.marca_fin is None else self._fmt(self.marca_fin)
        self.lbl_marcas.config(
            text=f"🚩 Inicio: {i} · 🏁 Fin: {f}")

    def _marcar_inicio(self):
        if not self.es_vivo and not self.fuente:
            self.lbl_estado.config(
                text="Todavía no hay video para marcar: espera "
                     "a que se vea algo y marca ahí.")
            return
        self.marca_inicio = self._posicion_actual()
        if self.marca_fin is not None \
                and self.marca_fin <= self.marca_inicio:
            self.marca_fin = None
        self._pintar_marcas()
        self.lbl_estado.config(
            text=f"🚩 Inicio marcado en "
                 f"{self._fmt(self.marca_inicio)}. Si quieres, "
                 f"sigue viendo y marca el fin; si no, crea el "
                 f"clip con lo marcado y dura lo configurado.")

    def _marcar_fin(self):
        if not self.es_vivo and not self.fuente:
            self.lbl_estado.config(
                text="Todavía no hay video para marcar: espera "
                     "a que se vea algo y marca ahí.")
            return
        fin = self._posicion_actual()
        if self.marca_inicio is not None and fin <= self.marca_inicio:
            self.lbl_estado.config(
                text="El fin tiene que ser DESPUÉS del inicio: "
                     "deja correr el video un poco más y marca "
                     "el fin otra vez.")
            return
        self.marca_fin = fin
        self._pintar_marcas()
        self.lbl_estado.config(
            text=f"🏁 Fin marcado en {self._fmt(fin)}. Dale a "
                 f"«Crear clip con lo marcado» y sale el clip "
                 f"exacto de inicio a fin.")

    def _clip_marcado_sync(self):
        """Crea el clip del tramo marcado (síncrono; lo usa el
        hilo del botón y las pruebas). Con inicio y fin: el clip
        dura fin − inicio. Solo con inicio: dura lo configurado
        en el modo desde ahí. El acabado es el del modo (formato,
        marca, patrocinio); en Caricatura/Fruti Novela el tramo se
        convierte con el estilo del modo."""
        est = self.est
        salida = os.path.join(self.app._carpeta_clips(), self.modo)
        inicio = self.marca_inicio
        if inicio is None:
            raise RuntimeError(
                "Primero marca el inicio con «🚩 Marcar inicio» "
                "mientras ves el video.")
        if self.marca_fin is not None and self.marca_fin > inicio:
            duracion = max(1, int(round(self.marca_fin - inicio)))
        else:
            duracion = max(1, int(est["duracion"]))
        comun = dict(
            # 1.22 (punto A): si es del en vivo, vertical
            # siempre; si es de un archivo, el formato del modo.
            vertical=True if self.es_vivo
            else est["formato"] == "vertical",
            watermark_image=est["marca"],
            watermark_frac=est.get("marca_frac", 0.20),
            calidad=est["calidad"],
            patrocinio=patrocinio_activo_para_clips())
        if self.es_vivo:
            return clip_engine.clip_desde_buffer(
                self.buffer_dir, inicio, clip_seconds=duracion,
                out_dir=salida, **comun)
        if self.modo in ("caricatura", "fotonovela"):
            # El motor de estilo convierte videos completos: se
            # recorta el tramo marcado SIN acabado y se le aplica
            # el estilo del modo solo a ese tramo.
            tramo = clip_engine.make_clip_desde(
                self.fuente, salida, inicio,
                clip_seconds=duracion,
                vertical=comun["vertical"], watermark_image=None,
                calidad=comun["calidad"], patrocinio=None,
                nombre="_marcado_tramo")
            # El texto en pantalla también va en el tramo con
            # estilo: el .srt del modo se desplaza al inicio del
            # tramo (el tramo empieza en 0).
            subs, anim = self._subs_del_modo()
            subs_tramo = None
            if subs:
                candidato = os.path.join(salida, "_subs_tramo.srt")
                subs_tramo = clip_engine._srt_desplazado(
                    subs, candidato, inicio)
            try:
                return clip_engine.make_styled_video(
                    tramo, salida, estilo=self.modo,
                    vertical=comun["vertical"],
                    calidad=comun["calidad"],
                    watermark_image=est["marca"],
                    watermark_frac=comun["watermark_frac"],
                    subtitle_file=subs_tramo, animacion_sub=anim)
            finally:
                for _r in (tramo, subs_tramo):
                    if _r:
                        try:
                            os.remove(_r)
                        except OSError:
                            pass
        subs, anim = self._subs_del_modo()
        return clip_engine.make_clip_desde(
            self.fuente, salida, inicio, clip_seconds=duracion,
            subtitle_file=subs, animacion_sub=anim, **comun)

    def _crear_clip_marcado(self):
        if self._hilo_clip is not None and self._hilo_clip.is_alive():
            # 1.22 (punto I): el botón RESPONDE: antes este
            # regreso era en silencio y parecía que el botón
            # no servía.
            self.lbl_estado.config(
                text="Ya se está creando un clip; espera a "
                     "que termine y vuelve a darle.")
            return
        if self.marca_inicio is None:
            self.lbl_estado.config(
                text="Primero marca el inicio con «🚩 Marcar "
                     "inicio» mientras ves el video.")
            return
        puede, info = puede_crear_video_hoy(self.app.config_datos)
        if not puede:
            self.lbl_estado.config(
                text="Llegaste al límite de hoy: la versión "
                     "gratis deja crear hasta "
                     f"{info['limite']} videos por día. Vuelve "
                     "mañana o activa tu licencia.")
            return
        self.btn_clip_marcado.config(state="disabled")

        def trabajo():
            try:
                ruta = self._clip_marcado_sync()
            except Exception as e:
                if not self.cerrado:
                    self._cola_ui.put((
                        "aviso_clip",
                        f"No se pudo crear el clip marcado: "
                        f"{error_amable(e)}", "marcado"))
                return
            registrar_evento("clip_creado", ruta)
            avisar_clip_listo(ruta, self.modo)
            registrar_video_creado_hoy()
            # 1.22 (punto D): el clip aparece AL MOMENTO en
            # la galería del modo, con su miniatura y su
            # botón Ver, sin ir a buscarlo a la carpeta.
            try:
                self.app._registrar_resultados_modo(
                    self.modo, [ruta], anexar=True)
            except Exception:
                pass
            self.app._set_resultado_modo(
                self.modo,
                "Clip creado con el tramo marcado del visor:\n"
                + ruta)
            if not self.cerrado:
                self._cola_ui.put((
                    "aviso_clip",
                    "✅ Clip con lo marcado creado: "
                    + os.path.basename(ruta), "marcado"))

        self._hilo_clip = threading.Thread(target=trabajo,
                                           daemon=True)
        self._hilo_clip.start()

    def cerrar(self):
        """Cierra el visor. NO detiene el monitor del en vivo:
        el en vivo sigue mirando y sacando clips por su cuenta."""
        self.cerrado = True
        # 1.26: la ventana Chromium se cierra con el visor.
        if getattr(self, "_web_proc", None) is not None:
            try:
                self._web_proc.terminate()
            except Exception:
                pass
            self._web_proc = None
        if getattr(self, "_web_vid", None):
            try:
                import visor_web
                visor_web.desregistrar_visor(self._web_vid)
            except Exception:
                pass
        self._web_activo = False
        self._audio_parar()
        try:
            os.remove(self._audio_wav)
        except Exception:
            pass
        self._detener_pipeline()
        if self._tick_id is not None:
            try:
                self.win.after_cancel(self._tick_id)
            except Exception:
                pass
            self._tick_id = None
        if self.est.get("visor") is self:
            self.est["visor"] = None
        try:
            self.win.destroy()
        except Exception:
            pass


# Arrastrar y soltar (1.27): el dueño coge un video de
# su carpeta y lo suelta encima del programa. Con
# tkinterdnd2 presente, la ventana raíz es la suya (una
# Tk con el paquete TkDND cargado); sin él, el programa
# abre igual con la Tk normal y el soltado simplemente
# no existe — nada se rompe.
try:
    from tkinterdnd2 import TkinterDnD as _TkDnD
    from tkinterdnd2 import DND_FILES as _DND_FILES
    _BASE_APP = _TkDnD.Tk
    _HAY_DND = True
except Exception:
    _BASE_APP = tk.Tk
    _DND_FILES = None
    _HAY_DND = False


def formato_progreso_pedazo(prog):
    """La línea del pedazo para el área de estado del En
    vivo (1.28, pedido del dueño): «Pedazo 3 · 64% ·
    faltan ~35 s · 182 MB de ~285 MB · 1,2 MB/s». Solo
    entran números medidos por el motor: si el total no
    se conoce, van los megas bajados y la velocidad."""
    def _mb(v):
        if v is None:
            return None
        if v >= 10:
            return f"{v:,.0f}".replace(",", " ")
        return f"{v:.1f}".replace(".", ",")

    partes = [f"Pedazo {prog.get('n', 1)}"]
    if prog.get("calidad_txt"):
        # La calidad REAL medida de lo que se está
        # bajando (ej.: «bajando en 1080p»).
        partes.append(f"bajando en {prog['calidad_txt']}")
    partes.append(f"{int(prog.get('porciento', 0))}%")
    eta = prog.get("eta_seg")
    if eta is not None:
        if eta < 90:
            partes.append(f"faltan ~{int(round(eta))} s")
        else:
            partes.append(
                f"faltan ~{int(eta // 60)} min "
                f"{int(eta % 60):02d} s")
    mb = _mb(prog.get("mb_bajados"))
    tot = _mb(prog.get("mb_total_est"))
    vel = prog.get("vel_mbs")
    vel_txt = (f"{vel:.1f}".replace(".", ",")
               if vel is not None else None)
    if mb is not None and tot is not None:
        seg = f"{mb} MB de ~{tot} MB"
        if vel_txt is not None:
            seg += f" · {vel_txt} MB/s"
        partes.append(seg)
    elif mb is not None:
        seg = f"{mb} MB bajados"
        if vel_txt is not None:
            seg += f" · {vel_txt} MB/s"
        partes.append(seg)
    return " · ".join(partes)


class App(_BASE_APP):
    def __init__(self):
        super().__init__()
        # La configuración se lee ANTES de construir la ventana: el tema
        # define los colores de los widgets y la carpeta base manda
        # dónde se guardan descargas y clips.
        self.config_datos = cargar_config_datos()
        aplicar_tema(self.config_datos["tema"])
        self.correo_programa = self.config_datos.get("correo_programa", "")
        self.iniciar_con_windows = self.config_datos["iniciar_con_windows"]
        self.iniciar_minimizado = (self.config_datos["iniciar_minimizado"]
                                   or "--minimizado" in sys.argv)
        self.title("ChipeoClip")
        self.geometry("980x640")
        self.configure(bg=BG)
        self.archivo_local = None
        self.con_subtitulos = False
        self.carpeta_base = (self.config_datos["carpeta"]
                             or carpeta_por_defecto_instalacion())
        # Independencia por modo (1.14): cada modo guarda su link,
        # su progreso, su texto de estado, su hilo y su stop_event.
        # Cambiar de modo guarda el estado del modo que se deja y
        # carga el del modo al que se entra; ningún trabajo se
        # cancela ni se mezcla por cambiar de modo.
        self.modos_estado = {
            "normal": _estado_modo_nuevo(
                "Analizando en vivo · Buscando momentos buenos"),
            "envivo": _estado_modo_nuevo(
                "Modo En vivo: se VE la transmisión sin bajarla "
                "completa y va sacando clips sobre la marcha."),
            "gamer": _estado_modo_nuevo(
                "Modo Gamer: el juego grande y tu cámara en un "
                "cuadrito, sin estirarse."),
            "podcast": _estado_modo_nuevo("Modo Podcast"),
            "caricatura": _estado_modo_nuevo("Modo Caricatura"),
            "fotonovela": _estado_modo_nuevo("Modo Fruti Novela"),
        }
        # Duración del En vivo recordada (1.22): la última
        # que el dueño escribió en su selector de segundos
        # queda guardada en la configuración y el modo En
        # vivo nace con ella (entre 5 y 180 s).
        try:
            _dur_envivo = int(
                self.config_datos.get("duracion_envivo", 30))
        except (TypeError, ValueError):
            _dur_envivo = 30
        self.modos_estado["envivo"]["duracion"] = max(
            5, min(180, _dur_envivo))
        # 1.19: Retransmitir en vivo — estado propio, aparte de
        # los modos de trabajo: la retransmisión corre en su
        # hilo con su propio stop y NO detiene ni estorba los
        # cortes de ese mismo en vivo.
        self._rt_stop = None
        self._rt_hilo = None
        self._rt_activa = False
        self._rt_ui = {}
        # Avisos de todo (1.20): cola de textos para la
        # franja «🔔 Último aviso» del panel. Los hilos de
        # trabajo dejan el texto aquí y el reloj de la vista
        # previa (hilo de la ventana) lo pinta: nada de
        # tocar widgets desde los hilos.
        self._avisos_cola = queue.Queue()
        # Cola general hilo→ventana (1.33): los hilos de
        # trabajo dejan aquí FUNCIONES que deben correr en
        # el hilo de la ventana; las drena _vista_tick.
        # Tkinter no es seguro entre hilos: un after() o un
        # config() desde un hilo de trabajo puede fallar.
        self._ui_cola = queue.Queue()
        # «Limpiar» (1.20): base de la dona de la SESIÓN. En
        # None la dona muestra el conteo real del día, como
        # siempre; al limpiar, se anota cuántos videos iban
        # hoy y la dona de la sesión vuelve a cero y cuenta
        # desde ahí. El registro por huella que pone el
        # límite de la versión gratis NO se toca: ese conteo
        # es la seguridad anti-abuso y ni reinstalando se
        # reinicia (regla del dueño desde la 1.18).
        self._dona_base_sesion = None
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._al_cerrar)
        self._cargar_licencia()
        self._cargar_frutinovela()
        self._cargar_config()
        # 1.18: auto-optimización + registro por huella al abrir.
        self._aplicar_perfil_pc()
        self._registrar_pc_huella()
        self._avisar_vencimiento_proximo()
        # 1.18: actualización automática EN REPOSO (ver
        # _vigilar_reposo): se vigila la actividad del usuario
        # y, si el programa lleva rato abierto sin que nadie
        # haga nada y sin trabajos en curso, se actualiza solo.
        self._ultima_actividad = time.monotonic()
        self._reposo_ya_actualizo = False
        self.bind_all("<KeyPress>", self._marcar_actividad,
                      add="+")
        self.bind_all("<ButtonPress>", self._marcar_actividad,
                      add="+")
        self.after(60000, self._vigilar_reposo)
        if not clip_engine.hay_ffmpeg():
            self.estado.config(
                text="Ojo: no se encontró FFmpeg en esta computadora; "
                     "sin eso no se pueden cortar los videos.")
        threading.Thread(target=self._revisar_actualizacion, daemon=True).start()
        self._refrescar_banner_patrocinios()
        registrar_evento("apertura", f"ChipeoClip {VERSION}")
        if self.iniciar_minimizado:
            # Arrancar minimizado: se espera a que la ventana exista y
            # se baja a la barra de tareas.
            self.after(300, self.iconify)

    def _build_ui(self):
        # ---------- Menu izquierdo (CON SU PROPIO SCROLL, 1.16) --
        # La columna del menú tiene su propia barra de subir y
        # bajar (Canvas + Scrollbar + rueda del ratón sobre la
        # columna): con la ventana pequeña, las opciones de abajo
        # (Clientes, Configuración…) se alcanzan sin maximizar.
        # El panel de Licencia queda FIJO abajo, fuera del scroll.
        # En la foto de referencia del dueño es la columna de la
        # izquierda del dashboard.
        side = tk.Frame(self, bg=PANEL, width=200)
        side.pack(side="left", fill="y")
        # Botón VISIBLE de optimización (1.22, punto M): un
        # toque y el programa se ajusta a ESTA computadora
        # (gráfica, procesador, RAM) y confirma en pantalla
        # qué aplicó. Antes esto vivía escondido en
        # Configuración como «Volver a analizar mi PC».
        self.btn_optimizar = tk.Button(
            side, text="⚡ Optimizar para esta computadora",
            bg=AZUL_OSCURO, fg="white", relief="flat",
            font=("Segoe UI", 9, "bold"), wraplength=180,
            command=self._optimizar_esta_pc)
        self.btn_optimizar.pack(side="bottom", fill="x",
                                padx=10, pady=(0, 2))
        lic = tk.Frame(side, bg=LIC_BG)
        lic.pack(side="bottom", fill="x", padx=10, pady=12)
        tk.Label(lic, text="Licencia", bg=LIC_BG, fg=AZUL,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=10, pady=(8, 2))
        self.lic_estado = tk.Label(lic, text="Sin activar", bg=LIC_BG, fg=SUAVE,
                                   font=("Segoe UI", 10))
        self.lic_estado.pack(anchor="w", padx=10)
        self.lic_vence = tk.Label(lic, text="", bg=LIC_BG, fg=SUAVE,
                                  font=("Segoe UI", 9))
        self.lic_vence.pack(anchor="w", padx=10)
        # La clave se VE mientras se escribe o se pega
        # (1.25, punto 5): con los puntitos de antes el
        # dueño no veía si la pegó bien o con un error, y
        # «la licencia no le entraba» sin saber por qué.
        self.clave = tk.Entry(lic, bg=BG, fg=TEXTO, insertbackground=TEXTO,
                              relief="flat")
        self.clave.pack(fill="x", padx=10, pady=(4, 2))
        tk.Button(lic, text="Activar", bg=AZUL_OSCURO, fg="white",
                  relief="flat", command=self._activar).pack(fill="x", padx=10, pady=(0, 4))
        # Comprar licencia (1.22, área de pago): abre el
        # link de pago de PayPal que el DUEÑO configuró
        # (config: link_pago_paypal). Sin link configurado,
        # avisa en español — nunca se inventa un link.
        tk.Button(lic, text="🛒 Comprar licencia", bg=PANEL,
                  fg=TEXTO, relief="flat",
                  command=self._comprar_licencia).pack(
                      fill="x", padx=10, pady=(0, 8))
        self.correo_label = tk.Label(
            lic, text=self._texto_correo_soporte(), bg=LIC_BG, fg=SUAVE,
            font=("Segoe UI", 8), wraplength=170, justify="left")
        self.correo_label.pack(anchor="w", padx=10, pady=(0, 4))
        # Espacio reservado: Telegram y Discord, SIN enlace todavía
        # (orden del dueño: primero hay que crear el apartado y
        # configurar el Discord). Por ahora son solo etiquetas.
        fila_social = tk.Frame(lic, bg=LIC_BG)
        fila_social.pack(anchor="w", padx=10, pady=(0, 8))
        tk.Label(fila_social, text="✈ Telegram", bg=LIC_BG, fg=SUAVE,
                 font=("Segoe UI", 9)).pack(side="left")
        tk.Label(fila_social, text="🎮 Discord", bg=LIC_BG, fg=SUAVE,
                 font=("Segoe UI", 9)).pack(side="left", padx=(10, 0))
        tk.Label(fila_social, text="· Pronto", bg=LIC_BG, fg=SUAVE,
                 font=("Segoe UI", 8)).pack(side="left", padx=(6, 0))
        # Estado de la IA, SIEMPRE visible (1.25, punto 4):
        # el dueño decía «la IA no está funcionando» y el
        # programa no le contestaba nada: la IA se usaba por
        # dentro, en silencio, y si una librería faltaba
        # nadie se enteraba. Ahora la barra lateral dice si
        # la IA está activa (ojos y oídos) o qué pieza falta
        # y por qué. La revisión corre en un hilo (importar
        # las librerías tarda) y el texto lo pinta el reloj
        # principal, como todo lo demás.
        tk.Label(lic, text="Inteligencia artificial",
                 bg=LIC_BG, fg=AZUL, font=("Segoe UI", 10, "bold")
                 ).pack(anchor="w", padx=10, pady=(2, 0))
        self.lbl_ia_estado = tk.Label(
            lic, text="🧠 Revisando la IA…", bg=LIC_BG, fg=SUAVE,
            font=("Segoe UI", 9), wraplength=170, justify="left")
        self.lbl_ia_estado.pack(anchor="w", padx=10, pady=(0, 8))
        self._ia_texto_pendiente = None
        threading.Thread(target=self._ia_revisar_hilo,
                         daemon=True).start()
        # Contenedor con scroll de la columna: ocupa el espacio
        # que queda encima del panel de Licencia.
        cont_menu = tk.Frame(side, bg=PANEL)
        cont_menu.pack(side="top", fill="both", expand=True)
        canvas_menu = tk.Canvas(cont_menu, bg=PANEL,
                                highlightthickness=0, width=182)
        barra_menu = tk.Scrollbar(cont_menu, orient="vertical",
                                  command=canvas_menu.yview,
                                  bg="#16265c", troughcolor=PANEL,
                                  activebackground=AZUL)
        canvas_menu.configure(yscrollcommand=barra_menu.set)
        barra_menu.pack(side="right", fill="y")
        canvas_menu.pack(side="left", fill="both", expand=True)
        menu = tk.Frame(canvas_menu, bg=PANEL)
        ventana_menu = canvas_menu.create_window((0, 0), window=menu,
                                                 anchor="nw")
        menu.bind("<Configure>", lambda e: canvas_menu.configure(
            scrollregion=canvas_menu.bbox("all")))
        canvas_menu.bind("<Configure>", lambda e: canvas_menu.
                         itemconfigure(ventana_menu, width=e.width))
        self._canvas_menu = canvas_menu
        self._frame_menu = menu
        # _side apunta al frame QUE SE DESPLAZA: ahí viven el logo
        # y los botones (también el de Clientes, que se crea con
        # _refrescar_boton_clientes usando self._side).
        self._side = menu
        self._logo_img = self._cargar_logo()
        if self._logo_img is not None:
            tk.Label(menu, image=self._logo_img, bg=PANEL).pack(anchor="w", padx=14, pady=(12, 8))
        self.modo = "normal"
        self.botones_modo = {}
        # Menú agrupado por SECCIONES con título (FLOW 1.17,
        # como el panel de referencia del dueño: CORTAR /
        # HERRAMIENTAS / PUBLICAR / MÁS). Los títulos son solo
        # etiquetas; los botones y sus modos no cambian.
        _MENU_SECCIONES = [
            ("CORTAR", [("Cortar", "normal"), ("En vivo", "envivo"),
                        ("🎮 Gamer", "gamer"),
                        ("🎙 Podcast", "podcast"),
                        ("🎨 Caricatura", "caricatura"),
                        ("📖 Fruti Novela", "fotonovela")]),
            ("HERRAMIENTAS", [("Descargar", "descargar"),
                              ("Mis clips", "misclips"),
                              ("Carátula", "caratula"),
                              ("Subtítulos", "subtitulos"),
                              ("Marca de agua", "marca")]),
            ("PUBLICAR", [("Publicar", "publicar"),
                          ("📡 Retransmitir en vivo", "retransmitir"),
                          ("🤝 Patrocinios", "patrocinios")]),
            ("MÁS", [("🍓 Fruti Novela", "frutinovela"),
                     ("📜 Historial", "historial"),
                     ("🔄 Update", "update"),
                     ("⚙ Configuración", "config")]),
        ]
        self._menu_titulos = []
        for seccion, items in _MENU_SECCIONES:
            lbl_sec = tk.Label(menu, text=seccion, bg=PANEL,
                               fg="#38bdf8",
                               font=("Segoe UI", 9, "bold"))
            lbl_sec.pack(anchor="w", padx=16, pady=(10, 2))
            self._menu_titulos.append(lbl_sec)
            for item, modo in items:
                b = tk.Button(menu, text=item, bg=PANEL, fg=SUAVE,
                              anchor="w",
                              font=("Segoe UI", 11), padx=16, pady=4,
                              relief="flat",
                              activebackground=AZUL,
                              activeforeground="white",
                              command=lambda m=modo:
                              self._cambiar_modo(m))
                b.pack(anchor="w", fill="x")
                self.botones_modo[modo] = b
        # El botón de Clientes va al FINAL del menú (dentro del
        # scroll, justo encima del panel de Licencia) y SOLO
        # existe para el dueño.
        self.boton_clientes = None
        self.boton_panel = None
        self._refrescar_boton_clientes()

        # ---------- Area principal (CON SCROLL, 1.15) ----------
        # Pedido del dueño: el contenido de cada modo (Gamer,
        # Podcast y los demás, que son largos) debe poder
        # recorrerse con una barra de subir y bajar y con la
        # rueda del ratón, para ver lo de abajo con la ventana
        # pequeña, sin tener que maximizar el programa. Todo el
        # área va dentro de un Canvas con su Scrollbar; el frame
        # `main` de siempre es el contenido que se desplaza.
        cont_scroll = tk.Frame(self, bg=BG)
        cont_scroll.pack(side="left", fill="both", expand=True,
                         padx=16, pady=14)
        self._cont_scroll = cont_scroll
        canvas_main = tk.Canvas(cont_scroll, bg=BG,
                                highlightthickness=0)
        barra_scroll = tk.Scrollbar(cont_scroll, orient="vertical",
                                    command=canvas_main.yview)
        canvas_main.configure(yscrollcommand=barra_scroll.set)
        barra_scroll.pack(side="right", fill="y")
        canvas_main.pack(side="left", fill="both", expand=True)
        main = tk.Frame(canvas_main, bg=BG)
        ventana_main = canvas_main.create_window((0, 0), window=main,
                                                 anchor="nw")
        main.bind("<Configure>", lambda e: canvas_main.configure(
            scrollregion=canvas_main.bbox("all")))
        canvas_main.bind("<Configure>", lambda e: canvas_main.
                         itemconfigure(ventana_main, width=e.width))
        self._canvas_main = canvas_main
        self._frame_main = main

        # Registro de áreas con scroll para la rueda (1.29):
        # UN solo manejador global despacha según el widget
        # que esté bajo el ratón (área principal, menú o una
        # ventana registrada, como Patrocinios). Antes, la
        # ventana de Patrocinios hacía bind_all con SU
        # manejador y al cerrarse unbind_all(<MouseWheel>):
        # dejaba la ventana principal SIN rueda para siempre
        # y el dueño no podía bajar hasta el área de clips.
        # Ya nadie hace bind_all/unbind_all por su cuenta.
        canvas_main.configure(yscrollincrement=12)
        canvas_menu.configure(yscrollincrement=12)
        self._rueda_mapa = {}

        def _registrar_rueda(widget, canvas):
            self._rueda_mapa[widget] = canvas

        self._registrar_rueda = _registrar_rueda
        _registrar_rueda(main, canvas_main)
        _registrar_rueda(canvas_main, canvas_main)
        _registrar_rueda(cont_scroll, canvas_main)
        _registrar_rueda(menu, canvas_menu)
        _registrar_rueda(canvas_menu, canvas_menu)
        _registrar_rueda(cont_menu, canvas_menu)

        def _rueda_main(event):
            # La rueda mueve el área que esté bajo el ratón;
            # no le roba la rueda a las ventanas sin scroll
            # registrado (visor, diálogos...).
            try:
                w = self.winfo_containing(event.x_root, event.y_root)
            except Exception:
                w = None
            while w is not None:
                destino = self._rueda_mapa.get(w)
                if destino is not None:
                    delta = getattr(event, "delta", 0)
                    if delta:
                        pasos = -int(delta / 120)
                        if pasos == 0:
                            pasos = -1 if delta > 0 else 1
                        destino.yview_scroll(pasos * 5, "units")
                    elif getattr(event, "num", 0) == 4:
                        destino.yview_scroll(-5, "units")
                    elif getattr(event, "num", 0) == 5:
                        destino.yview_scroll(5, "units")
                    return
                w = getattr(w, "master", None)

        self._rueda_handler = _rueda_main
        self.bind_all("<MouseWheel>", _rueda_main)
        self.bind_all("<Button-4>", _rueda_main)
        self.bind_all("<Button-5>", _rueda_main)

        # Encabezado de patrocinios: franja arriba del área principal.
        # Sin patrocinadores queda vacía (altura cero, no se ve).
        self.banner_patro = tk.Frame(main, bg="#16265c")
        self.banner_patro.pack(fill="x", pady=(0, 8))
        self.banner_patro_label = tk.Label(
            self.banner_patro, text="", bg="#16265c", fg="#d6ecff",
            font=("Segoe UI", 10, "bold"))
        self.banner_patro_label.pack(side="left", padx=10, pady=5)
        self.banner_patro_logos = tk.Frame(self.banner_patro, bg="#16265c")
        self.banner_patro_logos.pack(side="left", pady=3)
        self._patro_imgs = []

        self.banner_update = tk.Frame(main, bg="#3a2f14")
        self.banner_label = tk.Label(self.banner_update,
                                     text="¡Hay una actualización disponible!",
                                     bg="#3a2f14", fg="#ffd76a",
                                     font=("Segoe UI", 11, "bold"))
        self.banner_label.pack(side="left", padx=10, pady=6)
        tk.Button(self.banner_update, text="Actualizar ahora", bg=AZUL, fg=SOBRE_AZUL,
                  relief="flat", font=("Segoe UI", 10, "bold"),
                  command=self._actualizar).pack(side="left", pady=4)

        # ---------- Fila DASHBOARD (1.16, foto de referencia) ----
        # Como en la foto que mandó el dueño: fila de tarjetas de
        # estadísticas arriba y la tarjeta de la DONA "Carga del
        # día" a la DERECHA, visible en la vista principal (la
        # dona existía en la página pero nunca había entrado al
        # programa). Debajo va el panel central de trabajo de
        # siempre (link, opciones, estado, barra y botón grande).
        fila_dash = tk.Frame(main, bg=BG)
        fila_dash.pack(fill="x", pady=(0, 10))
        tarjetas = tk.Frame(fila_dash, bg=BG)
        tarjetas.pack(side="left", fill="both", expand=True)

        def _tarjeta(titulo):
            t = tk.Frame(tarjetas, bg="#12204a")
            t.pack(side="left", fill="both", expand=True, padx=(0, 8))
            tk.Label(t, text=titulo, bg="#12204a", fg="#38bdf8",
                     font=("Segoe UI", 8, "bold")).pack(
                         anchor="w", padx=10, pady=(8, 0))
            v = tk.Label(t, text="—", bg="#12204a", fg=TEXTO,
                         font=("Segoe UI", 16, "bold"))
            v.pack(anchor="w", padx=10, pady=(0, 8))
            return v

        self._card_videos_hoy = _tarjeta("🎬 VIDEOS HOY")
        self._card_envivo = _tarjeta("🔴 EN VIVO · VIENDO")
        self._card_licencia = _tarjeta("🔑 LICENCIA")
        # Tarjeta de la dona, a la derecha como en la foto.
        tarjeta_dona = tk.Frame(fila_dash, bg="#12204a")
        tarjeta_dona.pack(side="right")
        self._tarjeta_dona = tarjeta_dona
        self._tarjetas = tarjetas
        tk.Label(tarjeta_dona, text="📊 Carga del día", bg="#12204a",
                 fg="#38bdf8", font=("Segoe UI", 9, "bold")).pack(
                     anchor="w", padx=10, pady=(8, 0))
        cuerpo_dona = tk.Frame(tarjeta_dona, bg="#12204a")
        cuerpo_dona.pack(padx=6, pady=(0, 4))
        self._canvas_dona = tk.Canvas(cuerpo_dona, width=104,
                                      height=104, bg="#12204a",
                                      highlightthickness=0)
        self._canvas_dona.pack(side="left")
        self._dona_detalle = tk.Label(
            cuerpo_dona, text="", bg="#12204a", fg=SUAVE,
            font=("Segoe UI", 9), justify="left", wraplength=110)
        self._dona_detalle.pack(side="left", anchor="n", pady=6)
        self._dona_color = "#38bdf8"
        self._dona_arco = None
        self._refrescar_panel_dia()

        # Franja de AVISOS (1.20): todo lo que hace el
        # programa se anuncia aquí dentro, en el momento:
        # descargas, clips, trabajos, errores, retransmisión.
        self._lbl_aviso = tk.Label(
            main, text="🔔 Avisos: aquí se anuncia todo lo "
                       "que haga el programa.",
            bg="#12204a", fg=SUAVE, font=("Segoe UI", 10),
            justify="left", wraplength=760)
        self._lbl_aviso.pack(fill="x", pady=(0, 8))

        self._lbl_paso1 = tk.Label(
            main, text="Paso 1 · Pega el link del video o de la transmisión en vivo "
                       "(Kick, TikTok, YouTube) o sube un archivo",
            bg=BG, fg=TEXTO, font=("Segoe UI", 11, "bold"),
            justify="left")
        self._lbl_paso1.pack(anchor="w")
        fila = tk.Frame(main, bg=BG)
        fila.pack(fill="x", pady=8)
        self.link = tk.Entry(fila, bg=PANEL, fg=TEXTO, insertbackground=TEXTO,
                             relief="flat", font=("Segoe UI", 11))
        self.link.pack(side="left", fill="x", expand=True, ipady=6)
        tk.Button(fila, text="Archivo", bg=PANEL, fg=TEXTO, relief="flat",
                  command=self._elegir_archivo).pack(side="left", padx=6, ipady=4)
        tk.Button(fila, text="⬇ Descargar el video completo", bg=PANEL, fg=TEXTO,
                  relief="flat", command=self._descargar_completo).pack(side="left", ipady=4)

        fila2 = tk.Frame(main, bg=BG)
        fila2.pack(fill="x", pady=6)
        # Grupos reapilables (responsivo 1.17): en ventana
        # ancha van en una fila; en ventana pequeña se apilan
        # uno bajo otro para que TODO se vea sin cortes (ver
        # _aplicar_responsive).
        g1 = tk.Frame(fila2, bg=BG)
        g1.pack(side="left")
        tk.Label(g1, text="Duración del clip:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.duracion = tk.IntVar(value=30)
        # Desplegable (1.24): antes eran circulitos 20s/30s/
        # 40s/60s; ahora UNA lista como el «Tamaño» de la
        # marca de agua. El campo de segundos escritos sigue
        # abajo, ligado a la misma variable: si escribe un
        # número, manda ese número.
        _combo_opciones(
            g1, self.duracion,
            [("15s", 15), ("30s", 30), ("60s", 60), ("90s", 90)],
            width=6, font=("Segoe UI", 11),
            formato_libre=lambda v: f"{v}s").pack(side="left", padx=3)
        tk.Label(g1, text="Cantidad:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left", padx=(10, 0))
        self.cantidad = tk.IntVar(value=3)
        tk.Spinbox(g1, from_=1, to=20, textvariable=self.cantidad, width=4,
                   bg=PANEL, fg=TEXTO, relief="flat").pack(side="left")
        # Segundos ESCRIBIBLES (1.22): además de los radios
        # 20/30/40/60, el dueño escribe los segundos que
        # quiera (5 a 180). Es la duración que el En vivo
        # usa para sus cortes (y los demás modos para sus
        # clips); la del En vivo queda guardada en config.
        tk.Label(g1, text="o escribe los segundos:", bg=BG,
                 fg=SUAVE, font=("Segoe UI", 11)).pack(
                     side="left", padx=(10, 0))
        tk.Spinbox(g1, from_=5, to=180,
                   textvariable=self.duracion, width=4,
                   bg=PANEL, fg=TEXTO, relief="flat").pack(
                       side="left")
        # 1.33 (dictado del dueño: «mucho reguero de letras
        # ahí arriba»): Orientación, Calidad, Encuadre y
        # «Así va a quedar» ya NO viven amontonados en la
        # fila principal: van en su propio marco, recogidos
        # bajo el botón «⚙ Opciones avanzadas». Lo esencial
        # (link, duración, cantidad y el botón grande) queda
        # siempre visible; ninguna función se quita.
        self.fila_opciones2 = tk.Frame(main, bg=BG)
        g2 = tk.Frame(self.fila_opciones2, bg=BG)
        g2.pack(side="left")
        tk.Label(g2, text="Orientación:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.formato = tk.StringVar(value="vertical")
        _combo_opciones(
            g2, self.formato,
            [("Vertical · Redes sociales (teléfono)", "vertical"),
             ("Para YouTube (horizontal)", "horizontal")],
            width=34, font=("Segoe UI", 11)).pack(side="left")
        g3 = tk.Frame(self.fila_opciones2, bg=BG)
        g3.pack(side="left", padx=(14, 0))
        tk.Label(g3, text="Calidad:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.calidad = tk.StringVar(value="maxima")
        _combo_opciones(
            g3, self.calidad,
            [("Máxima", "maxima"), ("Alta", "alta"),
             ("Media", "media")],
            width=9, font=("Segoe UI", 11)).pack(side="left", padx=2)
        # Encuadre de los clips VERTICALES (1.26), como en
        # la web: zoom al que habla llenando la pantalla, o
        # el fondo borroso elegante. Preferencia de toda la
        # app, guardada en la configuración.
        g4 = tk.Frame(self.fila_opciones2, bg=BG)
        g4.pack(side="left", padx=(14, 0))
        tk.Label(g4, text="Encuadre:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.encuadre = tk.StringVar(
            value=self.config_datos.get("encuadre", "zoom"))
        if self.encuadre.get() not in _ENCUADRES:
            self.encuadre.set("zoom")
        _combo_opciones(
            g4, self.encuadre,
            [("Zoom al que habla (pantalla completa)", "zoom"),
             ("Fondo borroso elegante", "borroso")],
            width=37, font=("Segoe UI", 11),
            command=lambda _v=None: self._encuadre_cambio()
        ).pack(side="left", padx=2)
        # 1.28: «Así va a quedar» en TODOS los apartados — la
        # previsualización viva de cómo saldrá el clip con las
        # opciones elegidas, como la de Patrocinios.
        g5 = tk.Frame(self.fila_opciones2, bg=BG)
        g5.pack(side="left", padx=(14, 0))
        tk.Button(g5, text="👁 Así va a quedar", bg=AZUL_OSCURO,
                  fg="white", relief="flat",
                  font=("Segoe UI", 11, "bold"),
                  command=self._ver_preview_modo).pack(side="left")
        self._grupos_fila2 = [g1, g2, g3, g4, g5]

        self.fila_gamer = tk.Frame(main, bg=BG)
        tk.Label(self.fila_gamer, text="Modo Gamer · ¿Dónde va la cámara?:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.cam_pos = tk.StringVar(value="arriba")
        _combo_opciones(
            self.fila_gamer, self.cam_pos,
            [("Arriba", "arriba"), ("Abajo", "abajo")],
            width=8, font=("Segoe UI", 11)).pack(side="left", padx=3)
        tk.Button(self.fila_gamer, text="Ver cómo queda", bg=AZUL_OSCURO, fg="white",
                  relief="flat", command=self._ver_preview_gamer).pack(side="left", padx=10)
        self.preview_label = tk.Label(main, bg=BG)

        # Cámara EN EL VIDEO fuente (1.16): en qué esquina está
        # la facecam dentro del video original y de qué tamaño
        # se recorta. "Automática" la busca por el rostro en
        # varios momentos; si no la encuentra, el programa
        # AVISA y usa arriba a la derecha — y aquí mismo se
        # puede elegir la esquina y el tamaño a mano, viendo
        # el recuadro marcado en la previsualización.
        self.fila_gamer2 = tk.Frame(main, bg=BG)
        tk.Label(self.fila_gamer2,
                 text="¿Dónde está la cámara en tu video?:",
                 bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.cam_esquina_txt = tk.StringVar(value="Automática")
        combo_esq = ttk.Combobox(
            self.fila_gamer2, textvariable=self.cam_esquina_txt,
            state="readonly", width=19,
            values=["Automática", "Arriba a la derecha",
                    "Arriba a la izquierda", "Abajo a la derecha",
                    "Abajo a la izquierda"])
        combo_esq.pack(side="left", padx=4)
        tk.Label(self.fila_gamer2, text="Tamaño:", bg=BG,
                 fg=SUAVE, font=("Segoe UI", 11)).pack(side="left")
        self.cam_tam_txt = tk.StringVar(value="Normal")
        combo_tam = ttk.Combobox(
            self.fila_gamer2, textvariable=self.cam_tam_txt,
            state="readonly", width=8,
            values=["Chica", "Normal", "Grande"])
        combo_tam.pack(side="left", padx=4)
        self.cam_info_lbl = tk.Label(
            main, text="", bg=BG, fg="#facc15",
            font=("Segoe UI", 10), wraplength=760, justify="left")

        # Pedazos del En vivo (1.26): el en vivo se baja en
        # pedazos de 5 o 10 minutos; cada pedazo cerrado se
        # VE dentro del programa como un video normal
        # (fluido) y de ese material salen los clips. El
        # retraso es el del pedazo: lo eligió el dueño.
        self.fila_envivo = tk.Frame(main, bg=BG)
        tk.Label(self.fila_envivo,
                 text="El en vivo se baja en pedazos de:",
                 bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.pedazo_min = tk.IntVar(value=10)
        _combo_opciones(
            self.fila_envivo, self.pedazo_min,
            [("5 minutos", 5), ("10 minutos", 10)],
            width=12, font=("Segoe UI", 11),
            formato_libre=lambda v: f"{v} minutos").pack(
                side="left", padx=3)
        tk.Label(self.fila_envivo,
                 text="cada pedazo se ve dentro del programa "
                      "y de ahí salen los clips",
                 bg=BG, fg=SUAVE,
                 font=("Segoe UI", 10)).pack(side="left",
                                              padx=(8, 0))

        self.fila_podcast = tk.Frame(main, bg=BG)
        tk.Label(self.fila_podcast, text="Modo Podcast · Ángulo:", bg=BG,
                 fg=SUAVE, font=("Segoe UI", 11)).pack(side="left")
        self.angulo_podcast = tk.StringVar(
            value=self.config_datos.get("angulo_podcast", "mitad"))
        # Los radios van en su propio grupo: en ventana
        # pequeña se apilan en vertical (responsivo 1.17).
        self._g_podcast = tk.Frame(self.fila_podcast, bg=BG)
        self._g_podcast.pack(side="left")
        # Desplegable (1.24): antes eran 4 circulitos; ahora
        # una lista. La lista queda en _radios_podcast para
        # que el reapilado responsivo la trate como antes.
        self._radios_podcast = []
        _combo_ang = _combo_opciones(
            self._g_podcast, self.angulo_podcast,
            [("Dos personas · mitad y mitad", "mitad"),
             ("Dos personas · una arriba, otra abajo", "duo"),
             ("Grupo · el que habla en un cuadrito", "grupo"),
             ("El que habla grande · grupo en un cuadrito",
              "hablante")],
            width=38, font=("Segoe UI", 11),
            command=self._angulo_cambio)
        _combo_ang.pack(side="left", padx=3)
        self._radios_podcast.append(_combo_ang)
        self._btn_preview_podcast = tk.Button(
            self.fila_podcast, text="Ver cómo queda", bg=AZUL_OSCURO,
            fg="white", relief="flat",
            command=self._ver_preview_podcast)
        self._btn_preview_podcast.pack(side="left", padx=10)

        # Dos personas apiladas (1.17): con el ángulo "duo" el
        # usuario elige qué ZONA del video (la persona de la
        # izquierda o la de la derecha) va ARRIBA en el clip.
        self.fila_podcast2 = tk.Frame(main, bg=BG)
        tk.Label(self.fila_podcast2,
                 text="Una arriba, otra abajo · ¿Quién va arriba?:",
                 bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.duo_arriba = tk.StringVar(value="izquierda")
        _combo_opciones(
            self.fila_podcast2, self.duo_arriba,
            [("La de la izquierda", "izquierda"),
             ("La de la derecha", "derecha")],
            width=17, font=("Segoe UI", 11)).pack(side="left", padx=3)

        # 1.33: la marca de agua y la carpeta de guardado
        # son opciones avanzadas: el marco se crea pero NO
        # se empaqueta aquí; lo muestra _repintar_avanzadas
        # solo cuando el dueño despliega las avanzadas.
        self.fila_marca = tk.Frame(main, bg=BG)
        fila3 = self.fila_marca
        # Dos grupos reapilables (responsivo 1.17).
        g_marca1 = tk.Frame(fila3, bg=BG)
        g_marca1.pack(side="left")
        tk.Label(g_marca1, text="Tu marca de agua (una imagen sin fondo):", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.marca_path = None
        tk.Button(g_marca1, text="Subir mi imagen", bg=PANEL, fg=TEXTO, relief="flat",
                  command=self._elegir_marca).pack(side="left", padx=6, ipady=4)
        self.marca_label = tk.Label(g_marca1, text="Sin imagen todavía", bg=BG, fg=SUAVE,
                                    font=("Segoe UI", 10))
        self.marca_label.pack(side="left")
        g_marca2 = tk.Frame(fila3, bg=BG)
        g_marca2.pack(side="left", padx=(10, 0))
        # Tamaño de la marca (1.15): hasta BIEN pequeña, como
        # pidió el dueño. Se guarda en la configuración.
        tk.Label(g_marca2, text="Tamaño:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.marca_tamano = tk.StringVar(
            value=self.config_datos.get("marca_tamano", "Normal"))
        if self.marca_tamano.get() not in _MARCA_TAMANOS:
            self.marca_tamano.set("Normal")
        combo_marca = ttk.Combobox(
            g_marca2, textvariable=self.marca_tamano, state="readonly",
            width=12, values=list(_MARCA_TAMANOS.keys()))
        combo_marca.pack(side="left", padx=4)
        self._grupos_marca = [g_marca1, g_marca2]
        combo_marca.bind("<<ComboboxSelected>>",
                         lambda e: self._marca_tamano_cambio())

        self.fila_carpeta = tk.Frame(main, bg=BG)
        fila_carpeta = self.fila_carpeta
        tk.Label(fila_carpeta, text="¿Dónde se guarda todo en tu computadora?:", bg=BG,
                 fg=SUAVE, font=("Segoe UI", 11)).pack(side="left")
        tk.Button(fila_carpeta, text="Elegir carpeta", bg=PANEL, fg=TEXTO, relief="flat",
                  command=self._elegir_carpeta).pack(side="left", padx=6, ipady=4)
        self.carpeta_label = tk.Label(fila_carpeta, text="", bg=BG, fg=SUAVE,
                                      font=("Segoe UI", 10))
        self.carpeta_label.pack(side="left")

        # ---- Texto en pantalla por modo (1.16) ----
        # En cada modo de trabajo: interruptor Sí/No para poner
        # lo que se habla en pantalla, y la animación del texto.
        # Cada modo guarda los suyos en su estado.
        self.texto_si = tk.BooleanVar(value=True)
        self.texto_anim = tk.StringVar(value="color")
        self.fila_texto = tk.Frame(main, bg=BG)
        # Dos grupos reapilables (responsivo 1.17).
        g_texto1 = tk.Frame(self.fila_texto, bg=BG)
        g_texto1.pack(side="left")
        tk.Label(g_texto1, text="Texto en pantalla:",
                 bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        tk.Checkbutton(
            g_texto1, text="Poner lo que se habla",
            variable=self.texto_si, bg=BG, fg=TEXTO,
            selectcolor=PANEL, activebackground=BG,
            activeforeground=TEXTO,
            font=("Segoe UI", 11)).pack(side="left", padx=(2, 10))
        g_texto2 = tk.Frame(self.fila_texto, bg=BG)
        g_texto2.pack(side="left")
        tk.Label(g_texto2, text="Animación:", bg=BG,
                 fg=SUAVE, font=("Segoe UI", 11)).pack(side="left")
        _combo_opciones(
            g_texto2, self.texto_anim,
            [("Completo", "completo"),
             ("Cambiando de color", "color"),
             ("Apareciendo", "apareciendo")],
            width=19, font=("Segoe UI", 10)).pack(side="left", padx=2)
        # Letras elegibles (1.22, punto G): fuente, tamaño
        # y color del texto de los clips. Es un ajuste de
        # TODA la app (no por modo) y queda guardado.
        g_texto3 = tk.Frame(self.fila_texto, bg=BG)
        g_texto3.pack(side="left", padx=(14, 0))
        tk.Label(g_texto3, text="Letra:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.texto_fuente = tk.StringVar(
            value=self.config_datos.get("texto_fuente",
                                        "La de siempre"))
        if self.texto_fuente.get() not in _FUENTES_TEXTO:
            self.texto_fuente.set("La de siempre")
        combo_fuente = ttk.Combobox(
            g_texto3, textvariable=self.texto_fuente,
            state="readonly", width=13, values=_FUENTES_TEXTO)
        combo_fuente.pack(side="left", padx=3)
        combo_fuente.bind("<<ComboboxSelected>>",
                          lambda e: self._texto_estilo_cambio())
        self.texto_tamano = tk.StringVar(
            value=self.config_datos.get("texto_tamano",
                                        "Normal"))
        if self.texto_tamano.get() not in _TAMANOS_TEXTO:
            self.texto_tamano.set("Normal")
        combo_tam = ttk.Combobox(
            g_texto3, textvariable=self.texto_tamano,
            state="readonly", width=10,
            values=list(_TAMANOS_TEXTO.keys()))
        combo_tam.pack(side="left", padx=3)
        combo_tam.bind("<<ComboboxSelected>>",
                       lambda e: self._texto_estilo_cambio())
        self.texto_color = tk.StringVar(
            value=self.config_datos.get("texto_color",
                                        "Blanco"))
        if self.texto_color.get() not in _COLORES_TEXTO:
            self.texto_color.set("Blanco")
        combo_color = ttk.Combobox(
            g_texto3, textvariable=self.texto_color,
            state="readonly", width=9,
            values=list(_COLORES_TEXTO.keys()))
        combo_color.pack(side="left", padx=3)
        combo_color.bind("<<ComboboxSelected>>",
                         lambda e: self._texto_estilo_cambio())
        # Resalte del karaoke (1.26): el color de la
        # palabra que está SONANDO, elegible como en la
        # web y guardado como preferencia.
        g_texto4 = tk.Frame(self.fila_texto, bg=BG)
        g_texto4.pack(side="left", padx=(14, 0))
        tk.Label(g_texto4, text="Resalte:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.resalte_color = tk.StringVar(
            value=self.config_datos.get("resalte_color",
                                        "Amarillo"))
        if self.resalte_color.get() not in _COLORES_RESALTE:
            self.resalte_color.set("Amarillo")
        combo_resalte = ttk.Combobox(
            g_texto4, textvariable=self.resalte_color,
            state="readonly", width=13,
            values=list(_COLORES_RESALTE.keys()))
        combo_resalte.pack(side="left", padx=3)
        combo_resalte.bind(
            "<<ComboboxSelected>>",
            lambda e: self._texto_estilo_cambio())
        self._grupos_texto = [g_texto1, g_texto2, g_texto3,
                              g_texto4]
        self.fila_texto.pack_forget()
        # El estilo guardado se aplica al motor desde ya.
        self._texto_estilo_cambio(guardar=False)

        # ---- Opciones avanzadas recogidas (1.33) ----
        # El dueño pidió la parte de arriba SIMPLE: lo
        # esencial siempre visible y lo avanzado recogido
        # bajo este botón, sin quitar ninguna función.
        self._avanzadas_visibles = False
        self.fila_avanzadas = tk.Frame(main, bg=BG)
        self.btn_avanzadas = tk.Button(
            self.fila_avanzadas,
            text="⚙ Opciones avanzadas ▸",
            bg=PANEL, fg=TEXTO, relief="flat",
            font=("Segoe UI", 10),
            command=self._toggle_avanzadas)
        self.btn_avanzadas.pack(side="left", ipadx=8, ipady=2)

        # ---- Controles del En vivo DENTRO de la ventana
        # principal (1.33) ----: los botones por número para
        # sacar el clip de lo que ya pasó y el de detener,
        # sin abrir ningún visor ni ventana aparte. Antes
        # vivían SOLO en la ventana del visor: por eso al
        # darle a ver el en vivo se abría otra ventana.
        self.fila_vivo_btns = tk.Frame(main, bg=BG)
        tk.Label(self.fila_vivo_btns,
                 text="Sacar clip de lo que ya pasó:",
                 bg=BG, fg=SUAVE,
                 font=("Segoe UI", 10)).pack(side="left")
        self._btns_vivo_nums = []
        for _min_vivo in (1, 2, 3, 4, 5, 10, 30):
            _b_vivo = tk.Button(
                self.fila_vivo_btns, text=str(_min_vivo),
                bg=AZUL, fg=SOBRE_AZUL, relief="flat",
                font=("Segoe UI", 12, "bold"),
                command=lambda m=_min_vivo:
                    self._clip_ultimos_en_vivo(m))
            _b_vivo.pack(side="left", padx=(4, 0), ipadx=4)
            self._btns_vivo_nums.append(_b_vivo)
        tk.Label(self.fila_vivo_btns, text="min para atrás",
                 bg=BG, fg=SUAVE,
                 font=("Segoe UI", 9)).pack(side="left",
                                             padx=(6, 0))
        tk.Button(self.fila_vivo_btns,
                  text="⏹ Detener el en vivo",
                  bg=PANEL, fg=TEXTO, relief="flat",
                  font=("Segoe UI", 10),
                  command=self._detener_en_vivo_app).pack(
                      side="left", padx=(14, 0), ipadx=6, ipady=2)

        # ---- Limpiar ESTE apartado (1.33) ----: cada modo
        # lleva su propio botón 🧹 que borra SOLO sus clips
        # y sus descargas (el general vive en Configuración).
        self.fila_limpiar_modo = tk.Frame(main, bg=BG)
        tk.Button(self.fila_limpiar_modo,
                  text="🧹 Limpiar este apartado",
                  bg=PANEL, fg=TEXTO, relief="flat",
                  font=("Segoe UI", 10),
                  command=self._limpiar_apartado_actual).pack(
                      side="left", ipadx=8, ipady=2)
        tk.Label(self.fila_limpiar_modo,
                 text="borra los clips y las descargas de "
                      "este apartado nada más",
                 bg=BG, fg=SUAVE,
                 font=("Segoe UI", 9)).pack(side="left",
                                             padx=(8, 0))

        self.estado = tk.Label(main, text="Analizando en vivo · Buscando momentos buenos",
                               bg=BG, fg=AZUL, font=("Segoe UI", 11, "bold"))
        self.estado.pack(anchor="w", pady=(10, 2))
        self.barra = ttk.Progressbar(main, maximum=100, value=0)
        self.barra.pack(fill="x", pady=4)
        self.porcentaje = tk.Label(main, text="0%", bg=BG, fg=TEXTO,
                                   font=("Segoe UI", 12, "bold"))
        self.porcentaje.pack(anchor="e")

        self.resultado = tk.Label(main, text="", bg=BG, fg=SUAVE,
                                  font=("Segoe UI", 10), justify="left")
        self.resultado.pack(anchor="w", pady=6)

        # Resultados con MINIATURAS (1.16): cada clip creado se
        # muestra con un frame real suyo y su botón «👁 Ver»
        # para verlo moviéndose en el visor, sin salir a buscar
        # archivos. Se repinta por modo (cada modo guarda sus
        # resultados en su estado).
        self.panel_resultados = tk.Frame(main, bg=BG)
        self.panel_resultados.pack(fill="x", pady=(0, 6))
        self._thumbs_refs = []
        # Cola hilo→ventana de las miniaturas (1.25): la
        # drena _vista_tick; ver _cargar_thumb.
        self._thumbs_cola = queue.Queue()

        fila_crear = tk.Frame(main, bg=BG)
        fila_crear.pack(fill="x", pady=10)
        # La etiqueta de este botón CAMBIA según el modo (pedido
        # del dueño, 1.15): ver _ETIQUETA_BOTON_MODO. En En vivo
        # dice VER EN VIVO y abre el visor; en los demás modos
        # crea, con el nombre de lo que ese modo crea.
        self.btn_crear_principal = tk.Button(
            fila_crear, text="CREAR MIS CLIPS", bg=AZUL,
            fg=SOBRE_AZUL, font=("Segoe UI", 14, "bold"),
            relief="flat", command=self._crear)
        self.btn_crear_principal.pack(side="left", fill="x",
                                      expand=True, ipady=8)
        # Botón VER (1.15): abre el visor para VER el video o el en
        # vivo moviéndose DENTRO del programa, saltar para atrás
        # (-30 s, -5 min, -30 min) y crear el clip desde el punto
        # que se está viendo.
        self.btn_ver = tk.Button(fila_crear, text="👁 VER",
                                 bg=AZUL_OSCURO, fg="white",
                                 font=("Segoe UI", 14, "bold"),
                                 relief="flat",
                                 command=self._abrir_visor)
        self.btn_ver.pack(side="left", padx=(8, 0), ipady=8, ipadx=10)
        # Botón CHIQUITO de En vivo (1.16): crear/detener los
        # clips automáticos del monitor sin abrir el visor. Solo
        # se muestra en modo En vivo, donde el botón GRANDE es
        # VER EN VIVO (ver _cambiar_modo). Su comando es _crear,
        # que en En vivo arranca el monitor o lo detiene si ya
        # está corriendo, como siempre.
        self.btn_clips_auto = tk.Button(
            fila_crear, text="🎬 Crear clips automáticos",
            bg=PANEL, fg=TEXTO, font=("Segoe UI", 10),
            relief="flat", command=self._crear)

        # Aviso legal en letras pequeñas al pie del área
        # principal (1.17): discreto, pero siempre presente
        # para quien use el programa.
        tk.Label(main, text=AVISO_LEGAL, bg=BG, fg=SUAVE,
                 font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 0))

        # ---- Vista previa INCRUSTADA en el modo (1.17) ----
        # El dueño tuvo que abrir su video en el navegador
        # APARTE para verlo: el visor en ventana no le basta.
        # Este panel muestra el video FUENTE moviéndose
        # (frames con el mismo motor del visor: extraer_frame_visor
        # para archivos y frame_en_buffer para el en vivo),
        # MIENTRAS el trabajo corre, sin abrir nada.
        # 1.33 (dictado del dueño): el panel vive FUERA del
        # área con scroll, FIJO en la parte de arriba de la
        # ventana principal: al bajar a ver los clips, el
        # video (y el en vivo) NO se mueve ni se tapa. El
        # botón Agrandar abre el visor completo en los modos
        # de video; en En vivo NO abre nada: agranda esta
        # misma vista dentro de la ventana (ver _abrir_visor).
        self.panel_vista = tk.Frame(self._cont_scroll,
                                    bg="#12204a")
        fila_vista = tk.Frame(self.panel_vista, bg="#12204a")
        fila_vista.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(fila_vista, text="👁 Vista previa · tu video aquí",
                 bg="#12204a", fg=TEXTO,
                 font=("Segoe UI", 11, "bold")).pack(side="left")
        tk.Button(fila_vista, text="⛶ Agrandar", bg=AZUL,
                  fg=SOBRE_AZUL, relief="flat",
                  font=("Segoe UI", 10, "bold"),
                  command=self._abrir_visor).pack(
                      side="right", ipadx=8, ipady=2)
        self._vista_lbl = tk.Label(
            self.panel_vista, bg="#0a1230", fg=SUAVE,
            text="Aquí se verá tu video cuando elijas un "
                 "archivo o pegues un link.\n"
                 "Se ve aquí mismo, mientras el programa trabaja.",
            font=("Segoe UI", 10), justify="center")
        self._vista_lbl.pack(fill="x", padx=10, pady=(0, 10))
        self.panel_vista.pack(fill="x", pady=(0, 6),
                              before=self._canvas_main)
        self._vista = {
            "clave": None, "fuente": None, "es_vivo": False,
            "buffer_dir": None, "reloj": 0.0, "duracion": 0.0,
            "ultimo": None, "extrayendo": False, "foto": None,
            "png": os.path.join(self.carpeta_base, "_vista.png"),
            # Canal de frames de la vista previa (1.25,
            # punto 3): ver _vista_pipe_iniciar.
            "pipe_dir": None, "pipe_proc": None,
            "pipe_idx": -1, "pipe_fps": 15, "pipe_clave": None,
        }
        # Cola hilo→pantalla de la vista previa (1.20): el
        # hilo que extrae el frame NO llama self.after (eso
        # se bloqueaba igual que en el visor y la previa se
        # quedaba en «Cargando…»); deja el resultado aquí y
        # _vista_tick lo pinta en el hilo de la ventana.
        self._vista_cola = queue.Queue()
        self._vista_ancho = 480
        self.after(300, self._vista_tick)

        # Responsivo (1.17): al achicar la ventana, TODO se
        # reapila y se ajusta para verse completo sin
        # pantalla entera (ver _aplicar_responsive).
        self.minsize(660, 400)
        self._tier_resp = None
        self._resp_job = None
        self.bind("<Configure>", self._al_redimensionar)

        # Fruti Novela INTEGRADA (1.24, punto F): el panel
        # vive en el área principal desde el arranque
        # (escondido hasta que se entra a su modo).
        self._main = main
        self._fruti_visible = False
        self._fruti_esclavos = []
        self._fruti_modo_previo = "normal"
        self._construir_panel_fruti()

        # 1.33: el apartado inicial (Cortar) también nace
        # con el botón de opciones avanzadas (recogidas) y
        # su 🧹 Limpiar, sin esperar al primer clic del
        # menú — el arranque no pasa por _cambiar_modo.
        self._repintar_avanzadas()
        if self.modo in MODOS_TRABAJO:
            self.fila_limpiar_modo.pack(fill="x", pady=(2, 0),
                                        before=self.estado)

    # ---------- Vista previa incrustada: el reproductor ----------
    def _vista_tick(self):
        """Reloj del panel incrustado: avanza el video del
        modo activo y pide el frame que toca. Todo con try:
        este reloj jamás puede tumbar la app."""
        # Primero se pintan los frames que los hilos dejaron
        # en la cola (1.20): este tick corre en el hilo de la
        # ventana, que es el único que puede tocar widgets.
        # 1.22 (punto C): si llegaron varios, se pinta SOLO
        # EL MÁS RECIENTE — pintar los viejos en fila es lo
        # que se veía como frizado/saltos.
        error_vista = None
        llegaron = False
        # 1.31: las miniaturas que no cupieron en el tick
        # anterior esperan aquí; pintarlas TODAS de golpe era
        # un tirón de la ventana cuando salían muchos clips.
        minis = list(getattr(self, "_minis_pendientes", []))
        while True:
            try:
                item = self._vista_cola.get_nowait()
            except queue.Empty:
                break
            except Exception:
                break
            if isinstance(item, tuple) and item \
                    and item[0] == "miniatura":
                minis.append(item)
            else:
                error_vista = item
                llegaron = True
        self._minis_pendientes = minis[3:]
        for _tag, ruta_mini, titulo_mini, link_mini in minis[:3]:
            try:
                self._vista_mostrar_miniatura(
                    ruta_mini, titulo_mini, link_mini)
            except Exception:
                pass
        # Estado de la IA (1.25, punto 4): el hilo de
        # revisión deja el texto y aquí se pinta en la
        # barra lateral, una sola vez por cambio.
        if getattr(self, "_ia_texto_pendiente", None) is not None \
                and getattr(self, "lbl_ia_estado", None) is not None:
            try:
                self.lbl_ia_estado.config(
                    text=self._ia_texto_pendiente)
            except Exception:
                pass
            self._ia_texto_pendiente = None
        # Miniaturas de resultados y de Mis clips (1.25):
        # el hilo extrae el frame y lo deja en la cola; la
        # foto se crea y se pone AQUÍ, en el hilo de la
        # ventana. Antes el hilo llamaba self.after y si eso
        # fallaba la tarjeta se quedaba con «…» para siempre,
        # sin imagen (la misma familia de falla que la 1.20
        # corrigió en la vista previa).
        # 1.31: como mucho 3 miniaturas por tick (cada una
        # decodifica una imagen en ESTE hilo): con una tanda
        # grande de clips, vaciar la cola entera trababa la
        # ventana unos segundos. El resto sale en los ticks
        # siguientes, sin que se note.
        hechas_t = 0
        while hechas_t < 3:
            try:
                lbl_t, png_t, grande_t = \
                    self._thumbs_cola.get_nowait()
            except Exception:
                break
            hechas_t += 1
            try:
                from PIL import Image, ImageTk
                with Image.open(png_t) as im:
                    im = im.convert("RGB")
                    im.thumbnail((360, 540) if grande_t
                                 else (144, 81))
                    foto_t = ImageTk.PhotoImage(im)
                self._thumbs_refs.append(foto_t)
                lbl_t.config(image=foto_t, text="")
            except Exception:
                pass
        if llegaron:
            try:
                self._vista_mostrar(error_vista)
            except Exception:
                pass
        # Y los avisos de eventos (1.20): la franja «🔔
        # Último aviso» muestra el más reciente.
        ultimo_aviso = None
        while True:
            try:
                ultimo_aviso = self._avisos_cola.get_nowait()
            except queue.Empty:
                break
            except Exception:
                break
        if ultimo_aviso is not None and \
                getattr(self, "_lbl_aviso", None) is not None:
            try:
                self._lbl_aviso.config(text=ultimo_aviso)
            except Exception:
                pass
        # Cola general hilo→ventana (1.33): se ejecutan
        # las funciones que los hilos dejaron para la
        # pantalla, ya en el hilo de la ventana.
        _cola_ui = getattr(self, "_ui_cola", None)
        if _cola_ui is not None:
            while True:
                try:
                    _fn_ui = _cola_ui.get_nowait()
                except Exception:
                    break
                try:
                    _fn_ui()
                except Exception:
                    pass
        try:
            if self.panel_vista.winfo_ismapped():
                self._vista_avanzar()
        except Exception:
            pass
        try:
            # 100 ms (1.25, punto 3): el reloj de la ventana
            # también marca el paso de la vista previa; a
            # 200 ms la previa solo podía pintar 5 veces por
            # segundo aunque el canal trajera 15 frames.
            self.after(100, self._vista_tick)
        except Exception:
            pass

    def _vista_avanzar(self):
        v = self._vista
        ahora = time.monotonic()
        dt = 0.0 if v["ultimo"] is None else min(
            1.0, ahora - v["ultimo"])
        v["ultimo"] = ahora
        es_vivo = False
        buffer_dir = None
        fuente = None
        if self.modo == "envivo":
            est = self._estado_modo("envivo")
            hilo = est.get("hilo")
            if hilo is not None and hilo.is_alive():
                es_vivo = True
                buffer_dir = os.path.join(
                    self._carpeta_clips(), "envivo",
                    "_buffer_en_vivo")
        link = None
        if not es_vivo:
            tipo, fte = self._fuente_para_visor(self.modo)
            if tipo == "archivo":
                fuente = fte
            elif tipo == "link":
                link = fte
        if es_vivo:
            clave = ("vivo", buffer_dir)
        elif fuente:
            clave = ("archivo", fuente)
        elif link:
            clave = ("link", link)
        else:
            clave = (None, None)
        if v["clave"] != clave:
            v["clave"] = clave
            v["fuente"] = fuente
            v["es_vivo"] = es_vivo
            v["buffer_dir"] = buffer_dir
            v["reloj"] = 0.0
            v["duracion"] = 0.0
            v["mini_para"] = None
            v["mini_png"] = None
            # La fuente cambió: el canal de frames viejo ya
            # no sirve (el de la fuente nueva arranca abajo).
            self._vista_pipe_detener()
            if fuente:
                try:
                    v["duracion"] = \
                        clip_engine.video_duration_seconds(fuente)
                except Exception:
                    v["duracion"] = 0.0
            if not es_vivo and not fuente and not link:
                self._vista_placeholder(
                    "Aquí se verá tu en vivo cuando empiece."
                    if self.modo == "envivo" else
                    "Aquí se verá tu video cuando elijas un "
                    "archivo o pegues un link.\n"
                    "Se ve aquí mismo, mientras el programa "
                    "trabaja.")
            elif link and not fuente:
                # Previsualización AL PEGAR EL LINK (1.22,
                # auditoría): sin descargar el video, se
                # trae su miniatura y se muestra aquí mismo,
                # en TODOS los modos (en Caricatura no se
                # veía nada hasta bajar el video a mano).
                self._vista_placeholder(
                    "Cargando la vista previa del link…")
                self._vista_pedir_miniatura(link)
        if es_vivo:
            self._vista_pedir_frame()
        elif fuente:
            v["reloj"] += dt
            if v["duracion"] > 0 and v["reloj"] >= v["duracion"]:
                v["reloj"] = 0.0
            # Canal continuo de frames (1.25, punto 3):
            # antes la previa sacaba UN frame por llamada a
            # ffmpeg — entre arrancar el proceso, buscar y
            # decodificar, salían 2-4 imágenes por segundo y
            # el video se veía «pausado, trabado, lento»,
            # como se quejó el dueño en cada prueba. Ahora
            # un solo ffmpeg decodifica el video entero a
            # 15 fps en una carpeta y la previa solo pinta
            # el frame que toca: se ve fluido, como video.
            if v.get("pipe_clave") != clave:
                self._vista_pipe_iniciar(fuente, clave)
            self._vista_pintar_pipe()

    def _vista_pedir_miniatura(self, link):
        """Trae la miniatura del link pegado (sin bajar el
        video) y la deja en la cola para pintarla en el
        hilo de la ventana."""
        v = self._vista
        if v.get("mini_para") == link:
            return
        v["mini_para"] = link
        carpeta = os.path.join(
            self._carpeta_descargas(), self.modo)
        destino = os.path.join(carpeta, "_vista_miniatura.jpg")

        def trabajo():
            ruta = None
            titulo = None
            try:
                info = clip_engine.info_remota(link)
                if info:
                    titulo = info.get("titulo")
                    if info.get("miniatura"):
                        ruta = clip_engine.descargar_miniatura(
                            info["miniatura"], destino)
            except Exception:
                ruta = None
            self._vista_cola.put(
                ("miniatura", ruta, titulo, link))

        threading.Thread(target=trabajo, daemon=True).start()

    def _vista_mostrar_miniatura(self, ruta, titulo, link):
        """Pinta la miniatura del link en la vista previa
        (si el link sigue siendo el de este modo)."""
        v = self._vista
        if v.get("clave") != ("link", link):
            return
        if not ruta or not os.path.isfile(ruta):
            self._vista_placeholder(
                "Ese link no dejó ver su vista previa.\n"
                "Dale a 👁 VER o a «⛶ Agrandar» para verlo "
                "dentro del programa.")
            return
        try:
            from PIL import Image, ImageTk
            with Image.open(ruta) as im:
                img = im.convert("RGB")
            img.thumbnail((self._vista_ancho, 300))
            foto = ImageTk.PhotoImage(img)
            v["foto"] = foto
            v["mini_png"] = ruta
            self._vista_lbl.config(image=foto, text="")
        except Exception:
            self._vista_placeholder(
                "Ese link no dejó ver su vista previa.\n"
                "Dale a 👁 VER o a «⛶ Agrandar» para verlo "
                "dentro del programa.")

    def _vista_placeholder(self, texto):
        try:
            if self._vista_lbl.cget("text") != texto:
                self._vista_lbl.config(image="", text=texto)
                self._vista["foto"] = None
        except Exception:
            pass

    def _vista_pipe_detener(self):
        """Para el canal de frames de la vista previa y
        borra su carpeta (1.25, punto 3)."""
        v = self._vista
        proc = v.get("pipe_proc")
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            v["pipe_proc"] = None
        if v.get("pipe_dir"):
            import shutil
            shutil.rmtree(v["pipe_dir"], ignore_errors=True)
            v["pipe_dir"] = None
        v["pipe_idx"] = -1
        v["pipe_clave"] = None

    def _vista_pipe_iniciar(self, fuente, clave):
        """Arranca el canal continuo de frames de la vista
        previa (1.25, punto 3): UN solo ffmpeg decodifica
        el video a 15 fps como JPG sueltos en una carpeta
        temporal, con la gráfica si la hay. Es el mismo
        sistema del visor grande, que sí se ve fluido."""
        self._vista_pipe_detener()
        v = self._vista
        import tempfile
        try:
            v["pipe_dir"] = tempfile.mkdtemp(
                prefix="chipeo_vista_")
            patron = os.path.join(v["pipe_dir"], "f_%06d.jpg")
            hw = []
            try:
                hw = clip_engine.args_decodificador_gpu()
            except Exception:
                hw = []
            cmd = [clip_engine.FFMPEG, "-y", "-v", "error"] \
                + hw + [
                   "-i", fuente,
                   "-vf", f"fps={v['pipe_fps']},"
                          f"scale={self._vista_ancho}:-2,setsar=1",
                   "-q:v", "5", "-t", "1800", patron]
            v["pipe_proc"] = clip_engine._popen_registrado(
                cmd, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
            v["pipe_clave"] = clave
            v["pipe_idx"] = -1
        except Exception:
            v["pipe_dir"] = None
            v["pipe_proc"] = None

    def _vista_pintar_pipe(self):
        """Pinta en la vista previa el frame del canal que
        toca según el reloj (1.25, punto 3). Si el
        extractor todavía no llega a ese frame, se queda el
        actual y se pinta en el próximo tick."""
        v = self._vista
        if not v.get("pipe_dir"):
            return
        idx = int(v["reloj"] * v["pipe_fps"])
        if idx == v["pipe_idx"]:
            return
        ruta = os.path.join(v["pipe_dir"],
                            f"f_{idx + 1:06d}.jpg")
        if not os.path.isfile(ruta):
            return
        try:
            from PIL import Image, ImageTk
            with Image.open(ruta) as im:
                if im.mode != "RGB":
                    im = im.convert("RGB")
                foto = v.get("foto")
                if foto is not None \
                        and foto.width() == im.width \
                        and foto.height() == im.height:
                    foto.paste(im)
                else:
                    v["foto"] = ImageTk.PhotoImage(im)
            self._vista_lbl.config(image=v["foto"], text="")
            v["pipe_idx"] = idx
        except Exception:
            pass

    def _vista_pedir_frame(self):
        v = self._vista
        if v["extrayendo"]:
            return
        v["extrayendo"] = True
        ancho = self._vista_ancho

        def trabajo():
            error = None
            try:
                if v["es_vivo"]:
                    clip_engine.frame_en_buffer(
                        v["buffer_dir"], 0, v["png"], ancho=ancho)
                else:
                    clip_engine.extraer_frame_visor(
                        v["fuente"], v["reloj"], v["png"],
                        ancho=ancho)
            except Exception as e:
                error = str(e)
            v["extrayendo"] = False
            # 1.20: por la cola, nunca after() desde el hilo.
            self._vista_cola.put(error)

        threading.Thread(target=trabajo, daemon=True).start()

    def _vista_mostrar(self, error=None):
        v = self._vista
        if error:
            if v["foto"] is None:
                self._vista_placeholder(
                    "Conectando con el en vivo…"
                    if v["es_vivo"] else
                    "Cargando la vista previa…")
            return
        try:
            from PIL import Image, ImageTk
            with Image.open(v["png"]) as im:
                img = im.convert("RGB")
            img.thumbnail((self._vista_ancho, 300))
            foto = ImageTk.PhotoImage(img)
            v["foto"] = foto
            self._vista_lbl.config(image=foto, text="")
        except Exception:
            pass

    # ---------- Responsivo: todo se ajusta al tamaño ----------
    def _al_redimensionar(self, event):
        """Al cambiar el tamaño de la VENTANA (solo el evento
        de la raíz), se agenda el reflujo del layout."""
        if event.widget is not self:
            return
        if self._resp_job is not None:
            try:
                self.after_cancel(self._resp_job)
            except Exception:
                pass
        ancho, alto = event.width, event.height
        try:
            self._resp_job = self.after(
                120, lambda: self._aplicar_responsive(ancho))
        except Exception:
            self._resp_job = None

    def _aplicar_responsive(self, ancho):
        """Reflujo REAL del layout en 3 niveles según el
        ancho de la ventana (1.17):
        - normal (>=940): todo en filas, como siempre (el
          tamaño por defecto de la ventana, 980, cae aquí).
        - compacto (780-939): los grupos de opciones se
          apilan en vertical; el menú se angosta un poco.
        - mini (<780): además las tarjetas se apilan sobre
          la dona, el menú se angosta más, las fuentes
          grandes bajan un punto y los textos largos se
          envuelven. El scroll vertical del área principal
          (que ya existía) deja todo alcanzable.
        Solo actúa cuando cambia el nivel."""
        self._resp_job = None
        tier = "normal" if ancho >= 940 else (
            "compacto" if ancho >= 780 else "mini")
        if tier == self._tier_resp:
            return
        self._tier_resp = tier
        apilado = tier != "normal"
        mini = tier == "mini"

        def reapilar(w, normal_opts, apilado_opts):
            try:
                w.pack_forget()
                w.pack(**(apilado_opts if apilado else normal_opts))
            except Exception:
                pass

        APIL = {"side": "top", "anchor": "w", "fill": "x"}
        for i, g in enumerate(self._grupos_fila2):
            reapilar(g,
                     {"side": "left"} if i == 0 else
                     {"side": "left", "padx": (14, 0)}, APIL)
        for i, g in enumerate(self._grupos_marca):
            reapilar(g,
                     {"side": "left"} if i == 0 else
                     {"side": "left", "padx": (10, 0)}, APIL)
        for g in self._grupos_texto:
            reapilar(g, {"side": "left"}, APIL)
        # Podcast: la fila se apila y los radios van en
        # vertical (sus textos son largos).
        hijos_pod = self.fila_podcast.winfo_children()
        for w in hijos_pod:
            reapilar(w, {"side": "left", "padx": 10}
                     if w is self._btn_preview_podcast else
                     {"side": "left"}, APIL)
        for r in self._radios_podcast:
            reapilar(r, {"side": "left", "padx": 3},
                     {"side": "top", "anchor": "w"})
        # Gamer: en mini, sus controles se apilan también.
        for w in self.fila_gamer.winfo_children():
            reapilar(w, {"side": "left"},
                     APIL if mini else {"side": "left"})
        # Dashboard: en mini, la dona baja debajo de las
        # tarjetas; si no, va a la derecha como en la foto.
        reapilar(self._tarjetas,
                 {"side": "left", "fill": "both", "expand": True},
                 {"side": "top", "fill": "x"})
        reapilar(self._tarjeta_dona,
                 {"side": "right"},
                 {"side": "top", "anchor": "w", "pady": (8, 0)})
        if not mini:
            # Al salir de mini hay que reponer tarjetas/dona
            # en su arreglo horizontal aunque no hubiera
            # apilado general (compacto también apila grupos
            # pero NO el dashboard).
            try:
                self._tarjetas.pack_forget()
                self._tarjetas.pack(side="left", fill="both",
                                    expand=True)
                self._tarjeta_dona.pack_forget()
                self._tarjeta_dona.pack(side="right")
            except Exception:
                pass
        # Menú más angosto y vista previa más chica.
        try:
            self._canvas_menu.config(
                width=182 if tier == "normal" else
                (160 if tier == "compacto" else 140))
        except Exception:
            pass
        self._vista_ancho = 480 if tier == "normal" else (
            400 if tier == "compacto" else 320)
        try:
            self._cont_scroll.pack_configure(
                padx=16 if tier == "normal" else
                (12 if tier == "compacto" else 8))
        except Exception:
            pass
        # Fuentes de las tarjetas y envoltura de textos
        # largos según el ancho útil del área principal.
        f_card = ("Segoe UI", 13 if mini else 16, "bold")
        for lbl in (self._card_videos_hoy, self._card_envivo,
                    self._card_licencia):
            try:
                lbl.config(font=f_card)
            except Exception:
                pass
        wrap = 0 if tier == "normal" else max(240, ancho - 300)
        for w in (self.estado, self.resultado, self._lbl_paso1,
                  self.cam_info_lbl):
            try:
                w.config(wraplength=wrap)
            except Exception:
                pass
        try:
            self.carpeta_label.config(
                wraplength=280 if mini else 0)
        except Exception:
            pass
        try:
            self.correo_label.config(
                wraplength=170 if tier == "normal" else
                (140 if tier == "compacto" else 116))
        except Exception:
            pass

    # ---------- Acciones ----------
    def _refrescar_panel_dia(self):
        """Repinta la fila dashboard (1.16): tarjetas de arriba y
        la DONA "Carga del día", con los datos reales del día.

        La dona muestra los videos hechos hoy contra el límite
        diario (versión gratis). Para dueño/licencia paga (sin
        tope) la referencia es abierta: el mayor entre el límite
        configurado y lo que ya lleva hoy, y el detalle lo dice
        ("sin tope"); el centro siempre dice el % y al lado va el
        conteo de hoy. Colores como en la página y en la foto:
        celeste #38bdf8 si va <60%, amarillo #facc15 60–85%,
        rojo #f87171 >85%. Se llama al abrir y cada vez que un
        trabajo termina (progreso 100 / resultado nuevo).

        Corrección 1.17: para dueño/paga (SIN tope) la dona ya
        NO se pinta como un límite: nada de anillo lleno al
        100% en rojo que se lee como alarma. Se pinta un arco
        celeste parcial fijo, en el centro va el NÚMERO de
        videos de hoy (sin %) y debajo "sin tope"."""
        if not hasattr(self, "_canvas_dona"):
            return
        try:
            datos = cargar_config_datos()
        except Exception:
            datos = getattr(self, "config_datos", {}) or {}
        try:
            _, info = puede_crear_video_hoy(datos)
        except Exception:
            info = {"tipo": "free",
                    "limite": _limite_dia_valido(
                        datos.get("limite_videos_dia_free")),
                    "usados": uso_videos_hoy(datos)}
        usados = int(info.get("usados", 0))
        if getattr(self, "_dona_base_sesion", None):
            # Dona de la SESIÓN (1.20, tras «Limpiar»): el
            # conteo que se ve vuelve a cero y cuenta lo de
            # esta sesión. Solo cambia lo que se MUESTRA; el
            # límite de la versión gratis se sigue contando
            # contra el registro por huella, intacto.
            usados = max(0, usados - int(self._dona_base_sesion))
        limite = int(info.get("limite", 3))
        tipo = info.get("tipo", "free")
        if tipo == "free":
            referencia = max(1, limite)
            detalle = f"{usados} de {limite}\nvideos hoy"
            pct = usados / referencia if referencia else 0.0
            pct = min(1.0, max(0.0, pct))
            color = "#f87171" if pct > 0.85 else (
                "#facc15" if pct >= 0.60 else "#38bdf8")
            centro = f"{int(round(pct * 100))}%"
            sub = "de hoy"
        else:
            # SIN TOPE (dueño/paga): arco celeste parcial FIJO
            # (25%), centro = conteo de hoy SIN porcentaje y
            # "sin tope" claro. Nunca se lee como límite (1.17).
            detalle = f"{usados} videos hoy\n· sin tope"
            pct = 0.25
            color = "#38bdf8"
            centro = str(usados)
            sub = "sin tope"
        self._dona_color = color
        c = self._canvas_dona
        c.delete("all")
        caja = (10, 10, 94, 94)
        c.create_arc(caja, start=90, extent=-359.9, style="arc",
                     outline="#1e3468", width=13)
        self._dona_arco = None
        if pct > 0.004:
            self._dona_arco = c.create_arc(
                caja, start=90, extent=-pct * 360, style="arc",
                outline=color, width=13)
        c.create_text(52, 45, text=centro,
                      fill=TEXTO, font=("Segoe UI", 15, "bold"))
        c.create_text(52, 63, text=sub, fill=SUAVE,
                      font=("Segoe UI", 8))
        try:
            self._dona_detalle.config(text=detalle)
            self._card_videos_hoy.config(text=str(usados))
            est_vivo = self._estado_modo("envivo")
            hilo_vivo = est_vivo.get("hilo")
            if hilo_vivo is not None and hilo_vivo.is_alive():
                self._card_envivo.config(
                    text=est_vivo.get("live_tiempo") or "viendo…")
            else:
                self._card_envivo.config(text="—")
            self._card_licencia.config(
                text={"dueno": "Dueño", "paga": "Paga",
                      "free": "Gratis"}.get(tipo, str(tipo)))
        except Exception:
            pass

    def _cargar_logo(self):
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        ruta_png = os.path.join(base, "logo.png")
        ruta_ico = os.path.join(base, "logo.ico")
        try:
            if os.path.isfile(ruta_ico):
                self.iconbitmap(ruta_ico)
        except Exception:
            pass
        try:
            if os.path.isfile(ruta_png):
                img = tk.PhotoImage(file=ruta_png)
                while img.width() > 150:
                    img = img.subsample(2)
                return img
        except Exception:
            pass
        return None

    def _img_menu_activo(self):
        """El degradado del apartado seleccionado (1.26):
        azul intenso #1d4ed8 que entra a verde manzana
        #a3e635 solo en el último tramo (el texto blanco
        se sigue leyendo). Se crea una vez con PIL; si PIL
        no está, None y manda el color plano de siempre."""
        img = getattr(self, "_img_menu", None)
        if img is not None:
            return img
        try:
            from PIL import Image, ImageTk
            ancho, alto = 196, 30
            im = Image.new("RGB", (ancho, alto))
            px = im.load()
            c1 = (0x1D, 0x4E, 0xD8)
            c2 = (0xA3, 0xE6, 0x35)
            for x in range(ancho):
                t = max(0.0, (x / ancho - 0.55) / 0.45)
                r = int(c1[0] + (c2[0] - c1[0]) * t)
                g = int(c1[1] + (c2[1] - c1[1]) * t)
                b_ = int(c1[2] + (c2[2] - c1[2]) * t)
                for y in range(alto):
                    px[x, y] = (r, g, b_)
            self._img_menu = ImageTk.PhotoImage(im)
        except Exception:
            self._img_menu = None
        return self._img_menu

    def _registrar_dnd(self, widget, modo):
        """Registra una ventana como zona de soltar
        (1.27): la principal y los visores aceptan que el
        dueño deje caer un video encima."""
        if not _HAY_DND:
            return
        try:
            widget.drop_target_register(_DND_FILES)
            widget.dnd_bind(
                "<<Drop>>",
                lambda e, m=modo: self._al_soltar_en(e, m))
        except Exception:
            pass

    def _al_soltar_en(self, event, modo):
        """El dueño soltó algo encima del programa: si
        es un archivo de video, se carga en el apartado
        indicado (o en Cortar si ese apartado no carga
        videos) IGUAL que con el botón de archivo, y se
        presenta en el visor."""
        try:
            rutas = self.tk.splitlist(event.data)
        except Exception:
            rutas = []
        for ruta in rutas:
            if ruta and os.path.isfile(ruta):
                self._cargar_video_soltado(ruta, modo)
                break
        return "break"

    def _cargar_video_soltado(self, ruta, modo):
        if modo is None:
            modo = self.modo
        if modo not in ("normal", "podcast", "gamer",
                        "caricatura", "envivo"):
            modo = "normal"
        if modo != self.modo:
            self._cambiar_modo(modo)
        self.archivo_local = ruta
        try:
            self.link.delete(0, "end")
            self.link.insert(0, ruta)
        except Exception:
            pass
        registrar_evento(
            "archivo_soltado",
            f"Video soltado sobre el programa: {ruta} "
            f"(apartado {modo}).")
        # Se presenta en el visor, listo para trabajar.
        self._ver_clip(ruta)

    def _cambiar_modo(self, modo):
        # Seguro de la rueda (1.29): al entrar a cualquier
        # apartado se reafirman las ataduras globales del
        # scroll, para que ninguna ventana pueda dejar al
        # programa sin forma de bajar hasta los clips.
        if getattr(self, "_rueda_handler", None) is not None:
            self.bind_all("<MouseWheel>", self._rueda_handler)
            self.bind_all("<Button-4>", self._rueda_handler)
            self.bind_all("<Button-5>", self._rueda_handler)
        # Arrastrar y soltar (1.27): la ventana principal
        # se registra como zona de soltar la primera vez
        # que se entra a un apartado.
        if _HAY_DND and not getattr(self, "_dnd_listo",
                                    False):
            self._dnd_listo = True
            self._registrar_dnd(self, None)
        # 1.24 (punto F): si el panel de Fruti Novela está
        # ocupando el área principal y se va a OTRO sitio, el
        # área se restaura tal cual estaba antes de seguir.
        if modo != "frutinovela" \
                and getattr(self, "_fruti_visible", False):
            self._salir_fruti()
        if modo == "limpiar":
            self._limpiar_todo()
            return
        if modo == "config":
            self._abrir_config()
            return
        if modo == "marca":
            self._elegir_marca()
            return
        if modo == "subtitulos":
            self.con_subtitulos = not self.con_subtitulos
            # El botón del menú y el interruptor "Texto en
            # pantalla" del modo actual quedan sincronizados
            # (1.16): el que manda en el trabajo es el del modo.
            try:
                self.texto_si.set(self.con_subtitulos)
                self._guardar_estado_modo(self.modo)
            except Exception:
                pass
            b = self.botones_modo["subtitulos"]
            b.config(bg=AZUL if self.con_subtitulos else PANEL,
                     fg=SOBRE_AZUL if self.con_subtitulos else SUAVE)
            self.estado.config(
                text="Subtítulos activados: se buscan los del video y se queman "
                     "en los clips." if self.con_subtitulos else
                     "Subtítulos desactivados.")
            return
        if modo == "publicar":
            self._abrir_publicar()
            return
        if modo == "frutinovela":
            # 1.24 (punto F): Fruti Novela ya NO abre una
            # ventana aparte: se entra a su panel dentro de
            # la ventana principal, como un modo más.
            self._entrar_fruti()
            return
        if modo == "historial":
            self._abrir_historial()
            return
        if modo == "clientes":
            self._abrir_clientes()
            return
        if modo == "panel":
            self._abrir_panel_dueno()
            return
        if modo == "patrocinios":
            self._abrir_patrocinios()
            return
        if modo == "retransmitir":
            self._abrir_retransmitir()
            return
        if modo == "update":
            self.estado.config(text="Buscando actualizaciones…")
            threading.Thread(target=self._revisar_actualizacion,
                             kwargs={"manual": True}, daemon=True).start()
            return
        if modo == "descargar":
            self._descargar_completo()
            return
        if modo == "misclips":
            self._abrir_carpeta_clips()
            return
        if modo == "caratula":
            self._hacer_caratula()
            return
        # Independencia por modo: se guarda el estado del modo que
        # se deja (su link, su progreso, su hilo sigue corriendo) y
        # se carga el estado del modo al que se entra, tal como
        # quedó la última vez que se vio.
        self._guardar_estado_modo(self.modo)
        self.modo = modo
        # 1.26 (punto E): el panel del dueño cuenta los
        # apartados que se abren.
        if modo in MODOS_TRABAJO:
            registrar_evento("apartado_abierto", modo)
        if modo in MODOS_TRABAJO:
            self._aplicar_estado_modo_ui(modo)
        for m, b in self.botones_modo.items():
            if m == "subtitulos":
                # Ese botón refleja si los subtítulos están prendidos;
                # no se apaga visualmente al cambiar de modo.
                b.config(bg=AZUL if self.con_subtitulos else PANEL,
                         fg=SOBRE_AZUL if self.con_subtitulos else SUAVE)
            elif m == modo:
                # 1.26 (punto A): el apartado seleccionado
                # se resalta como en la WEB — degradado de
                # azul intenso a verde manzana, SOLO en el
                # menú (en los clips no va ningún aro).
                img = self._img_menu_activo()
                if img is not None:
                    b.config(image=img, compound="center",
                             bg="#1d4ed8", fg="white")
                else:
                    b.config(bg=AZUL, fg=SOBRE_AZUL)
            else:
                b.config(image="", bg=PANEL, fg=SUAVE)
        if modo == "envivo":
            self.fila_envivo.pack(fill="x", pady=6,
                                  before=self.estado)
            # 1.33: los controles del en vivo (botones por
            # número y Detener) van en la ventana principal,
            # debajo de la vista fija — sin abrir el visor.
            self.fila_vivo_btns.pack(fill="x", pady=(0, 2),
                                     before=self.estado)
        else:
            self.fila_envivo.pack_forget()
            self.fila_vivo_btns.pack_forget()
        if modo == "gamer":
            self.fila_gamer.pack(fill="x", pady=6, before=self.estado)
            self.estado.config(
                text="Modo Gamer: el juego grande y tu cámara en un cuadrito, sin estirarse.")
        else:
            self.fila_gamer.pack_forget()
        if modo == "podcast":
            self.fila_podcast.pack(fill="x", pady=6, before=self.estado)
        else:
            self.fila_podcast.pack_forget()
        # 1.33: lo avanzado (Orientación/Calidad/Encuadre,
        # marca de agua, carpeta, Texto en pantalla y los
        # ajustes finos de Gamer y Podcast) queda recogido
        # bajo «⚙ Opciones avanzadas» — _repintar_avanzadas
        # decide qué se ve según el modo y el despliegue.
        self._repintar_avanzadas()
        # 1.33: cada apartado lleva su propio 🧹 Limpiar.
        if modo in MODOS_TRABAJO:
            self.fila_limpiar_modo.pack(fill="x", pady=(2, 0),
                                        before=self.estado)
        else:
            self.fila_limpiar_modo.pack_forget()
        # La vista previa va en todos los modos de trabajo
        # (1.17) y desde la 1.33 vive FIJA arriba, fuera del
        # scroll: el video se ve en el área del modo, no en
        # otra ventana, y no se mueve al bajar a los clips.
        if modo in MODOS_TRABAJO:
            self.panel_vista.pack(fill="x", pady=(0, 6),
                                  before=self._canvas_main)
        else:
            self.panel_vista.pack_forget()
        if modo not in ("gamer", "podcast"):
            self.preview_label.pack_forget()
        if modo == "envivo":
            self.estado.config(
                text="Modo En vivo: pega el link de la "
                     "transmisión y dale VER EN VIVO. Todo se "
                     "ve aquí mismo: el en vivo queda fijo "
                     "arriba y los clips van saliendo debajo.")
        elif modo == "podcast":
            # La orientación NO se fuerza: manda la que el usuario
            # eligió (Vertical · Redes sociales / Para YouTube
            # (horizontal)) y la calidad elegida vale igual para
            # las dos. Única excepción (1.17): el ángulo "duo"
            # (una arriba, otra abajo) sale siempre en vertical,
            # como lo dictó el dueño.
            if not self.con_subtitulos:
                # Se prenden los subtítulos directamente, sin volver a
                # entrar a _cambiar_modo (eso pisaba el modo y el menú).
                self.con_subtitulos = True
                self.botones_modo["subtitulos"].config(bg=AZUL, fg=SOBRE_AZUL)
            # El texto en pantalla del Podcast nace prendido.
            try:
                self.texto_si.set(True)
            except Exception:
                pass
            self.estado.config(
                text="Modo Podcast: elige el ángulo y la orientación "
                     "(Vertical · Redes sociales o Para YouTube "
                     "(horizontal)); con «una arriba, otra abajo» las "
                     "dos personas salen apiladas en vertical con el "
                     "texto grande en el medio. Busca los subtítulos "
                     "del video para quemarlos en los clips.")
        elif modo == "normal":
            self.estado.config(text="Analizando en vivo · Buscando momentos buenos")
        elif modo in ("caricatura", "fotonovela"):
            self.estado.config(
                text=f"Modo {modo.capitalize()}: pega el link o elige el video y dale "
                     "al botón grande; se convierte el video completo a ese estilo.")
        elif modo not in ("gamer",):
            self.estado.config(
                text="Esa parte se conecta en la siguiente fase. Por ahora usa Cortar, "
                     "En vivo, Gamer, Caricatura o Fruti Novela.")
        # Si este modo ya tenía trabajo o progreso guardado, manda
        # SU texto de estado, no el texto de bienvenida del modo.
        if modo in MODOS_TRABAJO:
            est = self._estado_modo(modo)
            hilo = est.get("hilo")
            if (hilo is not None and hilo.is_alive()) \
                    or est["progreso"] or est["resultado"]:
                if est["estado"]:
                    self.estado.config(text=est["estado"])
            elif _HAY_DND and modo in (
                    "normal", "podcast", "gamer",
                    "caricatura", "envivo"):
                # La zona de soltar se nota (1.27): el
                # estado invita a arrastrar el video.
                _txt_e = self.estado.cget("text")
                if "Suelta el video" not in _txt_e:
                    self.estado.config(
                        text=_txt_e
                        + " · Suelta el video aquí: "
                          "arrástralo desde tu carpeta y "
                          "déjalo caer sobre el programa.")
        # Etiqueta del botón principal según el modo (1.15).
        # 1.33: en En vivo el botón grande es VER EN VIVO y
        # trabaja DENTRO de la ventana principal (arranca el
        # monitor y el en vivo se ve en la vista fija de
        # arriba; NO abre ningún visor ni ventana aparte,
        # como dictó el dueño); en los demás modos crea,
        # como siempre.
        # Jerarquía visual (1.16): en En vivo, VER EN VIVO va EN
        # GRANDE (es EL botón del modo, protagonista) y el de
        # crear clips automáticos va CHIQUITO al lado; el botón
        # 👁 VER sobra ahí y se esconde. En los demás modos
        # todo vuelve a su tamaño normal y el chiquito se
        # esconde.
        if hasattr(self, "btn_crear_principal"):
            self.btn_crear_principal.config(
                text=_ETIQUETA_BOTON_MODO.get(modo, "CREAR MIS CLIPS"),
                command=self._ver_en_vivo if modo == "envivo"
                else self._crear)
            if modo == "envivo":
                self.btn_crear_principal.config(
                    font=("Segoe UI", 18, "bold"))
                self.btn_crear_principal.pack_configure(ipady=16)
                self.btn_ver.pack_forget()
                self.btn_clips_auto.pack(side="left", padx=(8, 0),
                                         ipady=2)
                self._refrescar_btn_clips_auto()
            else:
                self.btn_crear_principal.config(
                    font=("Segoe UI", 14, "bold"))
                self.btn_crear_principal.pack_configure(ipady=8)
                self.btn_clips_auto.pack_forget()
                self.btn_ver.pack(side="left", padx=(8, 0), ipady=8,
                                  ipadx=10)

    def _refrescar_btn_clips_auto(self):
        """El botón chiquito de En vivo dice lo que va a hacer:
        crear los clips automáticos, o detenerlos si el monitor
        de ese modo ya está corriendo."""
        if not hasattr(self, "btn_clips_auto"):
            return
        est = self._estado_modo("envivo")
        hilo = est.get("hilo")
        corriendo = hilo is not None and hilo.is_alive()
        # 1.26: el botón es el INTERRUPTOR de los clips
        # automáticos y lleva el CONTADOR de los que van
        # saliendo, como en la web.
        n_auto = len(est.get("clips_live") or [])
        try:
            if corriendo:
                self.btn_clips_auto.config(
                    text=f"⏹ Detener clips automáticos "
                         f"· {n_auto} creados")
            else:
                self.btn_clips_auto.config(
                    text="🎬 Clips automáticos: crear")
        except Exception:
            pass

    def _abrir_carpeta_clips(self):
        """«Mis clips» (1.22, punto D): los clips se ven
        DENTRO del programa — una ventana con todos los
        clips de todos los modos, cada uno con su
        miniatura, su botón «👁 Ver» (visor interno) y su
        botón «📤 Publicar». Ya no hay que salir a la
        carpeta a buscarlos; la carpeta queda como un
        botón más, al final, por si la quieres abrir."""
        carpeta = self._carpeta_clips()
        os.makedirs(carpeta, exist_ok=True)
        win = tk.Toplevel(self)
        win.title("Mis clips")
        win.configure(bg=BG)
        # 1.25 (resto del punto 8): ventana más grande y
        # tarjetas con la imagen EN GRANDE, como en los
        # resultados, para ver el diseño y elegir.
        win.geometry("780x720")
        tk.Label(win, text="🎬 Mis clips", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 13, "bold")).pack(
                     anchor="w", padx=16, pady=(12, 2))
        tk.Label(win, text="Todos tus clips, aquí mismo: "
                           "velos sin salir del programa o "
                           "publícalos en tu red.",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 10),
                 wraplength=500, justify="left").pack(
                     anchor="w", padx=16)
        en_disco = []
        for modo in MODOS_TRABAJO:
            carpeta_modo = os.path.join(carpeta, modo)
            if not os.path.isdir(carpeta_modo):
                continue
            for n in os.listdir(carpeta_modo):
                if n.startswith("_"):
                    continue
                if os.path.splitext(n)[1].lower() in \
                        clip_engine._EXTS_DESCARGA:
                    en_disco.append(
                        (os.path.join(carpeta_modo, n), modo))
        # 1.26 (punto D): los GUARDADOS mandan — el
        # registro con el tope de la licencia (usuario/
        # free 10, administrador 50, dueño 100) y 30 días,
        # como en la web. Los clips del disco que no estén
        # en el registro entran con su fecha de archivo.
        import datetime as _dt_mc
        fichas = cargar_mis_clips()
        conocidas = {os.path.abspath(e["ruta"])
                     for e in fichas}
        for ruta_d, modo_d in en_disco:
            if os.path.abspath(ruta_d) not in conocidas:
                fichas.append({
                    "ruta": ruta_d,
                    "fecha": _dt_mc.datetime.fromtimestamp(
                        os.path.getmtime(ruta_d)).isoformat(
                            timespec="seconds"),
                    "modo": modo_d, "motivo": ""})
        fichas.sort(key=lambda e: e["fecha"], reverse=True)
        tope_mc = tope_mis_clips()
        fichas = fichas[:tope_mc]
        _guardar_mis_clips(fichas)
        tk.Label(
            win,
            text=f"Guardados: {len(fichas)} de {tope_mc} "
                 f"según tu licencia · se quedan "
                 f"{DIAS_MIS_CLIPS} días",
            bg=BG, fg="#a3e635",
            font=("Segoe UI", 10, "bold")).pack(
                anchor="w", padx=16, pady=(0, 2))
        # 1.30: el área de tarjetas va en un marco con
        # SCROLL (barra + rueda del ratón): antes las
        # tarjetas se amontonaban sin barra y las de abajo
        # quedaban inalcanzables («no puedo bajar a ver el
        # resto»). El pie queda fijo abajo y el contador
        # fijo arriba (este bloque va tras el contador).
        pie = tk.Frame(win, bg=BG)
        pie.pack(side="bottom", fill="x", padx=16,
                 pady=(0, 12))
        cont_mc = tk.Frame(win, bg=BG)
        cont_mc.pack(side="top", fill="both", expand=True,
                     padx=12, pady=8)
        canvas_mc = tk.Canvas(cont_mc, bg=BG,
                              highlightthickness=0,
                              yscrollincrement=12)
        barra_mc = tk.Scrollbar(cont_mc, orient="vertical",
                                command=canvas_mc.yview)
        canvas_mc.configure(yscrollcommand=barra_mc.set)
        barra_mc.pack(side="right", fill="y")
        canvas_mc.pack(side="left", fill="both", expand=True)
        marco = tk.Frame(canvas_mc, bg=BG)
        vent_mc = canvas_mc.create_window(
            (0, 0), window=marco, anchor="nw")
        marco.bind("<Configure>", lambda e: canvas_mc.
                   configure(scrollregion=canvas_mc.
                             bbox("all")))
        _tarjetas_mc = []

        def _ajuste_mc(e=None):
            canvas_mc.itemconfigure(
                vent_mc, width=canvas_mc.winfo_width())
            # La tarjeta manda la previa, no el vacío: su
            # ancho es el de la previa y un poco más, con
            # tope de 560 y centrada — vía el relleno
            # lateral, que Tk sí respeta siempre (1.30).
            pad_t = max(
                0, (canvas_mc.winfo_width() - 560) // 2)
            for t_mc in _tarjetas_mc:
                t_mc.pack_configure(padx=pad_t)

        canvas_mc.bind("<Configure>", _ajuste_mc)
        self._registrar_rueda(marco, canvas_mc)
        self._registrar_rueda(canvas_mc, canvas_mc)
        win.bind("<Destroy>", lambda e: (
            self._rueda_mapa.pop(marco, None),
            self._rueda_mapa.pop(canvas_mc, None)),
            add="+")
        todos = [(e["ruta"], e["modo"], e.get("motivo", ""),
                  e.get("fecha", "")) for e in fichas]
        if not todos:
            tk.Label(marco, text="Todavía no hay clips. "
                                 "Crea el primero en un modo "
                                 "y aparece aquí al momento.",
                     bg=BG, fg=SUAVE, font=("Segoe UI", 10),
                     wraplength=480, justify="left").pack(
                         anchor="w", pady=8)
        for ruta, modo, motivo_e, fecha_e in todos:
            # Tarjeta GRANDE (1.25, resto del punto 8), igual
            # que en los resultados del modo.
            fila = tk.Frame(marco, bg="#12204a")
            fila.pack(fill="x", pady=6)
            _tarjetas_mc.append(fila)
            lbl = tk.Label(fila, text="…", bg="#12204a",
                           fg=SUAVE)
            lbl.pack(pady=(10, 4))
            tk.Label(fila, text="🎬 " + os.path.basename(ruta)
                     + f"  ·  {modo}",
                     bg="#12204a", fg=TEXTO,
                     font=("Segoe UI", 11, "bold")).pack(pady=2)
            if motivo_e:
                tk.Label(fila, text=motivo_e,
                         bg="#12204a", fg="#a3e635",
                         font=("Segoe UI", 10, "bold")).pack(
                             pady=(0, 2))
            if fecha_e:
                tk.Label(fila, text=fecha_e[:16].replace(
                    "T", "  "), bg="#12204a", fg=SUAVE,
                    font=("Segoe UI", 9)).pack(pady=(0, 2))
            botones = tk.Frame(fila, bg="#12204a")
            botones.pack(pady=(2, 10))
            tk.Button(botones, text="👁 Ver", bg=AZUL,
                      fg=SOBRE_AZUL, relief="flat",
                      font=("Segoe UI", 11, "bold"),
                      command=lambda r=ruta: self._ver_clip(r)
                      ).pack(side="left", padx=6, ipadx=10,
                             ipady=3)
            tk.Button(botones, text="📤 Publicar", bg=PANEL,
                      fg=TEXTO, relief="flat",
                      font=("Segoe UI", 11),
                      command=lambda r=ruta:
                          self._abrir_publicar(r)
                      ).pack(side="left", padx=6, ipadx=10,
                             ipady=3)
            self._cargar_thumb(ruta, lbl, grande=True)

        def _abrir_carpeta_windows():
            try:
                os.startfile(carpeta)  # Windows
            except Exception:
                messagebox.showinfo(
                    "Mis clips",
                    f"Tus clips están en:\n{carpeta}")
        tk.Button(pie, text="📂 Abrir la carpeta en Windows",
                  bg=PANEL, fg=TEXTO, relief="flat",
                  font=("Segoe UI", 10),
                  command=_abrir_carpeta_windows).pack(
                      side="left", ipadx=8, ipady=3)
        # 1.33: Mis clips lleva su propio 🧹 — borra todos
        # los clips guardados y la ventana se reabre limpia.
        tk.Button(pie, text="🧹 Limpiar",
                  bg=PANEL, fg=TEXTO, relief="flat",
                  font=("Segoe UI", 10),
                  command=lambda: self._limpiar_todos_los_clips(
                      win)).pack(side="left", padx=(8, 0),
                                 ipadx=8, ipady=3)
        tk.Button(pie, text="Cerrar", bg=AZUL, fg=SOBRE_AZUL,
                  relief="flat", font=("Segoe UI", 10, "bold"),
                  command=win.destroy).pack(side="right",
                                             ipadx=16, ipady=3)

    def _abrir_publicar(self, ruta_clip=None):
        """Publicar un clip en una red (1.22, punto F):
        junto al clip elegido, un botón por red — Instagram
        primero. Ser honestos: el programa NO tiene las
        llaves de las redes del usuario, así que publicar
        aquí significa: se COPIA la ruta del clip (para
        pegarla en el selector de archivos) y se abre la
        página oficial de subida DE ESA RED, con el clip
        ya elegido. La publicación automática sin tocar
        nada es la que hace Muse por BulkPublish."""
        import webbrowser
        win = tk.Toplevel(self)
        win.title("Publicar")
        win.configure(bg=BG)
        win.geometry("460x430")
        tk.Label(win, text="Publicar tu clip", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=16, pady=12)
        if ruta_clip:
            tk.Label(win, text="Clip elegido: "
                               + os.path.basename(ruta_clip),
                     bg=BG, fg=AZUL, font=("Segoe UI", 10, "bold"),
                     wraplength=420, justify="left").pack(
                         anchor="w", padx=16)
            try:
                win.clipboard_clear()
                win.clipboard_append(ruta_clip)
            except Exception:
                pass
            texto_guia = ("Ya copié la ruta del clip. Elige "
                          "la red: se abre su página oficial "
                          "de subir videos; ahí le das a subir "
                          "y pegas la ruta del clip (o lo "
                          "buscas en su carpeta). Entras con "
                          "tu cuenta una sola vez.")
        else:
            texto_guia = ("Elige la red: se abre su página "
                          "oficial de subir videos. Ahí entras "
                          "con tu cuenta una sola vez y subes "
                          "el clip que hiciste.")
        tk.Label(win, text=texto_guia,
                 bg=BG, fg=SUAVE, font=("Segoe UI", 10), wraplength=400,
                 justify="left").pack(anchor="w", padx=16)
        for nombre, url in [
            ("Instagram", "https://www.instagram.com/"),
            ("Facebook (Reels)", "https://www.facebook.com/reel/create"),
            ("YouTube", "https://www.youtube.com/upload"),
            ("TikTok", "https://www.tiktok.com/upload"),
        ]:
            tk.Button(win, text="Publicar en " + nombre,
                      bg=PANEL, fg=TEXTO, relief="flat",
                      font=("Segoe UI", 11),
                      command=lambda u=url: webbrowser.open(u)).pack(
                          fill="x", padx=16, pady=4, ipady=4)
        # El mismo aviso legal, en letras pequeñas, al
        # publicar (1.17).
        tk.Label(win, text=AVISO_LEGAL, bg=BG, fg=SUAVE,
                 font=("Segoe UI", 8), wraplength=400,
                 justify="left").pack(anchor="w", padx=16, pady=(8, 0))
        tk.Button(win, text="Cerrar", bg=AZUL, fg=SOBRE_AZUL, relief="flat",
                  font=("Segoe UI", 10, "bold"),
                  command=win.destroy).pack(pady=12, ipadx=20)

    # ---------- Retransmitir en vivo (1.19) ----------
    # Sección pedida por el dueño con las capturas del programa
    # de su amigo: retransmitir un live de CUALQUIER canal de
    # YouTube a Facebook en tiempo real, mientras el programa
    # sigue sacando sus cortes de ese mismo live por su lado.
    # Dos campos BIEN separados: el link de YouTube arriba y la
    # clave de Facebook (FB-...) abajo; la clave queda guardada
    # SOLO en esta computadora.

    def _rt_poner_estado(self, cual, texto):
        """Escribe en una etiqueta de la ventana de Retransmitir
        desde cualquier hilo; si la ventana ya se cerró, no pasa
        nada (la retransmisión sigue por su lado)."""
        def poner():
            lbl = self._rt_ui.get(cual)
            try:
                if lbl is not None and lbl.winfo_exists():
                    lbl.config(text=texto)
            except Exception:
                pass
        try:
            self.after(0, poner)
        except Exception:
            pass

    def _rt_refrescar_botones(self):
        def refrescar():
            ui = self._rt_ui
            try:
                if ui.get("btn_conectar") is not None and \
                        ui["btn_conectar"].winfo_exists():
                    ui["btn_conectar"].config(
                        state="disabled" if self._rt_activa else "normal")
                if ui.get("btn_parar") is not None and \
                        ui["btn_parar"].winfo_exists():
                    ui["btn_parar"].config(
                        state="normal" if self._rt_activa else "disabled")
            except Exception:
                pass
        try:
            self.after(0, refrescar)
        except Exception:
            pass

    def _rt_al_terminar(self, mensaje):
        self._rt_activa = False
        self._rt_poner_estado("rt", mensaje)
        self._rt_refrescar_botones()
        try:
            registrar_evento("retransmision", mensaje)
        except Exception:
            pass
        # Aviso de todo (1.20): la retransmisión se detuvo
        # (a mano, porque el en vivo terminó o porque se
        # cortó) — queda su archivo de evento y su aviso
        # visible, como todo lo demás que hace el programa.
        self._notificar("retransmision_detenida", mensaje,
                        modo="retransmitir")

    def _abrir_retransmitir(self):
        # Si la ventana ya está abierta, se trae al frente.
        win_rt = getattr(self, "_rt_ventana", None)
        try:
            if win_rt is not None and win_rt.winfo_exists():
                win_rt.lift()
                win_rt.focus_force()
                return
        except Exception:
            pass
        win = tk.Toplevel(self)
        self._rt_ventana = win
        win.title("Retransmitir en vivo")
        win.configure(bg=BG)
        win.geometry("540x760")
        # Scroll de ventana (1.30): el contenido va en un
        # marco desplazable con barra y rueda, para que
        # nada quede inalcanzable en ventanas medianas
        # (la misma enfermedad que Mis clips).
        _cont_rtv = tk.Frame(win, bg=BG)
        _cont_rtv.pack(fill="both", expand=True)
        _cv_rtv = tk.Canvas(_cont_rtv, bg=BG,
                           highlightthickness=0,
                           yscrollincrement=12)
        _sb_rtv = tk.Scrollbar(_cont_rtv, orient="vertical",
                              command=_cv_rtv.yview)
        _cv_rtv.configure(yscrollcommand=_sb_rtv.set)
        _sb_rtv.pack(side="right", fill="y")
        _cv_rtv.pack(side="left", fill="both", expand=True)
        cuerpo_rtv = tk.Frame(_cv_rtv, bg=BG)
        _vw_rtv = _cv_rtv.create_window((0, 0),
                                      window=cuerpo_rtv,
                                      anchor="nw")
        cuerpo_rtv.bind(
            "<Configure>",
            lambda e: _cv_rtv.configure(
                scrollregion=_cv_rtv.bbox("all")))
        _cv_rtv.bind(
            "<Configure>",
            lambda e: _cv_rtv.itemconfigure(_vw_rtv,
                                           width=e.width))
        self._registrar_rueda(cuerpo_rtv, _cv_rtv)
        self._registrar_rueda(_cv_rtv, _cv_rtv)
        win.bind("<Destroy>", lambda e: (
            self._rueda_mapa.pop(cuerpo_rtv, None),
            self._rueda_mapa.pop(_cv_rtv, None)), add="+")
        tk.Label(cuerpo_rtv, text="📡 Retransmitir en vivo", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=16,
                                                     pady=(12, 4))
        tk.Label(cuerpo_rtv, text="Retransmite un live de CUALQUIER canal de "
                           "YouTube a Facebook en tiempo real, mientras "
                           "el programa sigue sacando sus cortes del "
                           "mismo live por su lado. Pega el link del "
                           "canal o del live, cárgalo, pega la clave de "
                           "transmisión de Facebook y dale a Conectar.",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 10), wraplength=500,
                 justify="left").pack(anchor="w", padx=16)
        tk.Label(cuerpo_rtv, text="⚠ Dos cosas que el programa NO puede hacer "
                           "por ti: (1) la clave es de UN solo destino: "
                           "cópiala del Live Producer de LA PÁGINA donde "
                           "quieres que salga; una clave del perfil "
                           "personal manda el live a tu perfil, no a la "
                           "página. (2) Después de Conectar, dale a "
                           "«Go live» en Live Producer: sin ese botón, "
                           "Facebook deja el envío en vista previa y no "
                           "publica nada. El programa solo manda la señal.",
                 bg=BG, fg="#ffd76a", font=("Segoe UI", 9), wraplength=500,
                 justify="left").pack(anchor="w", padx=16, pady=(6, 0))

        # ----- Cargar canal o live (SOLO el link de YouTube) -----
        tk.Label(cuerpo_rtv, text="📺 Cargar canal o live", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=16,
                                                     pady=(12, 2))
        ent_link = tk.Entry(cuerpo_rtv, bg=PANEL, fg=TEXTO,
                            insertbackground=TEXTO, relief="flat",
                            font=("Segoe UI", 10))
        ent_link.pack(fill="x", padx=16, ipady=5)
        ent_link.insert(0, leer_link_retransmision())
        lbl_carga = tk.Label(cuerpo_rtv, text="Al cargar, el programa revisa "
                                       "si hay un en vivo en curso y te "
                                       "avisa aquí.",
                             bg=BG, fg=SUAVE, font=("Segoe UI", 9),
                             wraplength=500, justify="left")
        lbl_carga.pack(anchor="w", padx=16, pady=(4, 0))
        tk.Label(cuerpo_rtv, text="⚠ Aquí SOLO va el link de YouTube: la clave "
                           "de Facebook (FB-...) va en el campo de "
                           "abajo, nunca aquí.",
                 bg=BG, fg="#ffd76a", font=("Segoe UI", 9),
                 wraplength=500, justify="left").pack(anchor="w", padx=16,
                                                      pady=(2, 0))

        def cargar():
            link = ent_link.get().strip()
            if clave_retransmision_valida(link):
                lbl_carga.config(
                    text="Eso que pegaste es la clave de Facebook "
                         "(empieza por FB-). La clave NO va aquí: va "
                         "en su campo, el de abajo.")
                return
            if not link:
                lbl_carga.config(
                    text="Pega primero el link del canal o del live.")
                return
            btn_cargar.config(state="disabled")
            lbl_carga.config(text="Cargando… revisando si hay un "
                                  "en vivo en curso.")

            def trabajo():
                try:
                    info = clip_engine.detectar_en_vivo(link)
                except Exception as e:
                    self._rt_poner_estado("carga", str(e))
                    self.after(0, lambda: btn_cargar.config(
                        state="normal"))
                    return
                if info.get("es_vivo"):
                    guardar_link_retransmision(link)
                    texto = ("🔴 EN VIVO ahora mismo: "
                             f"«{info.get('titulo') or 'En vivo'}». "
                             "Ya puedes darle a «Conectar y "
                             "retransmitir».")
                elif info.get("es_archivo"):
                    texto = ("Eso es un archivo de tu computadora. "
                             "Pega el link del canal o del live de "
                             "YouTube.")
                elif info.get("es_canal"):
                    texto = ("Ese canal no tiene un en vivo en curso "
                             "ahora mismo. Cuando empiece, cárgalo "
                             "otra vez.")
                else:
                    texto = ("Ese link es un video normal, no un en "
                             "vivo. Pega el link del canal o del "
                             "live en curso.")
                self._rt_poner_estado("carga", texto)
                self.after(0, lambda: btn_cargar.config(state="normal"))

            threading.Thread(target=trabajo, daemon=True).start()

        btn_cargar = tk.Button(cuerpo_rtv, text="Cargar", bg=AZUL_OSCURO,
                               fg="white", relief="flat",
                               font=("Segoe UI", 11, "bold"),
                               command=cargar)
        btn_cargar.pack(fill="x", padx=16, pady=(6, 0), ipady=4)

        # ----- Clave de retransmisión (Facebook), campo APARTE --
        tk.Label(cuerpo_rtv, text="🔑 Clave de retransmisión (Facebook)",
                 bg=BG, fg=TEXTO,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=16,
                                                     pady=(14, 2))
        tk.Label(cuerpo_rtv, text="Se copia del Live Producer de la página "
                           "(con la opción de clave persistente, pa' "
                           "que no cambie). Empieza por FB- y SOLO va "
                           "en este campo: nunca la pegues en un campo "
                           "de link de YouTube. Queda guardada solo en "
                           "esta computadora.",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 9), wraplength=500,
                 justify="left").pack(anchor="w", padx=16)
        ent_clave = tk.Entry(cuerpo_rtv, bg=PANEL, fg=TEXTO,
                             insertbackground=TEXTO, relief="flat",
                             font=("Segoe UI", 10), show="•")
        ent_clave.pack(fill="x", padx=16, ipady=5, pady=(4, 0))
        ent_clave.insert(0, leer_clave_retransmision())
        lbl_clave = tk.Label(cuerpo_rtv, text="", bg=BG, fg=SUAVE,
                             font=("Segoe UI", 9), wraplength=500,
                             justify="left")
        lbl_clave.pack(anchor="w", padx=16, pady=(4, 0))

        def guardar_clave():
            try:
                guardar_clave_retransmision(ent_clave.get())
            except ValueError as e:
                lbl_clave.config(text=str(e))
                return
            self.config_datos["clave_retransmision"] = \
                ent_clave.get().strip()
            lbl_clave.config(
                text="Clave guardada en esta computadora. No se "
                     "sube a ningún lado.")

        tk.Button(cuerpo_rtv, text="Guardar clave", bg=AZUL_OSCURO, fg="white",
                  relief="flat", font=("Segoe UI", 10, "bold"),
                  command=guardar_clave).pack(fill="x", padx=16,
                                              pady=(4, 0), ipady=3)

        # ----- Conectar / Parar -----
        lbl_rt = tk.Label(cuerpo_rtv, text="Sin retransmitir. Cuando haya un "
                                    "en vivo cargado y tu clave "
                                    "guardada, dale a Conectar.",
                          bg=BG, fg=SUAVE, font=("Segoe UI", 9),
                          wraplength=500, justify="left")
        lbl_rt.pack(anchor="w", padx=16, pady=(12, 0))

        def conectar():
            if self._rt_activa:
                return
            link = ent_link.get().strip()
            if clave_retransmision_valida(link):
                lbl_rt.config(
                    text="En el campo del link pegaste la clave de "
                         "Facebook. Ahí va el link de YouTube; la "
                         "clave va en su campo, el de arriba.")
                return
            if not link:
                lbl_rt.config(text="Primero carga el link del canal "
                                   "o del live.")
                return
            clave = ent_clave.get().strip()
            if not clave_retransmision_valida(clave):
                lbl_rt.config(
                    text="Revisa la clave de Facebook: debe empezar "
                         "por FB- y pegarse completa, tal como sale "
                         "en el Live Producer de tu página.")
                return
            try:
                guardar_clave_retransmision(clave)
                guardar_link_retransmision(link)
            except ValueError as e:
                lbl_rt.config(text=str(e))
                return
            self.config_datos["clave_retransmision"] = clave
            self.config_datos["retransmision_link"] = link
            self._rt_stop = threading.Event()
            self._rt_activa = True
            self._rt_refrescar_botones()
            lbl_rt.config(text="Conectando con el en vivo…")
            registrar_evento("retransmision",
                             "Conectando retransmisión a Facebook")

            avisada = {"conectada": False}

            def on_status(info):
                texto_rt = info.get("estado", "")
                self._rt_poner_estado("rt", texto_rt)
                # Aviso de todo (1.20): la primera vez que el
                # motor confirma que ya está retransmitiendo,
                # queda el evento «retransmision_conectada».
                if texto_rt.startswith("🔴") and \
                        not avisada["conectada"]:
                    avisada["conectada"] = True
                    self._notificar(
                        "retransmision_conectada",
                        "Retransmisión conectada: ya se está "
                        "enviando el en vivo a Facebook",
                        modo="retransmitir")

            def trabajo():
                try:
                    res = clip_engine.retransmitir_live(
                        link, clave, on_status=on_status,
                        stop_event=self._rt_stop)
                    mensaje = res.get("mensaje") or "Retransmisión " \
                        "finalizada."
                except ValueError as e:
                    mensaje = str(e)
                except Exception:
                    mensaje = ("Se cortó la retransmisión. Revisa tu "
                               "conexión a internet y dale a Conectar "
                               "otra vez.")
                self._rt_al_terminar(mensaje)

            self._rt_hilo = threading.Thread(target=trabajo,
                                             daemon=True)
            self._rt_hilo.start()

        def parar():
            if self._rt_stop is not None:
                self._rt_stop.set()
            lbl_rt.config(text="Parando la retransmisión…")

        btn_conectar = tk.Button(cuerpo_rtv, text="📡 Conectar y retransmitir",
                                 bg="#22a55b", fg="white", relief="flat",
                                 font=("Segoe UI", 12, "bold"),
                                 command=conectar)
        btn_conectar.pack(fill="x", padx=16, pady=(8, 0), ipady=6)
        btn_parar = tk.Button(cuerpo_rtv, text="⏹ Parar", bg=PANEL, fg=TEXTO,
                              relief="flat", font=("Segoe UI", 11, "bold"),
                              state="normal" if self._rt_activa
                              else "disabled",
                              command=parar)
        btn_parar.pack(fill="x", padx=16, pady=(6, 0), ipady=4)
        tk.Label(cuerpo_rtv, text="La retransmisión corre por su lado: "
                           "puedes cerrar esta ventana y seguir "
                           "sacando cortes del mismo en vivo; no se "
                           "detiene. Pa' pararla, vuelve aquí y dale "
                           "a Parar.",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 9), wraplength=500,
                 justify="left").pack(anchor="w", padx=16, pady=(8, 0))
        tk.Button(cuerpo_rtv, text="Cerrar", bg=AZUL, fg=SOBRE_AZUL,
                  relief="flat", font=("Segoe UI", 10, "bold"),
                  command=win.destroy).pack(pady=12, ipadx=20)
        self._rt_ui = {"carga": lbl_carga, "clave": lbl_clave,
                       "rt": lbl_rt, "btn_conectar": btn_conectar,
                       "btn_parar": btn_parar}
        if self._rt_activa:
            lbl_rt.config(text="🔴 Retransmitiendo en vivo a Facebook.")
        self._rt_refrescar_botones()

    def _fuente_local_o_descargada(self):
        tipo, fuente = self._fuente()
        if tipo == "archivo":
            return fuente
        if tipo == "link":
            # 1.22: las descargas se llaman como su título;
            # «el video descargado» es el más reciente.
            return clip_engine.ultima_descarga(
                self._carpeta_descargas())
        return None

    def _hacer_caratula(self):
        entrada = self._fuente_local_o_descargada()
        if not entrada:
            messagebox.showinfo("Carátula", "Primero baja el video con CREAR MIS "
                                            "CLIPS o elige un archivo, y después "
                                            "pide la carátula.")
            return
        # Los valores de la pantalla se leen aquí, en el hilo principal.
        vertical = self.formato.get() == "vertical"
        calidad = self.calidad.get()
        carpeta_clips = self._carpeta_clips()

        def trabajo():
            try:
                ruta = clip_engine.make_cover(
                    entrada, carpeta_clips,
                    vertical=vertical,
                    calidad=calidad)
                self.after(0, lambda: [
                    self.estado.config(
                        text="Carátula lista: se agarró de la mejor parte del video."),
                    self.resultado.config(text="Carátula guardada en:\n" + ruta),
                ])
            except Exception as e:
                self._mostrar_error(str(e))

        threading.Thread(target=trabajo, daemon=True).start()

    def _angulo_cambio(self):
        """Guarda el ángulo de Podcast elegido en la configuración."""
        self.config_datos["angulo_podcast"] = self.angulo_podcast.get()
        try:
            self._guardar_config()
        except OSError:
            pass

    def _calidad_txt(self):
        """Nivel de calidad en números, para reflejarlo en las vistas."""
        return {"maxima": "1080", "alta": "720",
                "media": "540"}.get(self.calidad.get(), "1080")

    def _fuente_local(self):
        """La ruta del video si lo que hay puesto es un archivo que
        existe en esta computadora; None si es un link."""
        ruta = self.link.get().strip()
        return ruta if ruta and os.path.isfile(ruta) else None

    def _mensaje_camara(self, det, esquina_clave):
        """El aviso EN PANTALLA de qué pasó con la cámara
        (1.16): detectada dónde, o no detectada y qué se está
        usando en su lugar. Nada de fallos en silencio."""
        nombres = clip_engine.ESQUINAS_CAMARA
        if esquina_clave in nombres:
            manual = _ESQUINA_CLAVE_A_TXT[esquina_clave]
            if det and det.get("encontrada") \
                    and det.get("esquina") != esquina_clave:
                return (f"Detecté la cámara "
                        f"{nombres[det['esquina']]} en tu "
                        f"video, pero elegiste «{manual}»: uso "
                        f"la tuya. El recuadro de la previa "
                        f"marca la zona que va a salir.")
            return (f"Uso la cámara {manual}, como elegiste. "
                    f"El recuadro de la previa marca la zona "
                    f"que va a salir en el clip.")
        if det and det.get("encontrada"):
            return (f"✅ {det['detalle']} El recuadro de la "
                    f"previa marca esa zona.")
        return ("⚠ No detecté el recuadro de la cámara en "
                "tu video (busqué el recuadro con borde en "
                "las cuatro esquinas y en varios momentos). "
                "Uso arriba a la derecha, que es lo más "
                "común: si la cámara de la transmisión va en "
                "otra esquina, elígela en «¿Dónde está la "
                "cámara en tu video?» y vuelve a ver la "
                "previa: el recuadro marca la zona que va a "
                "salir arriba en grande en tu clip.")

    def _detectar_camara_modo(self, fuente, modo):
        """Corre la detección de la facecam para la fuente
        dada (solo en Automática; con esquina manual no hace
        falta) y deja el aviso guardado en el estado del
        modo y pintado si ese modo se está viendo. Devuelve
        el texto del aviso."""
        est = self._estado_modo(modo)
        esquina = est.get("cam_esquina", "auto")
        det = None
        if esquina == "auto":
            if est.get("cam_para") == fuente \
                    and est.get("cam_det"):
                det = est["cam_det"]
            else:
                # 1.22: el resultado de la búsqueda (y su
                # motivo si no aparece) queda en el historial.
                det = clip_engine.detectar_camara(
                    fuente,
                    on_evento=lambda t, d:
                        registrar_evento(t, d))
                est["cam_det"] = det
                est["cam_para"] = fuente
        mensaje = self._mensaje_camara(det, esquina)
        est["cam_info"] = mensaje
        if self.modo == modo:
            self.after(0, lambda: self.cam_info_lbl.config(
                text=mensaje))
        return mensaje

    def _ver_preview_real(self, modo):
        """Previsualización REAL, sin muñecos: ARRIBA la cámara de la
        persona que transmite (el recorte de su facecam del video
        cargado, como una selección) y ABAJO el video original
        completo con la zona de la cámara marcada. Tarda un poco:
        se hace en un hilo y la ventana no se congela."""
        fuente = self._fuente_local()
        if not fuente:
            self.estado.config(
                text="La previsualización real necesita el video: "
                     "elige un archivo de video y dale a «Ver cómo "
                     "queda». Con un link sale cuando el video se "
                     "descargue en el trabajo.")
            return
        self.estado.config(text="Cargando previsualización...")
        destino = os.path.join(self._carpeta_clips(),
                               f"preview_real_{modo}.png")

        def trabajo():
            try:
                os.makedirs(os.path.dirname(destino), exist_ok=True)
                if modo == "gamer":
                    # La previa de Gamer marca la zona de la
                    # cámara ELEGIDA (o la automática) y de una
                    # vez se corre la detección con su aviso.
                    est_g = self._estado_modo("gamer")
                    esquina = est_g.get("cam_esquina", "auto")
                    frac = est_g.get("cam_frac", 0.33)
                    zona = esquina if esquina != "auto" \
                        else "sup_der"
                    det = clip_engine.detectar_camara(
                        fuente,
                        on_evento=lambda t, d:
                            registrar_evento(t, d)) \
                        if esquina == "auto" else None
                    if det is not None:
                        est_g["cam_det"] = det
                        est_g["cam_para"] = fuente
                        if det.get("encontrada"):
                            zona = det["esquina"]
                    mensaje = self._mensaje_camara(det, esquina)
                    est_g["cam_info"] = mensaje
                    clip_engine.make_real_preview(
                        fuente, destino, esquina=zona, frac=frac,
                        rect=(det or {}).get("rect")
                        if det and det.get("encontrada") else None)
                    self.after(
                        0, lambda: self.cam_info_lbl.config(
                            text=mensaje))
                else:
                    clip_engine.make_real_preview(fuente, destino)
                self.after(0, lambda: self._mostrar_preview(
                    destino,
                    "Previsualización real: arriba la cámara de la "
                    "persona y abajo tu video completo."))
            except Exception as e:
                self.after(0, lambda: self.estado.config(
                    text=f"No se pudo cargar la previsualización: {error_amable(e)}"))

        threading.Thread(target=trabajo, daemon=True).start()

    def _ver_preview_modo(self):
        """1.28 — «Así va a quedar» generalizado: una ventana con
        la previsualización VIVA de cómo saldrá el clip del
        apartado actual con las opciones elegidas ahora mismo
        (orientación, distribución del modo, letras con su
        color, logo/cintillo en su posición con su animación).
        Cambia las opciones y vuelve a abrirla: refleja todo."""
        modo = self.modo
        vertical = self.formato.get() == "vertical"
        est = {}
        try:
            est = self._estado_modo(modo)
        except Exception:
            est = {}
        patro = patrocinio_activo_para_clips()
        logo_pil = None
        logos_pil = []
        if patro:
            try:
                from PIL import Image
                if patro.get("logo") and os.path.isfile(patro["logo"]):
                    with Image.open(patro["logo"]) as _im:
                        logo_pil = _im.convert("RGBA")
                for _r in (patro.get("logos") or []):
                    try:
                        with Image.open(_r) as _im:
                            logos_pil.append(_im.convert("RGBA"))
                    except Exception:
                        pass
            except Exception:
                logo_pil, logos_pil = None, []
        # Color de resalte ASS (&HAABBGGRR) → RGB para dibujar.
        _ass = _COLORES_RESALTE.get(self.resalte_color.get(),
                                    "&H00FFFF")
        try:
            _v = int(_ass.replace("&H", ""), 16)
            rgb = ((_v >> 0) & 255, (_v >> 8) & 255,
                   (_v >> 16) & 255)
        except Exception:
            rgb = (255, 255, 0)
        win = tk.Toplevel(self)
        win.title("Así va a quedar tu clip")
        win.configure(bg=BG)
        tk.Label(win, text="👁 Así va a quedar tu clip", bg=BG,
                 fg=TEXTO, font=("Segoe UI", 13, "bold")).pack(
                     anchor="w", padx=16, pady=(12, 4))
        lbl = tk.Label(win, bg="#0a1230")
        lbl.pack(anchor="w", padx=16)
        _pos_txt = "sin logo"
        if patro:
            if patro.get("pos_x") is not None:
                _pos_txt = (f"posición libre "
                            f"({int(patro['pos_x'] * 100)}% · "
                            f"{int(patro.get('pos_y', 0) * 100)}%)")
            else:
                _pos_txt = str(patro.get("posicion",
                                         "abajo-derecha"))
            if len(patro.get("logos") or []) >= 2:
                _pos_txt += (f" · cintillo rotando cada "
                             f"{patro.get('rotar_seg', 5)} s")
        _nombres_modo = {"normal": "Cortar", "envivo": "En vivo",
                         "gamer": "Gamer", "podcast": "Podcast",
                         "caricatura": "Caricatura"}
        resumen = (
            f"Apartado: {_nombres_modo.get(modo, modo)} · "
            f"Orientación: "
            f"{'Vertical (redes)' if vertical else 'Horizontal (YouTube)'}"
            f" · Duración del clip: {self.duracion.get()} s\n"
            f"Encuadre: "
            f"{'Fondo borroso elegante' if self.encuadre.get() == 'borroso' else 'Zoom al que habla'}"
            f" · Letras: "
            f"{'sí, resalte ' + self.resalte_color.get() if est.get('con_subs', True) else 'no'}"
            f" · Logo del patrocinio: {_pos_txt}")
        tk.Label(win, text=resumen, bg=BG, fg=SUAVE,
                 font=("Segoe UI", 10), justify="left",
                 wraplength=460).pack(anchor="w", padx=16, pady=8)
        estado = {"foto": None, "t0": time.monotonic(), "vivo": True}

        def _tick():
            if not estado["vivo"]:
                return
            try:
                if not win.winfo_exists():
                    estado["vivo"] = False
                    return
            except Exception:
                estado["vivo"] = False
                return
            try:
                from PIL import ImageTk
                frame = frame_preview_modo(
                    modo, vertical,
                    time.monotonic() - estado["t0"],
                    cam_pos=self.cam_pos.get(),
                    encuadre=self.encuadre.get(),
                    logo_img=logo_pil,
                    pos_libre=((patro.get("pos_x"),
                                patro.get("pos_y"))
                               if patro and patro.get("pos_x")
                               is not None else None),
                    posicion=(patro.get("posicion", "abajo-derecha")
                              if patro else "abajo-derecha"),
                    color_resalte=rgb,
                    con_subs=bool(est.get("con_subs", True)),
                    logos=logos_pil or None,
                    rotar_seg=(patro.get("rotar_seg", 5)
                               if patro else 5),
                    anim_entrada=(patro.get("anim_entrada")
                                  or "fijo") if patro else "fijo",
                    anim_salida=(patro.get("anim_salida")
                                 or "fijo") if patro else "fijo")
                estado["foto"] = ImageTk.PhotoImage(frame)
                lbl.config(image=estado["foto"])
            except Exception:
                pass
            try:
                win.after(150, _tick)
            except Exception:
                estado["vivo"] = False

        win.after(120, _tick)

    def _ver_preview_gamer(self):
        self._ver_preview_real("gamer")

    def _ver_preview_podcast(self):
        self._ver_preview_real("podcast")

    def _mostrar_preview(self, destino, texto):
        try:
            img = tk.PhotoImage(file=destino)
            # Se reduce a un ancho de ~480 px para que quepa en la ventana.
            factor = max(1, img.width() // 480)
            if factor > 1:
                img = img.subsample(factor)
        except Exception as e:
            messagebox.showerror("ChipeoClip", error_amable(e))
            return
        self._preview_img = img
        self.preview_label.config(image=img)
        self.preview_label.pack(anchor="w", pady=4)
        self.estado.config(text=texto)

    # ---------- Visor (botón VER, 1.15) ----------
    def _fuente_para_visor(self, modo):
        """Qué se puede VER en este modo: ("archivo", ruta) si hay
        un video local o el link ya se descargó en la carpeta de
        ESTE modo (o en la general de antes), ("link", url) si hay
        link pero aún no se baja, (None, texto) si no hay nada."""
        est = self._estado_modo(modo)
        link = (est.get("link") or "").strip()
        if modo == self.modo:
            # 1.22 (auditoría): el link que el usuario ACABA
            # de pegar vive en la caja de texto; el estado
            # guardado del modo solo se sincroniza al
            # cambiar de modo o al crear, así que sin leer
            # la caja aquí, la vista previa y el visor no se
            # enteraban del link pegado («pegó el link y no
            # se ve nada», en Caricatura y en todos).
            try:
                link = self.link.get().strip() or link
            except Exception:
                pass
        archivo = est.get("archivo")
        if archivo and os.path.isfile(archivo) \
                and (not link or link == archivo):
            return ("archivo", archivo)
        if link and os.path.isfile(link):
            return ("archivo", link)
        if link.startswith("http"):
            carpetas = [os.path.join(self._carpeta_descargas(), modo),
                        self._carpeta_descargas()]
            for carpeta in carpetas:
                # 1.22: el video descargado de este modo es
                # el más reciente de su carpeta (las
                # descargas llevan el título del video).
                reciente = clip_engine.ultima_descarga(carpeta)
                if reciente:
                    return ("archivo", reciente)
            return ("link", link)
        return (None, link)

    def _arrancar_monitor_en_vivo(self, fuente):
        """Arranca el monitor del modo En vivo si no está
        corriendo (lo llama el visor al abrirse en ese modo).
        Devuelve None si quedó corriendo, o un texto de error."""
        modo = "envivo"
        est = self._estado_modo(modo)
        hilo = est.get("hilo")
        if hilo is not None and hilo.is_alive():
            return None
        puede, info = puede_crear_video_hoy(self.config_datos)
        if not puede:
            return ("Llegaste al límite de videos de hoy en la "
                    "versión gratis; activa tu licencia para "
                    "mirar el en vivo.")
        datos = {
            "modo": modo,
            "duracion": est["duracion"],
            "cantidad": est["cantidad"],
            "vertical": est["formato"] == "vertical",
            "calidad": est["calidad"],
            "cam_pos": est["cam_pos"],
            "angulo": est["angulo"],
            "patrocinio": patrocinio_activo_para_clips(),
            "marca": est["marca"],
            "marca_frac": est.get("marca_frac", 0.20),
            "con_subs": self.con_subtitulos,
            "salida": os.path.join(self._carpeta_clips(), modo),
            "descargas": os.path.join(self._carpeta_descargas(), modo),
        }
        hilo = threading.Thread(
            target=lambda: self._trabajo_en_vivo(datos, fuente),
            daemon=True)
        est["hilo"] = hilo
        hilo.start()
        return None

    # ---------- 1.33: En vivo dentro de la ventana ----------
    def _ver_en_vivo(self):
        """VER EN VIVO (1.33, dictado del dueño): el en vivo
        se ve DENTRO de la ventana principal, en la vista
        fija de arriba — NO se abre ningún visor, ninguna
        ventana aparte y ninguna pestaña. Este botón solo
        arranca el monitor (si no está corriendo); la vista
        previa incrustada muestra el en vivo desde el
        buffer, como siempre hizo. Si el monitor ya está
        corriendo, el botón agranda/achica la vista dentro
        de la misma ventana."""
        self._guardar_estado_modo("envivo")
        est = self._estado_modo("envivo")
        hilo = est.get("hilo")
        if hilo is not None and hilo.is_alive():
            # Ya se está viendo: Agrandar dentro de la
            # ventana (la extracción de frames usa este
            # ancho; la vista crece sin abrir nada).
            self._vista_grande = not getattr(
                self, "_vista_grande", False)
            self._vista_ancho = 860 if self._vista_grande \
                else 480
            self.estado.config(
                text="El en vivo ya se está viendo aquí "
                     "mismo, arriba (vista "
                     + ("grande" if self._vista_grande
                        else "normal") + ").")
            return
        tipo, fuente = self._fuente_para_visor("envivo")
        if not fuente:
            self.estado.config(
                text="Primero pega el link de la transmisión "
                     "en la casilla de arriba y después dale "
                     "a VER EN VIVO.")
            return
        error = self._arrancar_monitor_en_vivo(fuente)
        if error:
            self.estado.config(text=error)
        else:
            self.estado.config(
                text="Conectando con el en vivo… se ve aquí "
                     "mismo, en la vista de arriba, sin "
                     "abrir nada más.")
        try:
            self._canvas_main.yview_moveto(0)
        except Exception:
            pass

    def _detener_en_vivo_app(self):
        """⏹ Detener el en vivo desde la ventana principal
        (1.33): para el monitor del modo En vivo sin abrir
        el visor (el mismo stop_event de siempre)."""
        est = self._estado_modo("envivo")
        stop = est.get("stop_event")
        hilo = est.get("hilo")
        if stop is not None and hilo is not None \
                and hilo.is_alive():
            stop.set()
            self._set_estado_modo(
                "envivo", "Deteniendo el en vivo…")
            if self.modo == "envivo":
                self.estado.config(
                    text="Deteniendo el en vivo…")
        else:
            if self.modo == "envivo":
                self.estado.config(
                    text="El en vivo no está corriendo "
                         "ahora mismo.")

    def _clip_ultimos_en_vivo(self, minutos):
        """Botones por número del En vivo EN LA VENTANA
        PRINCIPAL (1.33): la misma lógica que vivía en el
        visor (la IA elige el mejor sitio dentro de los
        últimos N minutos del buffer y el clip dura los
        segundos elegidos en el modo), sin abrir nada."""
        if getattr(self, "_hilo_clip_vivo", None) is not None \
                and self._hilo_clip_vivo.is_alive():
            self.estado.config(
                text="Ya se está creando un clip; espera a "
                     "que termine y vuelve a darle.")
            return
        puede, info = puede_crear_video_hoy(self.config_datos)
        if not puede:
            self.estado.config(
                text="Llegaste al límite de hoy: la versión "
                     "gratis deja crear hasta "
                     f"{info['limite']} videos por día. "
                     "Vuelve mañana o activa tu licencia.")
            return
        est = self._estado_modo("envivo")
        buffer_dir = os.path.join(
            self._carpeta_clips(), "envivo",
            "_buffer_en_vivo")
        for b in self._btns_vivo_nums:
            b.config(state="disabled")

        def trabajo():
            # Todo lo que toca la pantalla va por la cola
            # general hilo→ventana (1.33): este hilo solo
            # trabaja con el motor y con archivos.
            def en_pantalla(fn):
                try:
                    self._ui_cola.put(fn)
                except Exception:
                    pass

            def reactivar():
                for b in self._btns_vivo_nums:
                    try:
                        b.config(state="normal")
                    except Exception:
                        pass

            try:
                info_buf = clip_engine.info_buffer_en_vivo(
                    buffer_dir)
                total = info_buf["total"]
                if total <= 0:
                    raise RuntimeError(
                        "Todavía no hay nada del en vivo en "
                        "el buffer: espera unos segundos y "
                        "prueba de nuevo.")
                salida = os.path.join(
                    self._carpeta_clips(), "envivo")
                ventana = min(float(minutos) * 60, total)
                duracion = max(5, int(est.get("duracion", 30)))
                if ventana > duracion:
                    mejor = clip_engine.mejor_posicion_buffer(
                        buffer_dir, ventana, duracion)
                    posicion = (total - ventana) + mejor
                else:
                    posicion = total
                    duracion = max(
                        5, int(min(duracion, ventana)))
                ruta = clip_engine.clip_desde_buffer(
                    buffer_dir, posicion,
                    clip_seconds=duracion, out_dir=salida,
                    vertical=True,
                    watermark_image=est["marca"],
                    watermark_frac=est.get("marca_frac", 0.20),
                    calidad=est["calidad"],
                    patrocinio=patrocinio_activo_para_clips(),
                    encuadre=est.get("encuadre", "zoom"))
            except Exception as e:
                mensaje = (f"No se pudo crear el clip: "
                           f"{error_amable(e)}")

                def avisar_error(m=mensaje):
                    self._set_estado_modo("envivo", m)
                    if self.modo == "envivo":
                        self.estado.config(text=m)
                    reactivar()

                en_pantalla(avisar_error)
            else:
                registrar_evento("clip_creado", ruta)
                avisar_clip_listo(ruta, "envivo")
                registrar_video_creado_hoy()
                try:
                    self._registrar_resultados_modo(
                        "envivo", [ruta], anexar=True)
                except Exception:
                    pass
                reales = ventana
                if reales < minutos * 60 - 1:
                    aviso = (
                        f"✅ Clip creado con lo que había "
                        f"({int(reales)} s de en vivo; todavía "
                        f"no van {minutos} min): "
                        + os.path.basename(ruta))
                else:
                    aviso = (
                        f"✅ Clip de los últimos {minutos} "
                        f"min creado: "
                        + os.path.basename(ruta))

                def avisar_ok(a=aviso):
                    self._set_resultado_modo("envivo", a)
                    self._set_estado_modo("envivo", a)
                    if self.modo == "envivo":
                        self.estado.config(text=a)
                    reactivar()

                en_pantalla(avisar_ok)

        self._hilo_clip_vivo = threading.Thread(
            target=trabajo, daemon=True)
        self._hilo_clip_vivo.start()
        self.estado.config(
            text=f"Creando el clip de los últimos {minutos} "
                 "min…")

    # ---------- 1.33: opciones avanzadas recogidas ----------
    def _toggle_avanzadas(self):
        self._avanzadas_visibles = not getattr(
            self, "_avanzadas_visibles", False)
        self._repintar_avanzadas()

    def _repintar_avanzadas(self):
        """Muestra u oculta las opciones avanzadas del modo
        actual (1.33): el botón «⚙ Opciones avanzadas» va en
        todos los modos de trabajo; las filas avanzadas
        (Orientación/Calidad/Encuadre/«Así va a quedar»,
        marca de agua, carpeta de guardado, Texto en
        pantalla y los ajustes finos de Gamer/Podcast) solo
        se ven cuando el dueño las despliega. Ninguna
        función se quita: todo queda a un clic."""
        trabajo = self.modo in MODOS_TRABAJO
        visibles = trabajo and getattr(
            self, "_avanzadas_visibles", False)
        try:
            self.btn_avanzadas.config(
                text="⚙ Opciones avanzadas ▾" if visibles
                else "⚙ Opciones avanzadas ▸")
        except Exception:
            pass
        if trabajo:
            self.fila_avanzadas.pack(fill="x", pady=(2, 0),
                                     before=self.estado)
        else:
            self.fila_avanzadas.pack_forget()
        filas = [self.fila_opciones2, self.fila_marca,
                 self.fila_carpeta]
        if self.modo == "gamer":
            filas += [self.fila_gamer2, self.cam_info_lbl]
        if self.modo == "podcast":
            filas += [self.fila_podcast2]
        if trabajo:
            filas.append(self.fila_texto)
        for f in filas:
            try:
                if visibles:
                    f.pack(fill="x", pady=3,
                           before=self.estado)
                else:
                    f.pack_forget()
            except Exception:
                pass
        # Las filas avanzadas de OTROS modos nunca quedan
        # visibles al cambiar de apartado.
        for f in (self.fila_gamer2, self.cam_info_lbl,
                  self.fila_podcast2):
            if f not in filas:
                try:
                    f.pack_forget()
                except Exception:
                    pass

    def _abrir_visor(self):
        """Botón VER: abre el visor del modo actual (cada modo
        tiene el suyo; si ya está abierto, se trae al frente).
        1.33: en En vivo NO abre nada — el en vivo se ve en
        la ventana principal (ver _ver_en_vivo)."""
        modo = self.modo
        if modo == "envivo":
            self._ver_en_vivo()
            return
        if modo not in MODOS_TRABAJO:
            messagebox.showinfo(
                "Ver",
                "El botón Ver es para los modos que trabajan con "
                "un video o un en vivo: Cortar, En vivo, Gamer, "
                "Podcast, Caricatura y Fruti Novela.")
            return
        self._guardar_estado_modo(modo)
        est = self._estado_modo(modo)
        visor = est.get("visor")
        if visor is not None and not visor.cerrado:
            try:
                visor.win.lift()
                visor.win.focus_force()
                return
            except Exception:
                est["visor"] = None
        est["visor"] = VisorVideo(self, modo)
        self._registrar_dnd(est["visor"].win, modo)

    def _refrescar_banner_patrocinios(self):
        """Muestra u oculta el encabezado de patrocinios según el
        registro guardado: texto 'Patrocinado por: ...' y los logos
        pequeños que haya cargados."""
        try:
            patrocinios = cargar_patrocinios()
        except Exception:
            patrocinios = []
        texto = texto_banner_patrocinios(patrocinios)
        self.banner_patro_label.config(text=texto)
        for w in self.banner_patro_logos.winfo_children():
            w.destroy()
        self._patro_imgs = []
        if not texto:
            return
        for pat in patrocinios:
            logo = pat.get("logo") or ""
            if not logo or not os.path.isfile(logo):
                continue
            try:
                from PIL import Image, ImageTk
                im = Image.open(logo)
                im.thumbnail((64, 26))
                foto = ImageTk.PhotoImage(im)
                self._patro_imgs.append(foto)
                tk.Label(self.banner_patro_logos, image=foto,
                         bg="#16265c").pack(side="left", padx=4)
            except Exception:
                continue  # un logo que no se pueda leer no tumba la franja

    def _abrir_patrocinios(self):
        win = tk.Toplevel(self)
        win.title("Patrocinios")
        win.configure(bg=BG)
        win.geometry("640x980")
        # 1.28: la ventana creció (cintillo, entrada/salida,
        # arrastre) — todo el contenido va en un marco con
        # scroll para que nada se aplaste en pantallas bajas.
        _lienzo = tk.Canvas(win, bg=BG, highlightthickness=0)
        _barra = tk.Scrollbar(win, orient="vertical",
                              command=_lienzo.yview)
        _lienzo.configure(yscrollcommand=_barra.set)
        _barra.pack(side="right", fill="y")
        _lienzo.pack(side="left", fill="both", expand=True)
        cuerpo = tk.Frame(_lienzo, bg=BG)
        _vent = _lienzo.create_window((0, 0), window=cuerpo,
                                      anchor="nw")

        def _ajustar_scroll(evento=None):
            _lienzo.configure(
                scrollregion=_lienzo.bbox("all"))
            try:
                _ancho = max(_lienzo.winfo_width(),
                             cuerpo.winfo_reqwidth())
                _lienzo.itemconfig(_vent, width=_ancho)
            except Exception:
                pass

        cuerpo.bind("<Configure>", _ajustar_scroll)
        _lienzo.bind("<Configure>", _ajustar_scroll)

        # 1.29: la rueda la despacha el manejador global de
        # la ventana principal según el widget bajo el
        # ratón; esta ventana solo REGISTRA su lienzo y lo
        # retira al cerrarse. Antes hacía bind_all con su
        # propio manejador y unbind_all al cerrarse: dejaba
        # la ventana principal sin rueda para siempre («no
        # me deja bajar para ver esa área de clip»).
        _lienzo.configure(yscrollincrement=12)
        self._registrar_rueda(cuerpo, _lienzo)
        self._registrar_rueda(_lienzo, _lienzo)
        win.bind("<Destroy>", lambda e: (
            self._rueda_mapa.pop(cuerpo, None),
            self._rueda_mapa.pop(_lienzo, None)))
        tk.Label(cuerpo, text="🤝 Patrocinios", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=16,
                                                     pady=12)
        tk.Label(cuerpo, text="Tus patrocinadores salen en el encabezado "
                           "de arriba del programa: 'Patrocinado por: ...'",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 10),
                 wraplength=520, justify="left").pack(anchor="w", padx=16)
        lista = tk.Listbox(cuerpo, bg=PANEL, fg=TEXTO, relief="flat",
                           font=("Segoe UI", 10),
                           selectbackground=AZUL_OSCURO)
        lista.pack(fill="both", expand=True, padx=16, pady=8)
        nombres_en_lista = []

        def refrescar():
            patrocinios = cargar_patrocinios()
            lista.delete(0, "end")
            nombres_en_lista.clear()
            for pat in patrocinios:
                linea = f"{pat.get('nombre', '')} · {pat.get('enlace', '')}"
                if pat.get("logo"):
                    linea += " · con logo"
                if pat.get("logo") and pat.get("en_clips", True):
                    linea += (f" · sale en los clips "
                              f"({pat.get('animacion', 'suave')}, "
                              f"{pat.get('posicion', 'abajo-derecha')}, "
                              f"{pat.get('segundos', 5)}s)")
                lista.insert("end", linea)
                nombres_en_lista.append(pat.get("nombre", ""))
            if not patrocinios:
                lista.insert("end", "Todavía no hay patrocinadores.")
            self._refrescar_banner_patrocinios()

        tk.Label(cuerpo, text="Agregar patrocinador:", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=16,
                                                     pady=(4, 2))
        ent_nombre = tk.Entry(cuerpo, bg=PANEL, fg=TEXTO,
                              insertbackground=TEXTO, relief="flat",
                              font=("Segoe UI", 10))
        ent_nombre.pack(fill="x", padx=16, ipady=4)
        tk.Label(cuerpo, text="Nombre", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=16)
        ent_enlace = tk.Entry(cuerpo, bg=PANEL, fg=TEXTO,
                              insertbackground=TEXTO, relief="flat",
                              font=("Segoe UI", 10))
        ent_enlace.pack(fill="x", padx=16, ipady=4)
        tk.Label(cuerpo, text="Enlace (opcional: solo si el patrocinador "
                           "tiene uno, https://…)", bg=BG,
                 fg=SUAVE, font=("Segoe UI", 9)).pack(anchor="w", padx=16)
        fila_logo = tk.Frame(cuerpo, bg=BG)
        fila_logo.pack(fill="x", padx=16)
        ent_logo = tk.Entry(fila_logo, bg=PANEL, fg=TEXTO,
                            insertbackground=TEXTO, relief="flat",
                            font=("Segoe UI", 10))
        ent_logo.pack(side="left", fill="x", expand=True, ipady=4)

        def elegir_logo():
            ruta = filedialog.askopenfilename(
                title="Elige el logo del patrocinador",
                filetypes=[("Imágenes", "*.png *.jpg *.jpeg"),
                           ("Todos", "*.*")])
            if ruta:
                ent_logo.delete(0, "end")
                ent_logo.insert(0, ruta)

        tk.Button(fila_logo, text="Elegir logo", bg=PANEL, fg=TEXTO,
                  relief="flat", command=elegir_logo).pack(side="left",
                                                           padx=6, ipady=4)
        tk.Label(cuerpo, text="Logo (opcional): una imagen PNG o JPG",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 9)).pack(anchor="w",
                                                             padx=16)
        tk.Label(cuerpo, text="El logo sale SOBRE los clips, como la marca "
                           "de agua, pero con animación:",
                 bg=BG, fg=TEXTO, font=("Segoe UI", 10, "bold")).pack(
                     anchor="w", padx=16, pady=(8, 2))
        # 1.28: la animación se elige en DOS desplegables —
        # cómo ENTRA y cómo SALE — con más opciones que antes.
        var_anim = tk.StringVar(value="Suave (aparece y desaparece "
                                      "poco a poco)")
        _ENTRADAS = [("Aparecer (fundido suave)", "aparecer"),
                     ("Desde la izquierda", "desde-izquierda"),
                     ("Desde la derecha", "desde-derecha"),
                     ("Desde arriba", "desde-arriba"),
                     ("Desde abajo", "desde-abajo"),
                     ("Desliza desde la esquina", "desliza-esquina"),
                     ("Zoom que entra", "zoom-entra"),
                     ("Rebote suave al entrar", "rebote"),
                     ("Giro corto al entrar", "giro"),
                     ("Sin animación (aparece fijo)", "fijo")]
        _SALIDAS = [("Desvanecer (fundido suave)", "desvanecer"),
                    ("Salir a la derecha", "salir-derecha"),
                    ("Salir a la izquierda", "salir-izquierda"),
                    ("Salir hacia arriba", "salir-arriba"),
                    ("Salir hacia abajo", "salir-abajo"),
                    ("Sin animación (se queda hasta el final)",
                     "fijo")]
        var_ent = tk.StringVar(value="aparecer")
        var_sal = tk.StringVar(value="desvanecer")
        fila_ent = tk.Frame(cuerpo, bg=BG)
        fila_ent.pack(fill="x", padx=16)
        tk.Label(fila_ent, text="Entra:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 10)).pack(side="left")
        _combo_opciones(fila_ent, var_ent, _ENTRADAS, width=30,
                        font=("Segoe UI", 10)).pack(side="left", padx=4)
        fila_sal = tk.Frame(cuerpo, bg=BG)
        fila_sal.pack(fill="x", padx=16, pady=2)
        tk.Label(fila_sal, text="Sale:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 10)).pack(side="left")
        _combo_opciones(fila_sal, var_sal, _SALIDAS, width=30,
                        font=("Segoe UI", 10)).pack(side="left", padx=4)
        var_cintillo_txt = tk.BooleanVar(value=False)
        tk.Checkbutton(
            win, text="Cintillo de texto (sin logo: el nombre cruza "
                      "la pantalla por abajo)",
            variable=var_cintillo_txt, bg=BG, fg=TEXTO,
            selectcolor=PANEL, activebackground=BG,
            font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=2)
        tk.Label(cuerpo, text="Animación de entrada y salida del logo "
                           "en los clips", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=16)
        var_pos = tk.StringVar(value="abajo-derecha")
        fila_pos = tk.Frame(cuerpo, bg=BG)
        fila_pos.pack(fill="x", padx=16)
        _combo_opciones(
            fila_pos, var_pos,
            [("Abajo · derecha", "abajo-derecha"),
             ("Abajo · izquierda", "abajo-izquierda"),
             ("Arriba · derecha", "arriba-derecha"),
             ("Arriba · izquierda", "arriba-izquierda"),
             ("Libre · donde lo deje el mouse", "libre")],
            width=30, font=("Segoe UI", 10)).pack(side="left", padx=2)
        # 1.28: CINTILLO CON VARIAS IMÁGENES — se suben varias
        # y van rotando en el clip con el intervalo elegido.
        tk.Label(cuerpo, text="Cintillo con varias imágenes (opcional): "
                           "salen rotando una tras otra en el clip",
                 bg=BG, fg=TEXTO, font=("Segoe UI", 10, "bold")).pack(
                     anchor="w", padx=16, pady=(8, 2))
        lista_cintillo = tk.Listbox(cuerpo, bg=PANEL, fg=TEXTO,
                                    relief="flat", height=3,
                                    font=("Segoe UI", 9),
                                    selectbackground=AZUL_OSCURO)
        lista_cintillo.pack(fill="x", padx=16)
        cintillo_imgs = []

        def _refrescar_cintillo():
            lista_cintillo.delete(0, "end")
            for _r in cintillo_imgs:
                lista_cintillo.insert("end", os.path.basename(_r))
            if not cintillo_imgs:
                lista_cintillo.insert(
                    "end", "Sin imágenes: se usa el logo de arriba.")

        def _agregar_img_cintillo():
            rutas = filedialog.askopenfilenames(
                title="Elige las imágenes del cintillo",
                filetypes=[("Imágenes", "*.png *.jpg *.jpeg"),
                           ("Todos", "*.*")])
            for _r in rutas or ():
                if _r not in cintillo_imgs:
                    cintillo_imgs.append(_r)
            _refrescar_cintillo()

        def _quitar_img_cintillo():
            sel = lista_cintillo.curselection()
            if sel and sel[0] < len(cintillo_imgs):
                cintillo_imgs.pop(sel[0])
                _refrescar_cintillo()

        fila_cint = tk.Frame(cuerpo, bg=BG)
        fila_cint.pack(fill="x", padx=16, pady=3)
        tk.Button(fila_cint, text="Agregar imágenes", bg=PANEL,
                  fg=TEXTO, relief="flat",
                  command=_agregar_img_cintillo).pack(side="left")
        tk.Button(fila_cint, text="Quitar", bg=PANEL, fg=TEXTO,
                  relief="flat",
                  command=_quitar_img_cintillo).pack(side="left",
                                                      padx=6)
        tk.Label(fila_cint, text="Cambiar cada:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 10)).pack(side="left", padx=(8, 2))
        var_rotar = tk.StringVar(value="5")
        ttk.Combobox(fila_cint, textvariable=var_rotar, width=4,
                     values=["3", "5", "10", "15", "30"],
                     font=("Segoe UI", 10)).pack(side="left")
        tk.Label(fila_cint, text="segundos", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 10)).pack(side="left", padx=2)
        _refrescar_cintillo()
        fila_tiempos = tk.Frame(cuerpo, bg=BG)
        fila_tiempos.pack(fill="x", padx=16, pady=4)
        tk.Label(fila_tiempos, text="Segundos en pantalla:", bg=BG,
                 fg=SUAVE, font=("Segoe UI", 10)).pack(side="left")
        var_seg = tk.IntVar(value=5)
        tk.Spinbox(fila_tiempos, from_=1, to=60, textvariable=var_seg,
                   width=4, bg=PANEL, fg=TEXTO,
                   relief="flat").pack(side="left", padx=4)
        tk.Label(fila_tiempos, text="   Repetir cada (s, 0 = una vez):",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 10)).pack(side="left")
        var_rep = tk.IntVar(value=0)
        tk.Spinbox(fila_tiempos, from_=0, to=300, textvariable=var_rep,
                   width=4, bg=PANEL, fg=TEXTO,
                   relief="flat").pack(side="left", padx=4)
        var_enclips = tk.BooleanVar(value=True)
        tk.Checkbutton(cuerpo, text="Mostrar en los clips", variable=var_enclips,
                       bg=BG, fg=TEXTO, selectcolor=PANEL,
                       activebackground=BG, font=("Segoe UI", 10)).pack(
                           anchor="w", padx=16, pady=2)

        # Previsualización ANIMADA del efecto (1.15): el logo se
        # VE moviéndose en un recuadro tipo video, con la
        # animación y la posición elegidas en este formulario; al
        # cambiarlas, la previsualización cambia al momento.
        tk.Label(cuerpo, text="Así se va a ver el efecto en tus clips:",
                 bg=BG, fg=TEXTO,
                 font=("Segoe UI", 10, "bold")).pack(anchor="w",
                                                     padx=16,
                                                     pady=(8, 2))
        lbl_preview = tk.Label(cuerpo, bg="#0a1230")
        lbl_preview.pack(anchor="w", padx=16)
        lbl_preview_txt = tk.Label(cuerpo, text="", bg=BG, fg=SUAVE,
                                   font=("Segoe UI", 9))
        lbl_preview_txt.pack(anchor="w", padx=16)
        preview = {"foto": None, "logo_ruta": None, "logo_img": None,
                   "t0": time.monotonic(), "vivo": True,
                   "pos_libre": None, "logos_clave": None,
                   "logos_pil": []}

        def _logos_cintillo_pil():
            """Las imágenes del cintillo como PIL (con caché por
            la lista actual del formulario)."""
            clave = tuple(cintillo_imgs)
            if clave != preview["logos_clave"]:
                preview["logos_clave"] = clave
                preview["logos_pil"] = []
                try:
                    from PIL import Image
                    for _r in cintillo_imgs:
                        try:
                            with Image.open(_r) as _im:
                                preview["logos_pil"].append(
                                    _im.convert("RGBA"))
                        except Exception:
                            pass
                except Exception:
                    preview["logos_pil"] = []
            return preview["logos_pil"]

        def _logo_para_preview():
            """El logo a mover en la previsualización: el elegido
            en el formulario; si no, el de un patrocinador ya
            guardado; si tampoco, None (se dibuja uno de ejemplo
            marcado EJEMPLO). Devuelve (imagen PIL o None, bool
            de si es un logo de verdad)."""
            ruta = ent_logo.get().strip()
            if not (ruta and os.path.isfile(ruta)):
                ruta = ""
                for pat in cargar_patrocinios():
                    if pat.get("logo") and os.path.isfile(pat["logo"]):
                        ruta = pat["logo"]
                        break
            if ruta != preview["logo_ruta"]:
                preview["logo_ruta"] = ruta
                preview["logo_img"] = None
                if ruta:
                    try:
                        from PIL import Image
                        with Image.open(ruta) as im:
                            preview["logo_img"] = im.convert("RGBA")
                    except Exception:
                        preview["logo_img"] = None
            return preview["logo_img"], bool(ruta)

        def _tick_preview():
            if not preview["vivo"]:
                return
            try:
                if not win.winfo_exists():
                    preview["vivo"] = False
                    return
            except Exception:
                preview["vivo"] = False
                return
            try:
                from PIL import ImageTk
                anim = ("cintillo" if var_cintillo_txt.get()
                        else "suave")
                logo_img, propio = _logo_para_preview()
                nombre = ent_nombre.get().strip()
                if not nombre:
                    pats = cargar_patrocinios()
                    nombre = pats[0].get("nombre", "") if pats else ""
                try:
                    _rot = float(var_rotar.get())
                except (TypeError, ValueError):
                    _rot = 5.0
                frame = frame_preview_patrocinio(
                    anim, var_pos.get(),
                    time.monotonic() - preview["t0"],
                    logo_img=logo_img,
                    nombre=nombre or "Patrocinador",
                    es_ejemplo=not propio,
                    pos_libre=(preview["pos_libre"]
                               if var_pos.get() == "libre" else None),
                    anim_entrada=var_ent.get(),
                    anim_salida=var_sal.get(),
                    logos=_logos_cintillo_pil() or None,
                    rotar_seg=_rot)
                preview["foto"] = ImageTk.PhotoImage(frame)
                lbl_preview.config(image=preview["foto"])
                if var_pos.get() == "libre" and preview["pos_libre"]:
                    _fx, _fy = preview["pos_libre"]
                    lbl_preview_txt.config(
                        text=f"Posición libre: {int(_fx * 100)}% · "
                             f"{int(_fy * 100)}% — arrastra el logo "
                             f"con el mouse y ahí saldrá en el clip.")
                else:
                    lbl_preview_txt.config(
                        text=("Previsualización con el logo elegido. "
                              "Puedes arrastrarlo con el mouse."
                              if propio else
                              "Previsualización con un logo de "
                              "EJEMPLO: elige el logo del "
                              "patrocinador y se verá ese."))
            except Exception:
                pass
            try:
                win.after(120, _tick_preview)
            except Exception:
                preview["vivo"] = False

        win.after(150, _tick_preview)

        # 1.28: ARRASTRAR EL LOGO CON EL MOUSE sobre la
        # previsualización — queda en posición libre (fracciones
        # del cuadro) y así mismo sale en el clip exportado. Al
        # soltar, si hay un patrocinador elegido en la lista, su
        # posición guardada se actualiza al momento.
        def _arrastrar(evento, guardar=False):
            try:
                w = max(1, lbl_preview.winfo_width())
                h = max(1, lbl_preview.winfo_height())
                fx = min(1.0, max(0.0, evento.x / w))
                fy = min(1.0, max(0.0, evento.y / h))
            except Exception:
                return
            preview["pos_libre"] = (fx, fy)
            if var_pos.get() != "libre":
                var_pos.set("libre")
            if guardar:
                sel = lista.curselection()
                if sel and sel[0] < len(nombres_en_lista):
                    pats = cargar_patrocinios()
                    for pat in pats:
                        if pat.get("nombre") == \
                                nombres_en_lista[sel[0]]:
                            pat["pos_x"] = round(fx, 4)
                            pat["pos_y"] = round(fy, 4)
                            pat["posicion"] = "libre"
                            break
                    guardar_patrocinios(pats)

        lbl_preview.bind("<ButtonPress-1>",
                         lambda e: _arrastrar(e))
        lbl_preview.bind("<B1-Motion>", lambda e: _arrastrar(e))
        lbl_preview.bind("<ButtonRelease-1>",
                         lambda e: _arrastrar(e, guardar=True))

        def _cargar_en_formulario(evento=None):
            """Al elegir un patrocinador guardado, su configuración
            completa baja al formulario (biblioteca reusable)."""
            sel = lista.curselection()
            if not sel or sel[0] >= len(nombres_en_lista):
                return
            pat = None
            for p in cargar_patrocinios():
                if p.get("nombre") == nombres_en_lista[sel[0]]:
                    pat = p
                    break
            if not pat:
                return
            ent_nombre.delete(0, "end")
            ent_nombre.insert(0, pat.get("nombre", ""))
            ent_enlace.delete(0, "end")
            ent_enlace.insert(0, pat.get("enlace", ""))
            ent_logo.delete(0, "end")
            ent_logo.insert(0, pat.get("logo", ""))
            var_ent.set(pat.get("anim_entrada") or "aparecer")
            var_sal.set(pat.get("anim_salida") or "desvanecer")
            var_cintillo_txt.set(
                str(pat.get("animacion", "")).lower() == "cintillo")
            if pat.get("pos_x") is not None \
                    and pat.get("pos_y") is not None:
                preview["pos_libre"] = (float(pat["pos_x"]),
                                        float(pat["pos_y"]))
                var_pos.set("libre")
            else:
                preview["pos_libre"] = None
                var_pos.set(pat.get("posicion", "abajo-derecha"))
            var_seg.set(pat.get("segundos", 5))
            var_rep.set(pat.get("repetir", 0))
            var_enclips.set(bool(pat.get("en_clips", True)))
            cintillo_imgs.clear()
            cintillo_imgs.extend(
                r for r in (pat.get("logos") or [])
                if r and os.path.isfile(r))
            var_rotar.set(str(pat.get("rotar_seg", 5)))
            _refrescar_cintillo()
            preview["logo_ruta"] = None  # fuerza recargar el logo

        lista.bind("<<ListboxSelect>>", _cargar_en_formulario)

        _ANIM_POR_TEXTO = {
            "Suave (aparece y desaparece poco a poco)": "suave",
            "Desliza desde una esquina": "desliza",
            "De izquierda a derecha": "izquierda",
            "Sube y se va": "sube",
            "Zoom (entra agrandándose)": "zoom",
            "Sin animación (fijo mientras dura)": "fijo",
            "Cintillo de texto (abajo, cruzando la pantalla)": "cintillo",
        }

        def agregar():
            try:
                _fx = _fy = None
                if var_pos.get() == "libre" and preview["pos_libre"]:
                    _fx, _fy = preview["pos_libre"]
                try:
                    _rot = int(float(var_rotar.get()))
                except (TypeError, ValueError):
                    _rot = 5
                agregar_patrocinador(
                    ent_nombre.get(), ent_enlace.get(),
                    logo=ent_logo.get(),
                    animacion=("cintillo" if var_cintillo_txt.get()
                               else "suave"),
                    posicion=var_pos.get(),
                    segundos=var_seg.get(), repetir=var_rep.get(),
                    en_clips=var_enclips.get(),
                    logos=list(cintillo_imgs), rotar_seg=_rot,
                    anim_entrada=var_ent.get(),
                    anim_salida=var_sal.get(),
                    pos_x=_fx, pos_y=_fy)
            except ValueError as e:
                messagebox.showerror("Patrocinios", str(e))
                return
            registrar_evento("patrocinador_agregado",
                             ent_nombre.get().strip())
            ent_nombre.delete(0, "end")
            ent_enlace.delete(0, "end")
            ent_logo.delete(0, "end")
            cintillo_imgs.clear()
            _refrescar_cintillo()
            refrescar()

        def eliminar():
            sel = lista.curselection()
            if not sel or sel[0] >= len(nombres_en_lista):
                messagebox.showinfo(
                    "Patrocinios",
                    "Elige primero un patrocinador de la lista.")
                return
            if eliminar_patrocinador(nombres_en_lista[sel[0]]):
                refrescar()

        fila_botones = tk.Frame(cuerpo, bg=BG)
        fila_botones.pack(fill="x", padx=16, pady=10)
        tk.Button(fila_botones, text="Agregar", bg=AZUL, fg=SOBRE_AZUL,
                  relief="flat", font=("Segoe UI", 10, "bold"),
                  command=agregar).pack(side="left")
        tk.Button(fila_botones, text="Eliminar", bg=PANEL, fg=TEXTO,
                  relief="flat", font=("Segoe UI", 10),
                  command=eliminar).pack(side="left", padx=8)
        refrescar()

    def _abrir_config(self):
        win = tk.Toplevel(self)
        win.title("Configuración")
        win.configure(bg=BG)
        win.geometry("470x700")
        # Scroll de ventana (1.30): el contenido va en un
        # marco desplazable con barra y rueda, para que
        # nada quede inalcanzable en ventanas medianas
        # (la misma enfermedad que Mis clips).
        _cont_cfg = tk.Frame(win, bg=BG)
        _cont_cfg.pack(fill="both", expand=True)
        _cv_cfg = tk.Canvas(_cont_cfg, bg=BG,
                           highlightthickness=0,
                           yscrollincrement=12)
        _sb_cfg = tk.Scrollbar(_cont_cfg, orient="vertical",
                              command=_cv_cfg.yview)
        _cv_cfg.configure(yscrollcommand=_sb_cfg.set)
        _sb_cfg.pack(side="right", fill="y")
        _cv_cfg.pack(side="left", fill="both", expand=True)
        cuerpo_cfg = tk.Frame(_cv_cfg, bg=BG)
        _vw_cfg = _cv_cfg.create_window((0, 0),
                                      window=cuerpo_cfg,
                                      anchor="nw")
        cuerpo_cfg.bind(
            "<Configure>",
            lambda e: _cv_cfg.configure(
                scrollregion=_cv_cfg.bbox("all")))
        _cv_cfg.bind(
            "<Configure>",
            lambda e: _cv_cfg.itemconfigure(_vw_cfg,
                                           width=e.width))
        self._registrar_rueda(cuerpo_cfg, _cv_cfg)
        self._registrar_rueda(_cv_cfg, _cv_cfg)
        win.bind("<Destroy>", lambda e: (
            self._rueda_mapa.pop(cuerpo_cfg, None),
            self._rueda_mapa.pop(_cv_cfg, None)), add="+")
        tk.Label(cuerpo_cfg, text="⚙ Configuración", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=16, pady=12)
        tk.Label(cuerpo_cfg, text="Carpeta donde se guardan las descargas y los clips:",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 10)).pack(anchor="w", padx=16)
        fila = tk.Frame(cuerpo_cfg, bg=BG)
        fila.pack(fill="x", padx=16, pady=4)
        tk.Button(fila, text="Elegir carpeta", bg=PANEL, fg=TEXTO, relief="flat",
                  command=lambda: [self._elegir_carpeta(),
                                   win.after(300, lambda: lbl.config(
                                       text=self.carpeta_base)
                                       if win.winfo_exists() else None)]
                  ).pack(side="left")
        lbl = tk.Label(fila, text=self.carpeta_base, bg=BG, fg=SUAVE,
                       font=("Segoe UI", 9))
        lbl.pack(side="left", padx=8)

        tk.Label(cuerpo_cfg, text="Inicio del programa:", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=16,
                                                     pady=(16, 2))
        var_win = tk.BooleanVar(value=self.iniciar_con_windows)
        var_min = tk.BooleanVar(value=self.iniciar_minimizado)

        def cambiar_inicio_windows():
            self.iniciar_con_windows = bool(var_win.get())
            try:
                self._guardar_config()
            except OSError:
                messagebox.showerror(
                    "Configuración",
                    "No se pudo guardar tu elección para la próxima vez.")
                return
            _aplicar_inicio_con_windows(self.iniciar_con_windows,
                                        self.iniciar_minimizado)

        def cambiar_inicio_minimizado():
            self.iniciar_minimizado = bool(var_min.get())
            try:
                self._guardar_config()
            except OSError:
                messagebox.showerror(
                    "Configuración",
                    "No se pudo guardar tu elección para la próxima vez.")
                return
            # Si el arranque con Windows ya está activo, se renueva la
            # entrada para que incluya (o quite) el arranque minimizado.
            if self.iniciar_con_windows:
                _aplicar_inicio_con_windows(True, self.iniciar_minimizado)

        tk.Checkbutton(cuerpo_cfg, text="Iniciar con Windows", variable=var_win,
                       command=cambiar_inicio_windows, bg=BG, fg=TEXTO,
                       selectcolor=PANEL, activebackground=BG,
                       activeforeground=TEXTO, font=("Segoe UI", 10),
                       anchor="w").pack(fill="x", padx=16)
        tk.Checkbutton(cuerpo_cfg, text="Iniciar minimizado", variable=var_min,
                       command=cambiar_inicio_minimizado, bg=BG, fg=TEXTO,
                       selectcolor=PANEL, activebackground=BG,
                       activeforeground=TEXTO, font=("Segoe UI", 10),
                       anchor="w").pack(fill="x", padx=16)

        tk.Label(cuerpo_cfg, text="Tema:", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=16,
                                                     pady=(16, 2))
        var_tema = tk.StringVar(value=self.config_datos.get("tema", "oscuro"))

        def cambiar_tema():
            self.config_datos["tema"] = var_tema.get()
            try:
                self._guardar_config()
            except OSError:
                messagebox.showerror(
                    "Configuración",
                    "No se pudo guardar tu elección para la próxima vez.")
                return
            messagebox.showinfo(
                "Configuración",
                "Tema guardado. Se aplica al cerrar y abrir de nuevo "
                "el programa.")

        fila_tema = tk.Frame(cuerpo_cfg, bg=BG)
        fila_tema.pack(anchor="w", padx=16)
        _combo_opciones(
            fila_tema, var_tema,
            [("Oscuro", "oscuro"), ("Claro", "claro")],
            width=10, font=("Segoe UI", 10),
            command=cambiar_tema).pack(side="left", padx=4)

        tk.Label(cuerpo_cfg, text="Correo del programa (contacto y soporte):",
                 bg=BG, fg=TEXTO, font=("Segoe UI", 11, "bold")).pack(
                     anchor="w", padx=16, pady=(16, 2))
        fila_correo = tk.Frame(cuerpo_cfg, bg=BG)
        fila_correo.pack(fill="x", padx=16)
        entrada_correo = tk.Entry(fila_correo, bg=PANEL, fg=TEXTO,
                                  insertbackground=TEXTO, relief="flat",
                                  font=("Segoe UI", 10))
        entrada_correo.insert(0, self.correo_programa)
        entrada_correo.pack(side="left", fill="x", expand=True, ipady=4)

        def guardar_correo():
            correo = entrada_correo.get().strip()
            if correo and not correo_simple_valido(correo):
                messagebox.showerror(
                    "Configuración",
                    "Ese correo no se ve válido. Revísalo: debe tener "
                    "@ y un punto, como nombre@correo.com.")
                return
            self.correo_programa = correo
            try:
                self._guardar_config()
            except OSError:
                messagebox.showerror(
                    "Configuración",
                    "No se pudo guardar el correo para la próxima vez.")
                return
            self.correo_label.config(text=self._texto_correo_soporte())
            messagebox.showinfo("Configuración",
                                "Correo del programa guardado.")

        tk.Button(fila_correo, text="Guardar", bg=PANEL, fg=TEXTO,
                  relief="flat", command=guardar_correo).pack(side="left",
                                                              padx=6, ipady=4)
        tk.Label(cuerpo_cfg, text="Es el correo oficial de ChipeoClip: se muestra "
                           "junto a la Licencia como correo de soporte.",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 9), wraplength=420,
                 justify="left").pack(anchor="w", padx=16, pady=(2, 0))

        tk.Label(cuerpo_cfg, text=f"Versión del programa: {VERSION}", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(14, 2))
        tk.Label(cuerpo_cfg, text="El programa se actualiza solo: si hay una versión "
                           "nueva, te avisa arriba con un botón para actualizar.",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 10), wraplength=420,
                 justify="left").pack(anchor="w", padx=16)
        # Ayuda para el error del DLL (1.17): texto corto y
        # honesto, sin prometer que desaparece (es un falso
        # positivo clásico de Defender con PyInstaller).
        tk.Label(cuerpo_cfg, text=AYUDA_ERROR_DLL,
                 bg=BG, fg=SUAVE, font=("Segoe UI", 9), wraplength=420,
                 justify="left").pack(anchor="w", padx=16, pady=(10, 0))

        # ---------- Tu computadora (1.18) ----------
        # La auto-optimización y la huella, VISTAS por el
        # usuario: cómo se ajustó el programa a su PC y cuál
        # es la huella de esta computadora (la que se dicta
        # para recibir una clave amarrada a esta PC).
        tk.Label(cuerpo_cfg, text="Tu computadora:", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 11, "bold")).pack(
                     anchor="w", padx=16, pady=(16, 2))
        _perfil_guardado = self.config_datos.get("perfil_pc") or {}
        lbl_perfil = tk.Label(
            win, text=_perfil_guardado.get(
                "resumen",
                "Todavía no se analizó esta computadora."),
            bg=BG, fg=SUAVE, font=("Segoe UI", 10), wraplength=420,
            justify="left")
        lbl_perfil.pack(anchor="w", padx=16)
        tk.Label(cuerpo_cfg, text=f"Huella de esta computadora: "
                           f"{huella_corta_local() or 'no se pudo leer'}",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 10),
                 wraplength=420, justify="left").pack(
                     anchor="w", padx=16, pady=(2, 0))
        tk.Label(cuerpo_cfg, text="Esa huella amarra tu licencia y tu "
                           "prueba gratis a ESTA computadora.",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 9),
                 wraplength=420, justify="left").pack(
                     anchor="w", padx=16)

        def reanalizar_pc():
            # 1.21: el análisis prueba encoders y puede tardar
            # segundos; antes corría EN el hilo de la ventana y
            # la congelaba hasta terminar. Ahora corre en un
            # hilo y la ventana solo espera el resultado con
            # after() desde su propio hilo.
            btn_reanalizar.config(state="disabled",
                                  text="Analizando…")
            resultado = {}

            def correr():
                resultado["perfil"] = \
                    self._aplicar_perfil_pc(forzar=True)

            threading.Thread(target=correr, daemon=True).start()

            def revisar():
                if "perfil" not in resultado:
                    win.after(200, revisar)
                    return
                btn_reanalizar.config(
                    state="normal",
                    text="⚡ Optimizar para esta computadora")
                perfil = resultado["perfil"]
                if perfil:
                    lbl_perfil.config(
                        text=perfil.get("resumen", ""))
                    messagebox.showinfo(
                        "Optimizar para esta computadora",
                        "Listo: el programa se ajustó a ESTA "
                        "computadora.\n\n"
                        + self._resumen_optimizacion(perfil))
                else:
                    messagebox.showerror(
                        "Configuración",
                        "No se pudo analizar esta computadora "
                        "ahora. El programa sigue con el ajuste "
                        "anterior.")

            win.after(200, revisar)

        btn_reanalizar = tk.Button(
            win, text="⚡ Optimizar para esta computadora",
            bg=PANEL, fg=TEXTO, relief="flat",
            font=("Segoe UI", 10), command=reanalizar_pc)
        btn_reanalizar.pack(anchor="w", padx=16, pady=(6, 0))

        # Limpiar todo (1.33): el LIMPIAR general vive
        # aquí — detiene todo y borra TODOS los clips y
        # TODAS las descargas, sin tocar la licencia ni la
        # configuración. Cada apartado tiene además su
        # propio 🧹 en su pantalla.
        tk.Label(cuerpo_cfg, text="Limpieza:", bg=BG,
                 fg=TEXTO,
                 font=("Segoe UI", 11, "bold")).pack(
                     anchor="w", padx=16, pady=(16, 2))
        tk.Label(cuerpo_cfg,
                 text="Detiene todo lo que esté corriendo "
                      "y borra todos los clips y todas las "
                      "descargas guardadas. Tu licencia y "
                      "tu configuración no se tocan.",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 10),
                 wraplength=400, justify="left").pack(
                     anchor="w", padx=16)
        tk.Button(cuerpo_cfg, text="🧹 Limpiar todo",
                  bg=PANEL, fg=TEXTO, relief="flat",
                  font=("Segoe UI", 11, "bold"),
                  command=lambda: self._limpiar_todo(
                      borrar_archivos=True)).pack(
                          anchor="w", padx=16, pady=(6, 0),
                          ipadx=10, ipady=3)
        tk.Button(cuerpo_cfg, text="Cerrar", bg=AZUL, fg=SOBRE_AZUL, relief="flat",
                  font=("Segoe UI", 10, "bold"),
                  command=win.destroy).pack(pady=16, ipadx=20)

    def _abrir_panel_dueno(self):
        """Panel del dueño (1.26, punto E): el espejo del
        de la web, con la actividad de ESTE programa en
        esta computadora — apartados abiertos, clips
        creados con su motivo, licencias activadas (solo
        el tipo y los últimos 4, nunca la llave completa)
        — y sus contadores. Solo lo abre la llave de
        dueño. La actividad de TODOS los usuarios en un
        solo panel necesita el registro central conectado
        con la cuenta del dueño; eso sigue pendiente y
        aquí no se finge."""
        if not licencia_guardada_es_dueno():
            self.estado.config(
                text="El Panel del dueño solo se abre con "
                     "la licencia de dueño.")
            return
        eventos = leer_historial()
        resumen = resumen_historial(eventos)
        clips_n = resumen["total_clips"]
        apartados = {}
        for e in eventos:
            if e.get("tipo") == "apartado_abierto":
                apartados[e.get("detalle", "")] = \
                    apartados.get(e.get("detalle", ""), 0) + 1
        licencias = [e for e in eventos
                     if e.get("tipo") == "licencia_activada"]
        motivos_n = {}
        for e in eventos:
            if e.get("tipo") == "envivo_clip":
                d = e.get("detalle", "")
                if "(" in d and ")" in d:
                    m = d[d.rfind("(") + 1:d.rfind(")")]
                    motivos_n[m] = motivos_n.get(m, 0) + 1
        win = tk.Toplevel(self)
        win.title("Panel del dueño")
        win.configure(bg=BG)
        win.geometry("720x640")
        tk.Label(win, text="📊 Panel del dueño", bg=BG,
                 fg=TEXTO, font=("Segoe UI", 14, "bold")).pack(
                     anchor="w", padx=16, pady=(12, 2))
        tk.Label(
            win,
            text="La actividad de este programa en esta "
                 "computadora. Para ver la de TODOS los "
                 "usuarios en un solo panel falta conectar "
                 "el registro central con tu cuenta.",
            bg=BG, fg=SUAVE, font=("Segoe UI", 10),
            wraplength=640, justify="left").pack(
                anchor="w", padx=16)
        filas = [
            ("🎬 Clips creados", str(clips_n)),
            ("📂 Apartados abiertos",
             str(sum(apartados.values()))),
            ("🔑 Licencias activadas", str(len(licencias))),
            ("📝 Eventos registrados", str(len(eventos))),
            ("💾 Clips guardados (Mis clips)",
             f"{len(cargar_mis_clips())} de "
             f"{tope_mis_clips()}"),
        ]
        if apartados:
            top = max(apartados, key=apartados.get)
            filas.append(("⭐ Apartado más usado",
                          f"{top} ({apartados[top]})"))
        if motivos_n:
            top_m = max(motivos_n, key=motivos_n.get)
            filas.append(("🏆 Motivo más repetido",
                          f"{top_m} ({motivos_n[top_m]})"))
        marco = tk.Frame(win, bg=BG)
        marco.pack(fill="x", padx=16, pady=10)
        for nombre_f, valor_f in filas:
            f = tk.Frame(marco, bg="#12204a")
            f.pack(fill="x", pady=3)
            tk.Label(f, text=nombre_f, bg="#12204a",
                     fg=TEXTO,
                     font=("Segoe UI", 11)).pack(
                         side="left", padx=10, pady=6)
            tk.Label(f, text=valor_f, bg="#12204a",
                     fg="#a3e635",
                     font=("Segoe UI", 11, "bold")).pack(
                         side="right", padx=10, pady=6)
        if licencias:
            tk.Label(win, text="Licencias activadas "
                               "(tipo ····últimos 4):",
                     bg=BG, fg=TEXTO,
                     font=("Segoe UI", 11, "bold")).pack(
                         anchor="w", padx=16, pady=(6, 2))
            for e in licencias[-5:]:
                tk.Label(
                    win,
                    text=f"• {e.get('fecha', '')[:16]}  "
                         f"{e.get('detalle', '')}",
                    bg=BG, fg=SUAVE,
                    font=("Segoe UI", 10)).pack(
                        anchor="w", padx=26)
        tk.Label(win, text="Actividad reciente:",
                 bg=BG, fg=TEXTO,
                 font=("Segoe UI", 11, "bold")).pack(
                     anchor="w", padx=16, pady=(10, 2))
        for e in eventos[-25:][::-1]:
            detalle_c = str(e.get("detalle", ""))
            if len(detalle_c) > 90:
                detalle_c = detalle_c[:90] + "…"
            tk.Label(
                win,
                text=f"{e.get('fecha', '')[:16]}  "
                     f"{e.get('tipo', '')}  {detalle_c}",
                bg=BG, fg=SUAVE, font=("Segoe UI", 9),
                justify="left").pack(anchor="w", padx=26)
        tk.Button(win, text="Cerrar", bg=AZUL,
                  fg=SOBRE_AZUL, relief="flat",
                  font=("Segoe UI", 10, "bold"),
                  command=win.destroy).pack(pady=12,
                                             ipadx=16,
                                             ipady=3)

    def _abrir_historial(self):
        win = tk.Toplevel(self)
        win.title("Historial")
        win.configure(bg=BG)
        win.geometry("560x560")
        tk.Label(win, text="📜 Historial", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=16,
                                                     pady=12)
        eventos = leer_historial()
        resumen = resumen_historial(eventos)
        tk.Label(win, text=f"Clips hechos en total: "
                           f"{resumen['total_clips']}",
                 bg=BG, fg=TEXTO, font=("Segoe UI", 11, "bold")).pack(
                     anchor="w", padx=16)
        ultimo_clip = resumen["ultimo_clip"]
        if ultimo_clip:
            nombre_clip = os.path.basename(ultimo_clip.get("detalle", ""))
            texto_clip = (f"Último clip: {ultimo_clip.get('fecha', '')} · "
                          f"{nombre_clip}")
        else:
            texto_clip = "Todavía no ha salido ningún clip."
        tk.Label(win, text=texto_clip, bg=BG, fg=SUAVE,
                 font=("Segoe UI", 10), wraplength=520,
                 justify="left").pack(anchor="w", padx=16)
        ultimo_trabajo = resumen["ultimo_trabajo"]
        if ultimo_trabajo:
            if ultimo_trabajo.get("tipo") == "trabajo_con_clip":
                texto_trabajo = (f"Último trabajo: CON clip · "
                                 f"{ultimo_trabajo.get('detalle', '')}")
            else:
                texto_trabajo = (f"Último trabajo: SIN clip · "
                                 f"{ultimo_trabajo.get('detalle', '')}")
        else:
            texto_trabajo = "Todavía no se ha hecho ningún trabajo."
        tk.Label(win, text=texto_trabajo, bg=BG, fg=SUAVE,
                 font=("Segoe UI", 10), wraplength=520,
                 justify="left").pack(anchor="w", padx=16, pady=(0, 8))
        lista = tk.Listbox(win, bg=PANEL, fg=TEXTO, relief="flat",
                           font=("Segoe UI", 9),
                           selectbackground=AZUL_OSCURO)
        lista.pack(fill="both", expand=True, padx=16)
        for evento in reversed(eventos):
            lista.insert("end", f"{evento.get('fecha', '')} · "
                                f"{evento.get('tipo', '')} · "
                                f"{evento.get('detalle', '')}")
        if not eventos:
            lista.insert("end", "El historial está vacío por ahora.")
        tk.Label(win, text="Este historial es de este programa en esta "
                           "computadora.", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=16, pady=8)
        tk.Button(win, text="Cerrar", bg=AZUL, fg=SOBRE_AZUL, relief="flat",
                  font=("Segoe UI", 10, "bold"),
                  command=win.destroy).pack(pady=(0, 12), ipadx=20)

    def _abrir_clientes(self):
        import datetime
        if not licencia_guardada_es_dueno():
            messagebox.showwarning(
                "Clientes",
                "El panel de Clientes es solo para el dueño del "
                "programa (la licencia de por vida). Con una licencia "
                "de cliente no se puede abrir.")
            return
        win = tk.Toplevel(self)
        win.title("Clientes")
        win.configure(bg=BG)
        win.geometry("640x800")
        # Scroll de ventana (1.30): el contenido va en un
        # marco desplazable con barra y rueda, para que
        # nada quede inalcanzable en ventanas medianas
        # (la misma enfermedad que Mis clips).
        _cont_cli = tk.Frame(win, bg=BG)
        _cont_cli.pack(fill="both", expand=True)
        _cv_cli = tk.Canvas(_cont_cli, bg=BG,
                           highlightthickness=0,
                           yscrollincrement=12)
        _sb_cli = tk.Scrollbar(_cont_cli, orient="vertical",
                              command=_cv_cli.yview)
        _cv_cli.configure(yscrollcommand=_sb_cli.set)
        _sb_cli.pack(side="right", fill="y")
        _cv_cli.pack(side="left", fill="both", expand=True)
        cuerpo_cli = tk.Frame(_cv_cli, bg=BG)
        _vw_cli = _cv_cli.create_window((0, 0),
                                      window=cuerpo_cli,
                                      anchor="nw")
        cuerpo_cli.bind(
            "<Configure>",
            lambda e: _cv_cli.configure(
                scrollregion=_cv_cli.bbox("all")))
        _cv_cli.bind(
            "<Configure>",
            lambda e: _cv_cli.itemconfigure(_vw_cli,
                                           width=e.width))
        self._registrar_rueda(cuerpo_cli, _cv_cli)
        self._registrar_rueda(_cv_cli, _cv_cli)
        win.bind("<Destroy>", lambda e: (
            self._rueda_mapa.pop(cuerpo_cli, None),
            self._rueda_mapa.pop(_cv_cli, None)), add="+")
        tk.Label(cuerpo_cli, text="👥 Clientes", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=16,
                                                     pady=12)
        lbl_resumen = tk.Label(cuerpo_cli, text="", bg=BG, fg=TEXTO,
                               font=("Segoe UI", 11, "bold"))
        lbl_resumen.pack(anchor="w", padx=16)
        tk.Label(cuerpo_cli, text="Resumen general de esta instalación:",
                 bg=BG, fg=AZUL, font=("Segoe UI", 10, "bold")).pack(
                     anchor="w", padx=16, pady=(6, 0))
        lbl_general = tk.Label(cuerpo_cli, text="", bg=BG, fg=SUAVE,
                               font=("Segoe UI", 10), wraplength=560,
                               justify="left")
        lbl_general.pack(anchor="w", padx=16)

        # ---------- Link de pago de PayPal (solo dueño, 1.22) -----
        # Área de pago: el dueño pega AQUÍ su link de pago
        # de PayPal Business; el botón «🛒 Comprar licencia»
        # del panel de Licencia lo abre. Vacío = la compra
        # en línea aún no está activa (nunca se inventa).
        tk.Label(cuerpo_cli, text="💳 Link de pago (PayPal)", bg=BG,
                 fg=TEXTO, font=("Segoe UI", 11, "bold")).pack(
                     anchor="w", padx=16, pady=(10, 2))
        tk.Label(cuerpo_cli, text="Pega tu link de pago de PayPal "
                           "Business: es el que abre el botón "
                           "«🛒 Comprar licencia». Sin pago "
                           "confirmado no se genera llave ni "
                           "se entrega la descarga.",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 9),
                 wraplength=560, justify="left").pack(
                     anchor="w", padx=16)
        fila_pago = tk.Frame(cuerpo_cli, bg=BG)
        fila_pago.pack(fill="x", padx=16, pady=(4, 0))
        ent_pago = tk.Entry(fila_pago, bg=PANEL, fg=TEXTO,
                            insertbackground=TEXTO, relief="flat",
                            font=("Segoe UI", 10))
        ent_pago.pack(side="left", fill="x", expand=True,
                      ipady=4)
        ent_pago.insert(
            0, self.config_datos.get("link_pago_paypal", ""))

        def guardar_link_pago():
            valor = ent_pago.get().strip()
            self.config_datos["link_pago_paypal"] = valor
            self._guardar_config()
            messagebox.showinfo(
                "Link de pago",
                "Link de pago guardado en esta computadora."
                if valor else
                "Link de pago borrado: el botón de comprar "
                "avisará que la compra es por el correo de "
                "soporte.")
        tk.Button(fila_pago, text="Guardar", bg=AZUL_OSCURO,
                  fg="white", relief="flat",
                  font=("Segoe UI", 10, "bold"),
                  command=guardar_link_pago).pack(
                      side="left", padx=(8, 0), ipadx=10,
                      ipady=3)

        # ---------- Generador de licencias (solo dueño, 1.13) ------
        # Esta ventana ya solo la abre el dueño; se refuerza con la
        # misma verificación antes de mostrar la sección.
        if licencia_guardada_es_dueno():
            tk.Label(cuerpo_cli, text="🎁 Generar licencia", bg=BG, fg=TEXTO,
                     font=("Segoe UI", 11, "bold")).pack(
                         anchor="w", padx=16, pady=(10, 2))
            fila_tipo = tk.Frame(cuerpo_cli, bg=BG)
            fila_tipo.pack(fill="x", padx=16)
            var_tipo_gen = tk.StringVar(value="licencia")
            _combo_opciones(
                fila_tipo, var_tipo_gen,
                [("Licencia ChipeoClip", "licencia"),
                 ("Fruti Novela", "fruti")],
                width=20, font=("Segoe UI", 10)).pack(side="left")
            # 1.18: el TIPO de licencia que se crea (rol) y la
            # huella de la computadora del cliente, si la clave
            # va amarrada a su PC.
            fila_rol = tk.Frame(cuerpo_cli, bg=BG)
            fila_rol.pack(fill="x", padx=16, pady=(4, 0))
            tk.Label(fila_rol, text="Tipo de licencia:", bg=BG,
                     fg=TEXTO, font=("Segoe UI", 10)).pack(
                         side="left")
            var_rol_gen = tk.StringVar(value="usuario")
            _combo_opciones(
                fila_rol, var_rol_gen,
                [("Usuario", "usuario"),
                 ("Administrador", "administrador"),
                 ("Dueño", "dueno")],
                width=16, font=("Segoe UI", 10)).pack(side="left",
                                                      padx=2)
            fila_huella = tk.Frame(cuerpo_cli, bg=BG)
            fila_huella.pack(fill="x", padx=16, pady=(4, 0))
            tk.Label(fila_huella,
                     text="Huella de la PC del cliente (opcional):",
                     bg=BG, fg=TEXTO,
                     font=("Segoe UI", 10)).pack(side="left")
            ent_huella_gen = tk.Entry(fila_huella, width=14,
                                      bg=PANEL, fg=TEXTO,
                                      insertbackground=TEXTO,
                                      relief="flat",
                                      font=("Segoe UI", 10))
            ent_huella_gen.pack(side="left", padx=(6, 2))
            tk.Label(fila_huella,
                     text="si la escribes, la clave solo sirve "
                          "en ESA computadora",
                     bg=BG, fg=SUAVE,
                     font=("Segoe UI", 9)).pack(side="left")
            fila_dias = tk.Frame(cuerpo_cli, bg=BG)
            fila_dias.pack(fill="x", padx=16, pady=(4, 0))
            tk.Label(fila_dias, text="Días de vigencia:", bg=BG,
                     fg=TEXTO, font=("Segoe UI", 10)).pack(side="left")
            var_dias_gen = tk.StringVar(value="30")
            _combo_opciones(
                fila_dias, var_dias_gen,
                [("7", "7"), ("30", "30"), ("90", "90"),
                 ("365", "365")],
                width=7, font=("Segoe UI", 10),
                formato_libre=lambda v: str(v)).pack(side="left",
                                                     padx=2)
            ent_dias_gen = tk.Entry(fila_dias, width=6, bg=PANEL,
                                    fg=TEXTO, insertbackground=TEXTO,
                                    relief="flat",
                                    font=("Segoe UI", 10))
            ent_dias_gen.pack(side="left", padx=(8, 2))
            tk.Label(fila_dias, text="u otro número de días", bg=BG,
                     fg=SUAVE, font=("Segoe UI", 9)).pack(side="left")
            ent_gen_nombre = tk.Entry(cuerpo_cli, bg=PANEL, fg=TEXTO,
                                      insertbackground=TEXTO,
                                      relief="flat",
                                      font=("Segoe UI", 10))
            ent_gen_nombre.pack(fill="x", padx=16, pady=(6, 0), ipady=4)
            tk.Label(cuerpo_cli, text="Nombre del cliente (opcional: si lo "
                               "escribes, la licencia queda registrada)",
                     bg=BG, fg=SUAVE, font=("Segoe UI", 9)).pack(
                         anchor="w", padx=16)
            ent_gen_correo = tk.Entry(cuerpo_cli, bg=PANEL, fg=TEXTO,
                                      insertbackground=TEXTO,
                                      relief="flat",
                                      font=("Segoe UI", 10))
            ent_gen_correo.pack(fill="x", padx=16, ipady=4)
            tk.Label(cuerpo_cli, text="Correo del cliente (opcional)",
                     bg=BG, fg=SUAVE, font=("Segoe UI", 9)).pack(
                         anchor="w", padx=16)
            lbl_clave_gen = tk.Label(cuerpo_cli, text="", bg=PANEL, fg=AZUL,
                                     font=("Consolas", 14, "bold"))
            lbl_clave_gen.pack(fill="x", padx=16, pady=(6, 0), ipady=6)
            clave_generada = {"valor": ""}

            def generar():
                txt_dias = ent_dias_gen.get().strip()
                if txt_dias:
                    try:
                        dias = int(txt_dias)
                    except ValueError:
                        messagebox.showerror(
                            "Generar licencia",
                            "El número de días debe ser un número "
                            "entero, como 7 o 15.")
                        return
                else:
                    dias = int(var_dias_gen.get())
                try:
                    nueva = generar_clave_con_dias(
                        dias, var_tipo_gen.get(),
                        rol=var_rol_gen.get(),
                        huella=ent_huella_gen.get().strip() or None)
                except ValueError as e:
                    messagebox.showerror("Generar licencia", str(e))
                    return
                clave_generada["valor"] = nueva
                lbl_clave_gen.config(text=nueva)
                nombre = ent_gen_nombre.get().strip()
                if nombre:
                    try:
                        registrar_licencia_generada(
                            nueva, nombre=nombre,
                            correo=ent_gen_correo.get())
                    except ValueError as e:
                        messagebox.showerror("Generar licencia",
                                             str(e))
                        return
                    registrar_evento(
                        "licencia_generada",
                        f"{nombre} · {dias} días · "
                        f"{var_tipo_gen.get()} · "
                        f"{var_rol_gen.get()}")
                    ent_gen_nombre.delete(0, "end")
                    ent_gen_correo.delete(0, "end")
                    refrescar()
                else:
                    registrar_evento(
                        "licencia_generada",
                        f"(sin registrar) · {dias} días · "
                        f"{var_tipo_gen.get()} · "
                        f"{var_rol_gen.get()}")

            def copiar_generada():
                if not clave_generada["valor"]:
                    messagebox.showinfo(
                        "Generar licencia",
                        "Primero genera una licencia y luego la "
                        "copias con este botón.")
                    return
                self.clipboard_clear()
                self.clipboard_append(clave_generada["valor"])
                messagebox.showinfo(
                    "Generar licencia",
                    "Clave copiada. Ya la puedes pegar para "
                    "mandársela al cliente.")

            fila_gen = tk.Frame(cuerpo_cli, bg=BG)
            fila_gen.pack(fill="x", padx=16, pady=(6, 2))
            tk.Button(fila_gen, text="🎁 Generar licencia", bg=AZUL,
                      fg=SOBRE_AZUL, relief="flat",
                      font=("Segoe UI", 10, "bold"),
                      command=generar).pack(side="left")
            tk.Button(fila_gen, text="Copiar clave", bg=PANEL,
                      fg=TEXTO, relief="flat", font=("Segoe UI", 10),
                      command=copiar_generada).pack(side="left", padx=8)

        lista = tk.Listbox(cuerpo_cli, bg=PANEL, fg=TEXTO, relief="flat",
                           font=("Segoe UI", 9),
                           selectbackground=AZUL_OSCURO)
        lista.pack(fill="both", expand=True, padx=16, pady=8)
        series_en_lista = []

        def refrescar():
            clientes = cargar_clientes()
            resumen = resumen_clientes(clientes)
            lbl_resumen.config(
                text=f"Clientes: {resumen['total']} · "
                     f"Licencia activa: {resumen['activos']} · "
                     f"Vencida: {resumen['vencidos']}")
            res_h = resumen_historial(leer_historial())
            ult = res_h["ultimo_clip"]
            if ult:
                txt_ult = (f"{ult.get('fecha', '')} · "
                           f"{os.path.basename(ult.get('detalle', ''))}")
            else:
                txt_ult = "todavía no ha salido ningún clip"
            lbl_general.config(
                text=f"Clips hechos en total: {res_h['total_clips']} · "
                     f"Último clip: {txt_ult}")
            lista.delete(0, "end")
            series_en_lista.clear()
            hoy = datetime.date.today()
            for c in clientes:
                est = estado_cliente(c, hoy)
                if est["vence"] is None:
                    vence_txt = "no vence"
                else:
                    vence_txt = (f"vence el {est['vence'].isoformat()} · "
                                 f"quedan {est['dias_restantes']} día(s)")
                estado_txt = "ACTIVA" if est["activa"] else "VENCIDA"
                # 1.18: aviso visible cuando le quedan 7 días
                # o menos, y el rol de la licencia del cliente.
                if est["activa"] and est["dias_restantes"] is not None \
                        and est["dias_restantes"] <= 7:
                    estado_txt += " · ⚠ POR VENCER"
                rol_txt = {"usuario": "Usuario",
                           "administrador": "Administrador",
                           "dueno": "Dueño"}.get(
                               c.get("rol") or
                               rol_de_la_clave(c.get("clave", "")),
                               "Usuario")
                lista.insert(
                    "end",
                    f"{c.get('nombre', '')} · {c.get('correo', '')} · "
                    f"serie {c.get('serie', '')} · {rol_txt} · desde "
                    f"{c.get('fecha_registro', '')} · {vence_txt} · "
                    f"{estado_txt}")
                series_en_lista.append(c.get("serie", ""))
            if not clientes:
                lista.insert("end", "Todavía no hay clientes registrados.")

        tk.Label(cuerpo_cli, text="Agregar cliente:", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=16,
                                                     pady=(4, 2))
        ent_nombre = tk.Entry(cuerpo_cli, bg=PANEL, fg=TEXTO,
                              insertbackground=TEXTO, relief="flat",
                              font=("Segoe UI", 10))
        ent_nombre.pack(fill="x", padx=16, ipady=4)
        tk.Label(cuerpo_cli, text="Nombre", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=16)
        ent_correo = tk.Entry(cuerpo_cli, bg=PANEL, fg=TEXTO,
                              insertbackground=TEXTO, relief="flat",
                              font=("Segoe UI", 10))
        ent_correo.pack(fill="x", padx=16, ipady=4)
        tk.Label(cuerpo_cli, text="Correo", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=16)
        ent_clave = tk.Entry(cuerpo_cli, bg=PANEL, fg=TEXTO,
                             insertbackground=TEXTO, relief="flat",
                             font=("Segoe UI", 10), show="•")
        ent_clave.pack(fill="x", padx=16, ipady=4)
        tk.Label(cuerpo_cli, text="Clave de licencia (CC-...)", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=16)

        def agregar():
            try:
                agregar_cliente(ent_nombre.get(), ent_clave.get(),
                                correo=ent_correo.get())
            except ValueError as e:
                messagebox.showerror("Clientes", str(e))
                return
            registrar_evento("cliente_agregado",
                             f"{ent_nombre.get().strip()} · "
                             f"{ent_correo.get().strip()}")
            ent_nombre.delete(0, "end")
            ent_correo.delete(0, "end")
            ent_clave.delete(0, "end")
            refrescar()

        def eliminar():
            sel = lista.curselection()
            if not sel or sel[0] >= len(series_en_lista):
                messagebox.showinfo("Clientes",
                                    "Elige primero un cliente de la lista.")
                return
            if eliminar_cliente(series_en_lista[sel[0]]):
                refrescar()

        def copiar_correos():
            texto = correos_de_clientes(cargar_clientes())
            if not texto:
                messagebox.showinfo("Clientes",
                                    "Ningún cliente tiene correo todavía.")
                return
            self.clipboard_clear()
            self.clipboard_append(texto)
            messagebox.showinfo(
                "Clientes",
                "Correos copiados. Ya los puedes pegar donde vayas a "
                "mandar la promoción.")

        fila_botones = tk.Frame(cuerpo_cli, bg=BG)
        fila_botones.pack(fill="x", padx=16, pady=10)
        tk.Button(fila_botones, text="Agregar cliente", bg=AZUL,
                  fg=SOBRE_AZUL, relief="flat", font=("Segoe UI", 10, "bold"),
                  command=agregar).pack(side="left")
        tk.Button(fila_botones, text="Eliminar cliente", bg=PANEL, fg=TEXTO,
                  relief="flat", font=("Segoe UI", 10),
                  command=eliminar).pack(side="left", padx=8)
        tk.Button(fila_botones, text="Copiar correos", bg=PANEL, fg=TEXTO,
                  relief="flat", font=("Segoe UI", 10),
                  command=copiar_correos).pack(side="left")
        tk.Label(cuerpo_cli, text="Nota honesta: este registro vive en esta "
                           "computadora. El estado de cada cliente se "
                           "calcula por la vigencia de su licencia (los "
                           "días que lleve su clave; el dueño no "
                           "vence); no es presencia en "
                           "tiempo real de otras computadoras.",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 9), wraplength=560,
                 justify="left").pack(anchor="w", padx=16, pady=(0, 10))
        refrescar()

    def _elegir_archivo(self):
        path = filedialog.askopenfilename(
            filetypes=[("Videos", "*.mp4 *.mkv *.mov *.webm"), ("Todos", "*.*")])
        if path:
            self.archivo_local = path
            self.link.delete(0, "end")
            self.link.insert(0, path)

    def _texto_correo_soporte(self):
        if self.correo_programa:
            return f"Soporte: {self.correo_programa}"
        return "Soporte: pon el correo del programa en ⚙ Configuración."

    def _guardar_config(self):
        """Guarda carpeta, opciones de inicio y tema en el config.json."""
        # El conteo de videos de hoy se refresca desde el archivo:
        # los hilos de trabajo lo actualizan por su cuenta y aquí
        # no se debe pisar con el valor viejo que trae la ventana.
        try:
            self.config_datos["uso_videos_dia"] = \
                cargar_config_datos()["uso_videos_dia"]
        except Exception:
            pass
        self.config_datos.update({
            "carpeta": self.carpeta_base,
            "iniciar_con_windows": bool(self.iniciar_con_windows),
            "iniciar_minimizado": bool(self.iniciar_minimizado),
            "correo_programa": self.correo_programa,
        })
        self.config_datos = guardar_config_datos(self.config_datos)

    def _cargar_config(self):
        # La configuración ya se leyó en __init__ (antes de construir la
        # ventana, por el tema); aquí solo se refleja la carpeta en la
        # etiqueta principal. Se conserva la compatibilidad con el
        # archivo viejo dentro de cargar_config_datos().
        self.carpeta_label.config(text=self.carpeta_base)

    def _elegir_carpeta(self):
        ruta = filedialog.askdirectory(title="Elige dónde se guardan las descargas y los clips")
        if ruta:
            self.carpeta_base = ruta
            self.carpeta_label.config(text=ruta)
            try:
                self._guardar_config()
            except OSError:
                messagebox.showerror(
                    "ChipeoClip",
                    "Se eligió la carpeta, pero no se pudo guardar la "
                    "elección para la próxima vez.")

    def _carpeta_descargas(self):
        return os.path.join(self.carpeta_base, "descargas")

    def _carpeta_clips(self):
        return os.path.join(self.carpeta_base, "clips")

    def _elegir_marca(self):
        path = filedialog.askopenfilename(
            filetypes=[("Imágenes sin fondo", "*.png *.webp"), ("Todos", "*.*")])
        if path:
            self.marca_path = path
            self.marca_label.config(text=os.path.basename(path))

    def _marca_tamano_cambio(self):
        """Guarda el tamaño de marca elegido (1.15) en la
        configuración para que quede para la próxima vez."""
        self.config_datos["marca_tamano"] = self.marca_tamano.get()
        self._guardar_config()

    def _texto_estilo_cambio(self, guardar=True):
        """Letras elegibles (1.22, punto G): aplica al
        motor la fuente, el tamaño y el color elegidos y
        los guarda en la configuración. «La de siempre»
        deja la fuente histórica del programa (DejaVu)."""
        fuente = self.texto_fuente.get()
        self.config_datos["texto_fuente"] = fuente
        self.config_datos["texto_tamano"] = \
            self.texto_tamano.get()
        self.config_datos["texto_color"] = \
            self.texto_color.get()
        # 1.26: el resalte del karaoke también se guarda y
        # se aplica (antes el motor lo traía fijo).
        self.config_datos["resalte_color"] = \
            self.resalte_color.get()
        clip_engine.fijar_estilo_texto(
            fuente=None if fuente == "La de siempre"
            else fuente,
            color=_COLORES_TEXTO.get(
                self.texto_color.get(), "&HFFFFFF"),
            escala=_TAMANOS_TEXTO.get(
                self.texto_tamano.get(), 1.0),
            resalte=_COLORES_RESALTE.get(
                self.resalte_color.get(), "&H00FFFF"))
        if guardar:
            self._guardar_config()

    def _encuadre_cambio(self):
        """Encuadre de los clips verticales (1.26): se
        guarda como preferencia de toda la app y queda en
        el estado del modo actual."""
        valor = self.encuadre.get()
        if valor not in _ENCUADRES:
            valor = "zoom"
        self.config_datos["encuadre"] = valor
        try:
            self._estado_modo(self.modo)["encuadre"] = valor
        except Exception:
            pass
        self._guardar_config()

    def _comprar_licencia(self):
        """Botón «🛒 Comprar licencia» (1.22, área de
        pago): abre el link de pago de PayPal que el dueño
        configuró en su panel de Clientes. Si todavía no
        hay link (su cuenta PayPal Business está pendiente
        de crear), se avisa claro y no se abre nada."""
        import webbrowser
        link = (self.config_datos.get("link_pago_paypal")
                or "").strip()
        if not link:
            messagebox.showinfo(
                "Comprar licencia",
                "La compra en línea se está preparando. "
                "Escríbenos al correo de soporte que sale "
                "bajo la Licencia y te vendemos tu llave "
                "directo.")
            return
        webbrowser.open(link)

    def _activar(self):
        clave = _limpiar_clave(self.clave.get())
        if not clave:
            messagebox.showinfo("Licencia", "Escribe tu clave de licencia.")
            return
        if not clave_valida(clave):
            messagebox.showerror("Licencia", "Esa clave no es válida. Revísala bien.")
            return
        # 1.18: una clave amarrada a la huella de OTRA
        # computadora no se activa en esta.
        if not clave_amarrada_a_esta_pc(clave):
            messagebox.showerror(
                "Licencia",
                "Esta clave es para otra computadora: está "
                "amarrada a la huella de la PC de su dueño y en "
                "esta no sirve. Pide tu clave para esta "
                "computadora.")
            registrar_evento(
                "licencia_rechazada_huella",
                f"{rol_de_la_clave(clave)} ····{clave[-4:]}")
            return
        import datetime
        hoy = datetime.date.today()
        try:
            os.makedirs(os.path.expanduser("~/ChipeoClip"), exist_ok=True)
            with open(ARCHIVO_LICENCIA, "w", encoding="utf-8") as f:
                f.write(f"{clave}|{hoy.isoformat()}")
        except OSError:
            messagebox.showerror(
                "Licencia",
                "La clave es válida, pero no se pudo guardar en esta "
                "computadora. Inténtalo de nuevo.")
            return
        self.clave.delete(0, "end")
        self._refrescar_boton_clientes()
        self.lic_estado.config(text="Licencia activada ✓")
        self.lic_vence.config(text=texto_vigencia(clave, hoy))
        # 1.26 (punto E): al historial solo va el TIPO de
        # licencia y sus últimos 4 — nunca la llave
        # completa (el panel del dueño lo muestra así).
        registrar_evento(
            "licencia_activada",
            f"{rol_de_la_clave(clave)} ····{clave[-4:]}")
        messagebox.showinfo("Licencia", "¡Listo! Tu licencia quedó activada y oculta.")

    # ---------- 1.18: perfil de PC, huella y reposo ----------
    def _resumen_optimizacion(self, perfil):
        """Qué se aplicó al optimizar, en palabras claras
        (1.22, punto M): la gráfica o el procesador, los
        clips a la vez y el buffer del en vivo."""
        if not perfil:
            return ""
        etiqueta = perfil.get("encoder_etiqueta",
                              "tu computadora")
        return (
            f"• Video: {etiqueta} "
            f"({perfil.get('encoder_video', '')})\n"
            f"• Clips a la vez: "
            f"{perfil.get('clips_en_paralelo', 1)}\n"
            f"• Buffer del en vivo: "
            f"{perfil.get('buffer_minutos_en_vivo', 35)} minutos\n"
            f"• Nivel de esta computadora: "
            f"{perfil.get('nivel', '')}")

    def _optimizar_esta_pc(self):
        """Botón «⚡ Optimizar para esta computadora»
        (1.22, punto M): recalcula el perfil de ESTA PC
        (gráfica, procesador, RAM), lo APLICA y confirma
        en pantalla qué quedó aplicado. El análisis corre
        en un hilo (probar la gráfica tarda segundos) y el
        resultado se recoge con after() desde el hilo de
        la ventana, como manda la lección de la 1.20."""
        btn = getattr(self, "btn_optimizar", None)
        if btn is not None:
            try:
                btn.config(state="disabled",
                           text="⚡ Analizando tu computadora…")
            except Exception:
                pass
        resultado = {}

        def correr():
            resultado["perfil"] = \
                self._aplicar_perfil_pc(forzar=True)

        threading.Thread(target=correr, daemon=True).start()

        def revisar():
            if "perfil" not in resultado:
                self.after(200, revisar)
                return
            if btn is not None:
                try:
                    btn.config(
                        state="normal",
                        text="⚡ Optimizar para esta "
                             "computadora")
                except Exception:
                    pass
            perfil = resultado["perfil"]
            if perfil:
                messagebox.showinfo(
                    "Optimizar para esta computadora",
                    "Listo: el programa se ajustó a ESTA "
                    "computadora.\n\n"
                    + self._resumen_optimizacion(perfil))
            else:
                messagebox.showerror(
                    "Optimizar para esta computadora",
                    "No se pudo analizar esta computadora "
                    "ahora. El programa sigue con el ajuste "
                    "anterior.")

        self.after(200, revisar)

    def _aplicar_perfil_pc(self, forzar=False):
        """Auto-optimización (1.18): analiza ESTA computadora
        (o reutiliza el perfil guardado si el hardware no
        cambió), lo guarda en la configuración y se lo pasa al
        motor de clips. Corre en un hilo porque la detección
        prueba la gráfica de verdad y puede tardar unos
        segundos; el programa abre sin esperar. Devuelve el
        perfil aplicado o None."""
        if optimizador_pc is None:
            return None

        def trabajo():
            try:
                guardado = None if forzar else \
                    self.config_datos.get("perfil_pc")
                perfil, _cambio = optimizador_pc.perfil_si_cambio(
                    guardado)
                clip_engine.aplicar_perfil(perfil)
                self.config_datos["perfil_pc"] = perfil
                try:
                    self._guardar_config()
                except Exception:
                    pass
                registrar_evento(
                    "perfil_pc",
                    f"{perfil.get('nivel')} · "
                    f"{perfil.get('encoder_video')}")
                # 1.21: NADA de after() desde este hilo (puede
                # bloquearse para siempre, la lección de la
                # 1.20): el aviso va por la cola que la ventana
                # ya revisa en su hilo.
                try:
                    self._avisos_cola.put(
                        "Tu computadora quedó analizada: "
                        + str(perfil.get("resumen", "")))
                except Exception:
                    pass
                return perfil
            except Exception as e:
                # 1.21: que un fallo del análisis NO sea en
                # silencio: queda el motivo en el historial.
                try:
                    registrar_evento("perfil_pc_error", str(e))
                except Exception:
                    pass
                return None

        if forzar:
            return trabajo()
        threading.Thread(target=trabajo, daemon=True).start()
        return None

    def _registrar_pc_huella(self):
        """Registro por huella (1.18): deja constancia de la
        computadora donde está instalado el programa
        (registro_pc.json) y del evento en el historial. En un
        hilo y sin lanzar nunca: si algo falla, el programa
        abre igual."""
        if seguridad_pc is None:
            return

        def trabajo():
            try:
                registro = seguridad_pc.registrar_esta_pc()
                if registro:
                    registrar_evento(
                        "registro_pc",
                        f"huella {registro.get('huella_corta', '')}")
            except Exception:
                pass

        threading.Thread(target=trabajo, daemon=True).start()

    def _avisar_vencimiento_proximo(self):
        """Alerta de 7 días (1.18): si a la licencia guardada
        le quedan 7 días o menos, se avisa al abrir: queda
        escrito bajo la Licencia y sale un mensaje una vez."""
        try:
            alerta = alerta_vencimiento()
        except Exception:
            alerta = None
        if not alerta:
            return
        dias = alerta["dias_restantes"]
        if dias == 0:
            texto = "⚠ Tu licencia vence HOY."
        elif dias == 1:
            texto = "⚠ Tu licencia vence mañana."
        else:
            texto = f"⚠ Tu licencia vence en {dias} días."
        try:
            self.lic_vence.config(text=texto, fg="#f87171")
        except Exception:
            pass
        registrar_evento("alerta_vencimiento", texto)
        self.after(800, lambda: messagebox.showwarning(
            "Licencia por vencer",
            texto + "\n\nRenuévala a tiempo para que el "
                    "programa no te pase a la versión gratis."))

    def _marcar_actividad(self, _evento=None):
        self._ultima_actividad = time.monotonic()

    def _hay_trabajo_activo(self):
        """True si algún modo está trabajando ahora (hilo vivo
        o monitor de en vivo corriendo)."""
        try:
            for est in self.modos_estado.values():
                hilo = est.get("hilo")
                if hilo is not None and hilo.is_alive():
                    return True
                stop = est.get("stop_event")
                hilo_live = est.get("hilo_live")
                if hilo_live is not None and hilo_live.is_alive():
                    return True
                if stop is not None and not stop.is_set() and \
                        est.get("live_activo"):
                    return True
        except Exception:
            pass
        return False

    def _vigilar_reposo(self):
        """Actualización automática EN REPOSO (1.18): cada
        minuto se revisa; si el programa lleva 10 minutos o
        más abierto sin actividad del usuario y sin trabajos
        en curso, y hay una versión nueva, se actualiza solo
        (una vez por sesión y versión). En modo prueba (no
        .exe) no instala nada, como el actualizador de
        siempre."""
        try:
            if not self._reposo_ya_actualizo:
                inactivo = time.monotonic() - self._ultima_actividad
                if inactivo >= 600 and not self._hay_trabajo_activo():
                    def revisar():
                        try:
                            with urllib.request.urlopen(
                                    URL_VERSION, timeout=10) as r:
                                remota = r.read().decode(
                                    "utf-8").strip()
                        except Exception:
                            return
                        if remota and _version_mayor(remota, VERSION):
                            self._reposo_ya_actualizo = True
                            registrar_evento(
                                "actualizacion_reposo",
                                f"Reposo: actualizando solo a la "
                                f"{remota}")
                            self.after(0, self._actualizar)
                    threading.Thread(target=revisar,
                                     daemon=True).start()
        except Exception:
            pass
        try:
            self.after(60000, self._vigilar_reposo)
        except Exception:
            pass

    def _revisar_actualizacion(self, manual=False):
        try:
            with urllib.request.urlopen(URL_VERSION, timeout=10) as r:
                remota = r.read().decode("utf-8").strip()
        except Exception:
            if manual:
                self.after(0, lambda: messagebox.showerror(
                    "Update", "No se pudo buscar actualizaciones. "
                              "Revisa tu internet."))
            return
        if remota and _version_mayor(remota, VERSION):
            self.after(0, lambda: self.banner_update.pack(fill="x", pady=(0, 8)))
            if manual:
                self.after(0, lambda: self.estado.config(
                    text=f"Hay una actualización: la versión {remota}. "
                         "Actualizando…"))
                self.after(100, self._actualizar)
        elif manual:
            self.after(0, lambda: messagebox.showinfo(
                "Update", f"Ya tienes la última versión ({VERSION})."))

    def _texto_descarga(self, texto):
        """Pinta el avance de la actualización en el banner (y
        en la línea de estado, que siempre se ve). Se llama solo
        desde el hilo principal (vía after)."""
        try:
            self.banner_label.config(text=texto)
        except Exception:
            pass
        try:
            self.estado.config(text=texto)
        except Exception:
            pass

    def _actualizar(self):
        if not getattr(sys, "frozen", False):
            messagebox.showinfo("Actualizar", "Estás corriendo el programa en modo "
                                              "prueba; la actualización automática "
                                              "funciona en el .exe instalado.")
            return
        # Candado de instancia única (1.24). Causa raíz del
        # bucle de consolas que vio el dueño probando el
        # salto 1.22→1.23: _actualizar NO tenía ninguna
        # guarda y lo pueden disparar tres caminos (el
        # botón del banner, la revisión manual y el
        # vigilante de reposo); cada disparo escribía el
        # MISMO .bat y lanzaba su propio cmd, y cada .bat
        # que terminaba relanzaba el .exe mientras otro
        # seguía esperando → consolas que se cerraban y
        # abrían otra vez. Ahora: una sola actualización
        # en curso, marcada con un archivo de bloqueo en
        # TEMP (PID + hora); el .bat borra el bloqueo al
        # terminar, y un bloqueo de más de 10 minutos se
        # considera abandonado (p. ej. se apagó la PC).
        lock_upd = os.path.join(os.environ.get("TEMP", "."),
                                "chipeo_update.lock")
        if getattr(self, "_actualizando", False):
            self._texto_descarga(
                "Ya hay una actualización en curso; "
                "espera a que termine…")
            return
        try:
            if os.path.isfile(lock_upd):
                with open(lock_upd, encoding="utf-8") as f:
                    _partes = f.read().split()
                _t_lock = float(_partes[1]) if len(_partes) > 1 \
                    else 0
                if time.time() - _t_lock < 600:
                    self._texto_descarga(
                        "Ya hay una actualización en curso; "
                        "espera a que termine…")
                    registrar_evento(
                        "actualizacion",
                        "Actualización duplicada bloqueada "
                        "por el candado (1.24).")
                    return
        except Exception:
            pass
        self._actualizando = True
        try:
            with open(lock_upd, "w", encoding="utf-8") as f:
                f.write(f"{os.getpid()} {time.time():.0f}")
        except Exception:
            pass
        self._texto_descarga(
            "Descargando actualización… 0% · no cierres el programa.")

        def reportar(texto):
            self.after(0, lambda: self._texto_descarga(texto))

        def trabajo():
            try:
                destino_tmp = os.path.join(os.environ.get("TEMP", "."),
                                           "ChipeoClip_nuevo.exe")
                # Descarga verificada: se comprueba que el archivo bajó
                # COMPLETO antes de reemplazar el programa. Si la descarga
                # se corta, no se toca el exe bueno (eso causaba el error
                # "Failed to load Python DLL" de la 1.7).
                # 1.17: el tamaño esperado se pregunta PRIMERO al asset
                # de la release (HEAD: su Content-Length real), no solo
                # al chorro de la descarga; si el tamaño final no cuadra
                # EXACTO con ese, NO se instala nada y se avisa que la
                # descarga salió incompleta (y que revise el antivirus).
                esperado_release = 0
                try:
                    req_head = urllib.request.Request(
                        URL_EXE_NUEVO, method="HEAD",
                        headers={"User-Agent": "ChipeoClip"})
                    with urllib.request.urlopen(req_head,
                                                timeout=30) as rh:
                        cl = rh.headers.get("Content-Length")
                        esperado_release = int(cl) if cl else 0
                except Exception:
                    esperado_release = 0
                # 1.31: la actualización baja con VARIAS
                # conexiones a la vez (rangos en paralelo): el
                # .exe pesa ~250 MB y con una sola conexión el
                # servidor frena la descarga (la queja del
                # dueño: «apenas usa el 15%»). Si los rangos
                # fallan o el servidor no los acepta, se cae a
                # la descarga de una conexión de siempre, y la
                # verificación de tamaño exacto de abajo sigue
                # mandando igual que antes.
                _est_desc = {"esperado": esperado_release,
                             "ultimo_pct": -1, "ultimo_mb": -1}

                def reportar_bytes(bajados):
                    esperado_d = _est_desc["esperado"]
                    if esperado_d:
                        pct = int(bajados * 100 / esperado_d)
                        if pct != _est_desc["ultimo_pct"]:
                            # 1.25 (punto 10): el % de la
                            # actualización también sube de
                            # 1 en 1: se reporta cada entero
                            # entre el último mostrado y el
                            # nuevo.
                            for x in range(
                                    _est_desc["ultimo_pct"] + 1,
                                    pct + 1):
                                reportar(
                                    f"Descargando "
                                    f"actualización… "
                                    f"{x}% "
                                    f"({bajados // 1048576} de "
                                    f"{esperado_d // 1048576} MB) "
                                    f"· no cierres el programa.")
                            _est_desc["ultimo_pct"] = pct
                    else:
                        # Sin Content-Length no hay %: se
                        # avisan los MB bajados.
                        mb = bajados // 1048576
                        if mb != _est_desc["ultimo_mb"]:
                            _est_desc["ultimo_mb"] = mb
                            reportar(
                                f"Descargando actualización… "
                                f"{mb} MB bajados · no "
                                f"cierres el programa.")

                bajado_paralelo = False
                try:
                    bajado_paralelo = _descargar_con_rangos(
                        URL_EXE_NUEVO, destino_tmp,
                        esperado_release, reportar_bytes)
                except Exception:
                    bajado_paralelo = False
                if not bajado_paralelo:
                    # La descarga de siempre, una conexión
                    # (1.16: reporta su avance EN VIVO; antes
                    # el banner se quedaba en un texto fijo y
                    # el dueño lo veía "en cero").
                    req = urllib.request.Request(
                        URL_EXE_NUEVO,
                        headers={"User-Agent": "ChipeoClip"})
                    with urllib.request.urlopen(
                            req, timeout=120) as r:
                        esperado = r.headers.get("Content-Length")
                        esperado = int(esperado) if esperado else 0
                        if esperado_release:
                            esperado = esperado_release
                        _est_desc["esperado"] = esperado
                        bajados = 0
                        with open(destino_tmp, "wb") as f:
                            while True:
                                bloque = r.read(1024 * 256)
                                if not bloque:
                                    break
                                f.write(bloque)
                                bajados += len(bloque)
                                reportar_bytes(bajados)
                esperado = _est_desc["esperado"]
                real = os.path.getsize(destino_tmp)
                if esperado and real != esperado:
                    raise _DescargaIncompleta(
                        f"bajaron {real} bytes y el archivo completo "
                        f"es de {esperado} bytes")
                if real < 10_000_000:
                    raise _DescargaIncompleta(
                        "el archivo llegó demasiado pequeño")
                with open(destino_tmp, "rb") as f:
                    _magia = f.read(2)
                    # En Windows el programa válido empieza
                    # por MZ; en la prueba POSIX del
                    # actualizador, por la magia ELF.
                    if _magia != b"MZ" and not (
                            os.name != "nt"
                            and _magia == b"\x7fE"):
                        raise _DescargaIncompleta(
                            "el archivo descargado no es un programa "
                            "válido (no empieza por MZ)")
                actual = sys.executable
                # Datos del ciclo con TIEMPOS (1.26, caso
                # «DLL _MEI»): la carpeta temporal _MEI del
                # proceso que se va y el tamaño del exe
                # actual (para el respaldo y su verificación).
                mei_dir = getattr(sys, "_MEIPASS", "") or ""
                try:
                    tam_orig = os.path.getsize(actual)
                except OSError:
                    tam_orig = 0
                if os.name != "nt":
                    # PRUEBA POSIX del actualizador (1.26):
                    # el MISMO ciclo que el .bat de Windows,
                    # en shell — esperar a que muera el PID
                    # exacto Y a que su carpeta _MEI quede
                    # libre, margen de seguridad generoso,
                    # respaldo del exe actual, reemplazo
                    # verificado, relanzamiento ÚNICO con
                    # marca de arranque, un reintento y, si
                    # la nueva no levanta, REVERSA al
                    # respaldo (la anterior queda abierta).
                    carpeta_exe_p = os.path.dirname(
                        os.path.abspath(actual))
                    log_p = os.path.join(carpeta_exe_p,
                                         "actualizacion.log")
                    sh_p = os.path.join(
                        os.environ.get("TEMP", "."),
                        "chipeo_update.sh")
                    prep_p = actual + ".nuevo"
                    respaldo_p = actual + ".respaldo"
                    bandera_p = os.path.join(
                        carpeta_exe_p,
                        "actualizacion_en_curso.txt")
                    marca_p = os.path.join(
                        carpeta_exe_p, "actualizacion_ok.txt")
                    _lanzar = (
                        '  chmod +x "$DESTINO" 2>/dev/null; '
                        'env -i HOME="$HOME" PATH="$PATH" '
                        'DISPLAY="${DISPLAY:-}" '
                        'XAUTHORITY="${XAUTHORITY:-}" '
                        'TMPDIR="${TMPDIR:-/tmp}" '
                        'TEMP="${TEMP:-/tmp}" '
                        'LANG="${LANG:-C.UTF-8}" '
                        '"$DESTINO" >> "$LOG" 2>&1 &')
                    lineas_sh = [
                        "#!/bin/sh",
                        f'LOG="{log_p}"',
                        f'NUEVO="{destino_tmp}"',
                        f'DESTINO="{actual}"',
                        f'PREP="{prep_p}"',
                        f'RESPALDO="{respaldo_p}"',
                        f'BANDERA="{bandera_p}"',
                        f'MARCA="{marca_p}"',
                        f'MEI="{mei_dir}"',
                        f'LOCK="{lock_upd}"',
                        f"PIDVIEJO={os.getpid()}",
                        f"ESPERADO={real}",
                        f"ORIG={tam_orig}",
                        'lanzar() {',
                        _lanzar,
                        '}',
                        'proceso_vivo() {',
                        '  pgrep -f "$DESTINO" '
                        '>/dev/null 2>&1',
                        '}',
                        # Resultado del arranque (1.30):
                        # 0 = marca, 1 = MUERTO sin marca
                        # (10 s seguidos sin proceso),
                        # 2 = VIVO sin marca tras 5 min.
                        # Un proceso vivo jamás se mata:
                        # puede estar extrayendo todavía y
                        # matarlo a mitad de extracción era
                        # lo que producía el error de DLL.
                        'esperar_resultado() {',
                        '  w=0; muerto=0',
                        '  while [ "$w" -lt 300 ]; do',
                        '    if [ -f "$MARCA" ]; then '
                        'return 0; fi',
                        '    if proceso_vivo; then',
                        '      muerto=0',
                        '    else',
                        '      muerto=$((muerto+1))',
                        '      if [ "$muerto" -ge 10 ]; '
                        'then return 1; fi',
                        '    fi',
                        '    w=$((w+1)); sleep 1',
                        '  done',
                        '  if [ -f "$MARCA" ]; then '
                        'return 0; fi',
                        '  if proceso_vivo; then '
                        'return 2; fi',
                        '  return 1',
                        '}',
                        'tam() { stat -c%s "$1" 2>/dev/null '
                        '|| echo 0; }',
                        'echo "" >> "$LOG"',
                        'echo "[upd] Actualizando ChipeoClip '
                        '(actualizador 1.30)" >> "$LOG"',
                        "espera=0",
                        'while kill -0 "$PIDVIEJO" '
                        '2>/dev/null; do',
                        "  espera=$((espera+1))",
                        '  if [ "$espera" -ge 90 ]; then '
                        'break; fi',
                        "  sleep 1",
                        "done",
                        'echo "[upd] El programa viejo ya no '
                        'esta corriendo" >> "$LOG"',
                        # La carpeta _MEI del proceso viejo
                        # tiene que desaparecer ANTES de
                        # relanzar: si el exe nuevo arranca
                        # mientras el cargador anterior aún
                        # limpia su temporal, la extracción
                        # choca y Windows enseña el error
                        # «Failed to load Python DLL»
                        # (caso DLL _MEI del dueño).
                        'if [ -n "$MEI" ]; then',
                        "  m=0",
                        '  while [ -d "$MEI" ] && '
                        '[ "$m" -lt 120 ]; do',
                        # Borrarla es la prueba real de
                        # que está libre (1.30).
                        '    rm -rf "$MEI" 2>/dev/null',
                        "    m=$((m+1)); sleep 1",
                        "  done",
                        '  echo "[upd] Carpeta temporal '
                        'anterior libre (tras ${m}s)" '
                        '>> "$LOG"',
                        "fi",
                        # Margen de seguridad GENEROSO: el
                        # dueño comprobó que con tiempo de
                        # por medio la actualización pasa;
                        # el relanzamiento inmediato era el
                        # que chocaba.
                        "sleep 20",
                        'echo "[upd] Espera de seguridad '
                        'completada (20s)" >> "$LOG"',
                        # Respaldo verificado del exe actual:
                        # sin respaldo no hay reemplazo.
                        'cp -f "$DESTINO" "$RESPALDO" '
                        '2>>"$LOG"',
                        'if [ "$(tam "$RESPALDO")" != '
                        '"$ORIG" ]; then',
                        '  echo "[upd] No se pudo respaldar '
                        'el exe actual: no se toca nada y '
                        'se abre el de antes" >> "$LOG"',
                        '  rm -f "$LOCK"',
                        "  lanzar",
                        "  exit 1",
                        "fi",
                        "intentos=0",
                        "ok=0",
                        'while [ "$intentos" -lt 30 ]; do',
                        "  intentos=$((intentos+1))",
                        '  cp -f "$NUEVO" "$PREP" 2>>"$LOG"',
                        '  if [ "$(tam "$PREP")" = '
                        '"$ESPERADO" ]; then',
                        '    if mv -f "$PREP" "$DESTINO" '
                        '2>>"$LOG"; then',
                        '      if [ "$(tam "$DESTINO")" = '
                        '"$ESPERADO" ]; then ok=1; break; '
                        'fi',
                        "    fi",
                        "  fi",
                        "  sleep 2",
                        "done",
                        'rm -f "$LOCK"',
                        'if [ "$ok" != "1" ]; then',
                        '  echo "[upd] FALLO instalando: se '
                        'abre el programa de antes" '
                        '>> "$LOG"',
                        '  rm -f "$PREP"',
                        "  lanzar",
                        "  exit 1",
                        "fi",
                        'rm -f "$NUEVO" "$MARCA"',
                        'echo ok > "$BANDERA"',
                        'echo "[upd] Version nueva instalada: '
                        'se abre (arranque 1)" >> "$LOG"',
                        "lanzar",
                        "esperar_resultado",
                        "r=$?",
                        'if [ "$r" = "0" ]; then',
                        '  rm -f "$MARCA" "$BANDERA" '
                        '"$RESPALDO"',
                        '  echo "[upd] Actualizacion '
                        'verificada: la version nueva abrio '
                        'bien" >> "$LOG"',
                        "  exit 0",
                        "fi",
                        'if [ "$r" = "2" ]; then',
                        '  echo "[upd] La version nueva sigue '
                        'viva sin confirmar tras 5 min: no se '
                        'toca (matarla a mitad de arranque '
                        'producia el error de DLL)" '
                        '>> "$LOG"',
                        "  exit 0",
                        "fi",
                        # MURIÓ sin confirmar (el caso del
                        # error de DLL al arrancar): se
                        # borran las temporales que dejó y
                        # se reintenta UNA vez. Sin pkill:
                        # el proceso ya está muerto.
                        'echo "[upd] La version nueva murio '
                        'sin confirmar: limpieza y reintento" '
                        '>> "$LOG"',
                        'for d in "${TMPDIR:-/tmp}"/_MEI*; '
                        'do',
                        '  rm -rf "$d" 2>/dev/null',
                        "done",
                        "sleep 10",
                        "lanzar",
                        "esperar_resultado",
                        "r=$?",
                        'if [ "$r" = "0" ]; then',
                        '  rm -f "$MARCA" "$BANDERA" '
                        '"$RESPALDO"',
                        '  echo "[upd] Actualizacion '
                        'verificada en el reintento" '
                        '>> "$LOG"',
                        "  exit 0",
                        "fi",
                        'if [ "$r" = "2" ]; then',
                        '  echo "[upd] La version nueva sigue '
                        'viva sin confirmar tras 5 min: no se '
                        'toca" >> "$LOG"',
                        "  exit 0",
                        "fi",
                        # REVERSA: murió las dos veces — se
                        # restaura el respaldo y la versión
                        # anterior queda abierta, intacta.
                        'echo "[upd] REVERSA: la version '
                        'nueva no abrio; se vuelve a la '
                        'anterior" >> "$LOG"',
                        "sleep 2",
                        'cp -f "$RESPALDO" "$DESTINO" '
                        '2>>"$LOG"',
                        'rm -f "$BANDERA" "$MARCA"',
                        "lanzar",
                        'rm -f "$RESPALDO"',
                        'echo "[upd] Version anterior '
                        'restaurada y abierta" >> "$LOG"',
                        "exit 1",
                        "",
                    ]
                    with open(sh_p, "w", encoding="utf-8",
                              newline="\n") as f:
                        f.write("\n".join(lineas_sh))
                    reportar("Instalando la actualización…")
                    proc_upd = subprocess.Popen(
                        ["sh", sh_p],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        close_fds=True, start_new_session=True)
                    try:
                        clip_engine.excluir_proceso(proc_upd.pid)
                    except Exception:
                        pass
                    registrar_evento(
                        "actualizacion",
                        "Actualizador POSIX (prueba del ciclo) "
                        f"lanzado (PID {proc_upd.pid}).")
                    self.after(600, self._cerrar_y_destruir)
                    return
                # Actualizador REHECHO (1.22). Falla real del
                # dueño con el salto 1.20→1.21: «se cerró y se
                # quedó cerrado». Causas raíz encontradas al
                # revisar el flujo completo:
                # 1) El .bat nacía con un Popen común (solo
                #    CREATE_NO_WINDOW): quedaba atado a la
                #    sesión del programa que se cerraba.
                # 2) Sus esperas usaban `timeout /t`, que SIN
                #    consola falla al instante («Input
                #    redirection is not supported»): los 30
                #    reintentos del move se quemaban en
                #    SEGUNDOS, mientras el cierre LIMPIO de
                #    la 1.20 (esperar hilos + matar hijos)
                #    tardaba varios segundos en soltar el
                #    .exe. Resultado: el .bat llegaba a su
                #    camino de FALLO — que NO reabría el
                #    programa — antes de que el .exe quedara
                #    libre. Cerrado y sin reabrir.
                # Ahora: el .bat nace sin consola visible y
                # su PID queda EXCLUIDO del cierre limpio
                # (clip_engine.excluir_proceso): nada del
                # cierre lo puede matar. (En la 1.24 se
                # quitó DETACHED_PROCESS: con esa bandera
                # Windows le daba a cmd una consola NUEVA y
                # visible — la de la foto del dueño — y se
                # pasó a CREATE_NO_WINDOW a secas; también
                # se agregó el candado de instancia única y
                # la espera por PID exacto, ver más abajo.)
                # El .bat: (a) espera EN BUCLE con tasklist a
                # que el proceso viejo desaparezca de verdad
                # (las esperas son con `ping`, que funciona
                # sin consola); (b) COPIA el nuevo a un
                # archivo de preparación junto al destino y
                # verifica su tamaño, reintentando hasta 30
                # veces; recién entonces lo mueve sobre el
                # destino y verifica el tamaño final; (c)
                # deja CADA paso en actualizacion.log; y
                # (d) RELANZA SIEMPRE: si la copia o el
                # reemplazo fallan tras los reintentos,
                # reabre el programa de antes (que nunca se
                # tocó: la copia no lo pisa) y deja el motivo
                # en el log. Nunca más un usuario sin
                # programa abierto tras actualizar.
                carpeta_exe = os.path.dirname(os.path.abspath(actual))
                log = os.path.join(carpeta_exe, "actualizacion.log")
                bat = os.path.join(os.environ.get("TEMP", "."),
                                   "chipeo_update.bat")
                nombre_exe = os.path.basename(actual)
                prep = actual + ".nuevo"
                respaldo = actual + ".respaldo"
                # 1.28 (falla EN VIVO del dueño: «actualiza
                # pero no abre solo»): la bandera y la marca
                # viven junto al exe que de verdad va a
                # quedar abierto. Si este proceso aún no
                # corre desde la ruta fija, al abrirse se
                # instala solo y se relanza DESDE AHÍ — la
                # marca tiene que esperarlo en esa carpeta:
                # si quedara junto a la copia suelta, la
                # versión nueva abriría bien pero el
                # actualizador nunca vería la marca, la
                # mataría creyendo que falló y tras la
                # reversa el programa no se reabriría solo.
                carpeta_marca = carpeta_exe
                try:
                    _fijo = ruta_exe_instalado()
                    if necesita_instalarse(actual, _fijo):
                        carpeta_marca = os.path.dirname(_fijo)
                except Exception:
                    pass
                bandera = os.path.join(
                    carpeta_marca,
                    "actualizacion_en_curso.txt")
                marca = os.path.join(
                    carpeta_marca, "actualizacion_ok.txt")
                lineas = [
                    "@echo off",
                    "setlocal EnableDelayedExpansion",
                    f'set "LOG={log}"',
                    f'set "NUEVO={destino_tmp}"',
                    f'set "DESTINO={actual}"',
                    f'set "PREP={prep}"',
                    f'set "RESPALDO={respaldo}"',
                    f'set "BANDERA={bandera}"',
                    f'set "MARCA={marca}"',
                    f'set "DIRMARCA={carpeta_marca}"',
                    f'set "CARPETA={carpeta_exe}"',
                    f'set "MEI={mei_dir}"',
                    f'set "NOMBRE={nombre_exe}"',
                    f'set "LOCK={lock_upd}"',
                    f'set "PIDVIEJO={os.getpid()}"',
                    f"set ESPERADO={real}",
                    f"set ORIG={tam_orig}",
                    'echo. >> "%LOG%"',
                    'echo [%date% %time%] Actualizando ChipeoClip '
                    '(actualizador 1.30) >> "%LOG%"',
                    "set /a espera=0",
                    ":esperar_cierre",
                    'tasklist /fi "PID eq %PIDVIEJO%" /nh 2>nul '
                    '| find /i "%NOMBRE%" >nul',
                    "if errorlevel 1 goto esperar_mei",
                    "set /a espera+=1",
                    "if !espera! GEQ 90 goto esperar_mei",
                    "ping -n 2 127.0.0.1 >nul",
                    "goto esperar_cierre",
                    ":esperar_mei",
                    'echo [%date% %time%] El programa viejo ya '
                    'no esta corriendo >> "%LOG%"',
                    'if "%MEI%"=="" goto margen',
                    "set /a m=0",
                    ":esperar_mei_bucle",
                    'if not exist "%MEI%" goto mei_libre',
                    # Prueba REAL de liberación (1.30):
                    # intentar BORRAR la carpeta vieja;
                    # si Windows la deja borrar, está
                    # libre de verdad — no es un tiempo
                    # fijo a ciegas.
                    'rd /s /q "%MEI%" 2>nul',
                    'if not exist "%MEI%" goto mei_libre',
                    "set /a m+=1",
                    "if !m! GEQ 120 goto mei_libre",
                    "ping -n 2 127.0.0.1 >nul",
                    "goto esperar_mei_bucle",
                    ":mei_libre",
                    'echo [%date% %time%] Carpeta temporal '
                    'anterior libre (tras !m!s) >> "%LOG%"',
                    ":margen",
                    # Margen de seguridad GENEROSO (caso DLL
                    # _MEI): el dueño comprobó que con tiempo
                    # de por medio la actualización pasa; el
                    # relanzamiento inmediato era el que
                    # chocaba con la limpieza del _MEI.
                    "ping -n 21 127.0.0.1 >nul",
                    'echo [%date% %time%] Espera de seguridad '
                    'completada (20s) >> "%LOG%"',
                    ":respaldo",
                    'copy /y "%DESTINO%" "%RESPALDO%" '
                    '>> "%LOG%" 2>&1',
                    "if errorlevel 1 goto relanzar_viejo",
                    'for %%A in ("%RESPALDO%") do '
                    'set "TAMR=%%~zA"',
                    'if not "!TAMR!"=="%ORIG%" '
                    'goto relanzar_viejo',
                    "set /a intentos=0",
                    ":reintentar",
                    "set /a intentos+=1",
                    'copy /y "%NUEVO%" "%PREP%" >> "%LOG%" 2>&1',
                    "if errorlevel 1 goto copia_mala",
                    'for %%A in ("%PREP%") do set "REAL=%%~zA"',
                    'if "!REAL!"=="%ESPERADO%" goto instalar',
                    'echo [%date% %time%] Intento !intentos!: '
                    'la copia salio incompleta (!REAL! de '
                    '%ESPERADO% bytes) >> "%LOG%"',
                    ":copia_mala",
                    "if !intentos! GEQ 30 goto relanzar_viejo",
                    "ping -n 3 127.0.0.1 >nul",
                    "goto reintentar",
                    ":instalar",
                    'move /y "%PREP%" "%DESTINO%" '
                    '>> "%LOG%" 2>&1',
                    "if errorlevel 1 goto instalar_malo",
                    'for %%A in ("%DESTINO%") do '
                    'set "REAL=%%~zA"',
                    'if "!REAL!"=="%ESPERADO%" goto bien',
                    ":instalar_malo",
                    "if !intentos! GEQ 30 goto relanzar_viejo",
                    "set /a intentos+=1",
                    "ping -n 3 127.0.0.1 >nul",
                    "goto instalar",
                    ":bien",
                    'del "%NUEVO%" 2>nul',
                    'del "%LOCK%" 2>nul',
                    'del "%MARCA%" 2>nul',
                    'if not exist "%DIRMARCA%" '
                    'mkdir "%DIRMARCA%" 2>nul',
                    'echo ok > "%BANDERA%"',
                    'echo [%date% %time%] Version nueva '
                    'instalada: se abre (arranque 1) '
                    '>> "%LOG%"',
                    'start "" /d "%CARPETA%" "%DESTINO%"',
                    # Verificación SIN MATAR (1.30): un
                    # proceso VIVO jamás se mata — la
                    # primera apertura de un exe de 250 MB
                    # extrae ~1 GB a la temporal y el
                    # antivirus lo revisa todo: puede
                    # tardar minutos en llegar a la marca.
                    # El diseño anterior lo mataba a los
                    # ~90 s creyéndolo colgado y relanzaba:
                    # la extracción muerta a mitad y el
                    # relanzamiento pisándose producían el
                    # «Failed to load Python DLL» (segunda
                    # vez en vivo, _MEI nuevo). Ahora: solo
                    # se pasa al reintento cuando el proceso
                    # se confirma MUERTO (10 s seguidos sin
                    # proceso y sin marca), y si sigue vivo
                    # tras 5 min no se toca.
                    "set /a v=0",
                    "set /a muerto=0",
                    ":verificar1",
                    'if exist "%MARCA%" goto confirmado',
                    'tasklist /fi "IMAGENAME eq %NOMBRE%" '
                    '/nh 2>nul | find /i "%NOMBRE%" >nul',
                    "if errorlevel 1 (set /a muerto+=1) "
                    "else (set /a muerto=0)",
                    "if !muerto! GEQ 10 goto reintento",
                    "set /a v+=1",
                    "if !v! GEQ 300 goto sigue_vivo",
                    "ping -n 2 127.0.0.1 >nul",
                    "goto verificar1",
                    ":reintento",
                    # El primer arranque MURIÓ sin
                    # confirmar (p. ej. el error de DLL al
                    # arrancar): se borran las carpetas
                    # temporales que dejó (borrarlas es la
                    # prueba de que están libres), se
                    # espera y se reintenta UNA vez. Sin
                    # taskkill: el proceso ya está muerto.
                    'echo [%date% %time%] La version nueva '
                    'murio sin confirmar: limpieza y '
                    'reintento >> "%LOG%"',
                    'for /d %%D in ("%TEMP%\\_MEI*") do '
                    'rd /s /q "%%D" 2>nul',
                    "ping -n 11 127.0.0.1 >nul",
                    'start "" /d "%CARPETA%" "%DESTINO%"',
                    "set /a v=0",
                    "set /a muerto=0",
                    ":verificar2",
                    'if exist "%MARCA%" goto confirmado',
                    'tasklist /fi "IMAGENAME eq %NOMBRE%" '
                    '/nh 2>nul | find /i "%NOMBRE%" >nul',
                    "if errorlevel 1 (set /a muerto+=1) "
                    "else (set /a muerto=0)",
                    "if !muerto! GEQ 10 goto reversa",
                    "set /a v+=1",
                    "if !v! GEQ 300 goto sigue_vivo",
                    "ping -n 2 127.0.0.1 >nul",
                    "goto verificar2",
                    ":sigue_vivo",
                    # Vivo tras 5 min sin marca: NO se
                    # toca — queda la versión nueva
                    # instalada, el proceso abierto o
                    # abriendo, y el respaldo conservado.
                    'echo [%date% %time%] La version nueva '
                    'sigue viva sin confirmar tras 5 min: '
                    'no se toca (matarla a mitad de '
                    'arranque producia el error de DLL) '
                    '>> "%LOG%"',
                    'del "%~f0"',
                    "exit /b 0",
                    ":confirmado",
                    'del "%MARCA%" 2>nul',
                    'del "%BANDERA%" 2>nul',
                    'del "%RESPALDO%" 2>nul',
                    'echo [%date% %time%] Actualizacion '
                    'verificada: la version nueva abrio bien '
                    '>> "%LOG%"',
                    'del "%~f0"',
                    "exit /b 0",
                    ":reversa",
                    # Ni reintentando levantó (confirmado
                    # muerto las dos veces): se restaura
                    # el respaldo y la versión anterior
                    # queda abierta, intacta. Sin
                    # taskkill: no hay proceso vivo.
                    'echo [%date% %time%] REVERSA: la version '
                    'nueva no abrio; se vuelve a la anterior '
                    '>> "%LOG%"',
                    "ping -n 3 127.0.0.1 >nul",
                    'copy /y "%RESPALDO%" "%DESTINO%" '
                    '>> "%LOG%" 2>&1',
                    'del "%BANDERA%" 2>nul',
                    'del "%MARCA%" 2>nul',
                    'start "" /d "%CARPETA%" "%DESTINO%"',
                    'del "%RESPALDO%" 2>nul',
                    'echo [%date% %time%] Version anterior '
                    'restaurada y abierta >> "%LOG%"',
                    'del "%~f0"',
                    "exit /b 1",
                    ":relanzar_viejo",
                    'echo [%date% %time%] FALLO: no se pudo '
                    'instalar tras !intentos! intentos; se '
                    'abre el programa de antes para no '
                    'dejarte sin programa. Revisa este log '
                    '>> "%LOG%"',
                    'del "%PREP%" 2>nul',
                    'del "%LOCK%" 2>nul',
                    'del "%BANDERA%" 2>nul',
                    'start "" /d "%CARPETA%" "%DESTINO%"',
                    'del "%~f0"',
                    "exit /b 1",
                    "",
                ]
                with open(bat, "w", encoding="utf-8", newline="") as f:
                    f.write("\r\n".join(lineas))
                # La descarga ya bajó completa y verificada: ahora
                # toca instalar (el .bat hace el reemplazo).
                reportar("Instalando la actualización…")
                flags_upd = 0
                if os.name == "nt":
                    # SIN DETACHED_PROCESS (corregido en
                    # 1.24): con esa bandera Windows le da a
                    # cmd.exe una consola NUEVA y VISIBLE
                    # (en Windows 11 la abre Windows
                    # Terminal, con la pestaña titulada con
                    # el comando en curso: la foto del dueño
                    # mostraba «find /i "ChipeoClip.exe"»),
                    # y CREATE_NO_WINDOW quedaba anulado.
                    # Como el programa es una app de ventana
                    # sin consola, CREATE_NO_WINDOW a secas
                    # hace que cmd nazca SIN consola alguna;
                    # y sobrevive al cierre del programa
                    # porque el cierre limpio solo mata los
                    # procesos registrados en el motor, y
                    # este PID queda excluido más abajo.
                    flags_upd = (
                        getattr(subprocess,
                                  "CREATE_NEW_PROCESS_GROUP",
                                  0x00000200)
                        | getattr(subprocess, "CREATE_NO_WINDOW",
                                  0x08000000))
                proc_upd = subprocess.Popen(
                    ["cmd", "/c", bat], creationflags=flags_upd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, close_fds=True)
                # El actualizador queda FUERA del cierre
                # limpio: _cerrar_todo mata los procesos
                # hijos registrados del motor, y este proceso
                # tiene que sobrevivir a ese cierre sí o sí.
                try:
                    clip_engine.excluir_proceso(proc_upd.pid)
                except Exception:
                    pass
                registrar_evento(
                    "actualizacion",
                    "Actualizador 1.30 lanzado sin ventana "
                    f"(PID {proc_upd.pid}); el .bat espera a "
                    "que muera este PID y se libere su "
                    "carpeta temporal, respalda el .exe, lo "
                    "reemplaza, reabre la versión nueva y "
                    "verifica que abra bien (si no abre, "
                    "reintenta y, si tampoco, vuelve solo a "
                    "la anterior; todo queda en "
                    "actualizacion.log).")
                # Un respiro para que el texto "Instalando…" se
                # alcance a ver antes de que el programa se
                # cierre; el cierre es el LIMPIO (1.20): mata
                # los procesos hijos antes de morir, para que
                # el .bat pueda reemplazar el .exe sin trabarse.
                self.after(600, self._cerrar_y_destruir)
            except _DescargaIncompleta as e:
                # Candado (1.24): la descarga falló y no se
                # lanzó ningún .bat: se libera para poder
                # reintentar.
                self._actualizando = False
                try:
                    os.remove(lock_upd)
                except Exception:
                    pass
                # 1.17: NO se instaló nada (el reemplazo nunca se
                # intentó): el programa sigue como estaba y el
                # aviso dice qué pasó y qué revisar, en español.
                mensaje = (
                    f"La actualización bajó INCOMPLETA ({e}).\n\n"
                    "No se instaló nada: tu programa sigue como "
                    "estaba.\n\n"
                    "Esto pasa cuando la descarga se corta o "
                    "cuando el ANTIVIRUS bloquea o borra el "
                    "archivo al bajarlo. Revisa tu conexión y tu "
                    "antivirus (permite el programa o agrega su "
                    "carpeta a las exclusiones) y vuelve a "
                    "intentarlo.")
                self.after(0, lambda: messagebox.showerror(
                    "Actualización incompleta", mensaje))
            except Exception as e:
                self._actualizando = False
                try:
                    os.remove(lock_upd)
                except Exception:
                    pass
                mensaje = f"No se pudo descargar la actualización: {e}"
                self.after(0, lambda: messagebox.showerror(
                    "Actualizar", mensaje))

        threading.Thread(target=trabajo, daemon=True).start()

    # ---------- Fruti Novela (módulo que se vende aparte) ----------
    def _cargar_frutinovela(self):
        import datetime
        self.fruti_activa = False
        try:
            if os.path.isfile(ARCHIVO_FRUTINOVELA):
                with open(ARCHIVO_FRUTINOVELA, encoding="utf-8") as f:
                    clave = f.read().strip()
                if clave_fruti_valida(clave):
                    self.fruti_activa = True
                    # 1.22 (auditoría): la clave de Fruti
                    # también VENCE: los días van codificados
                    # en ella y cuentan desde que se guardó
                    # el archivo de activación. Antes una
                    # clave de Fruti de 7 días quedaba activa
                    # para siempre. La del dueño no vence.
                    serie = clave.strip().upper().split("-")
                    es_dueno_fn = len(serie) == 3 and \
                        serie[1].startswith("DUENO")
                    if not es_dueno_fn:
                        fecha = datetime.date.fromtimestamp(
                            os.path.getmtime(ARCHIVO_FRUTINOVELA))
                        vence = fecha + datetime.timedelta(
                            days=dias_vigencia_de(clave))
                        if datetime.date.today() > vence:
                            self.fruti_activa = False
        except Exception:
            self.fruti_activa = False

    # ---------- Fruti Novela INTEGRADA (1.24, punto F) ----------
    # Antes Fruti Novela se abría como una VENTANA APARTE
    # (Toplevel) y el dueño lo rechazó: tiene que vivir en la
    # ventana principal, como un modo más, igual que Podcast,
    # Gamer o En vivo. Su panel se construye una vez dentro del
    # área principal (`main`); al entrar al modo se esconden
    # las filas del área de trabajo (guardando su empaque para
    # restaurarlas tal cual al salir) y se muestra el panel.
    # La llave propia y todas sus funciones quedan igual.
    def _construir_panel_fruti(self):
        panel = tk.Frame(self._main, bg=BG)
        self.panel_fruti = panel
        tk.Label(panel, text="🍓 Fruti Novela", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 16, "bold")).pack(
                     anchor="w", padx=16, pady=(14, 2))
        # 1.33: Fruti Novela lleva su propio 🧹, como cada
        # apartado: borra solo sus capítulos y descargas.
        tk.Button(panel, text="🧹 Limpiar", bg=PANEL,
                  fg=TEXTO, relief="flat",
                  font=("Segoe UI", 10),
                  command=lambda: self._limpiar_apartado(
                      "fotonovela", "Fruti Novela",
                      ["fotonovela", "frutinovela"])).pack(
                          anchor="w", padx=16, pady=(0, 4),
                          ipadx=8, ipady=2)

        # --- Vista de activación (sin llave todavía) ---
        vista_clave = tk.Frame(panel, bg=BG)
        self._fruti_vista_clave = vista_clave
        tk.Label(vista_clave,
                 text="Esta opción se compra aparte.\n"
                      "Si ya la compraste, escribe tu clave de "
                      "Fruti Novela:",
                 bg=BG, fg=SUAVE, justify="left").pack(
                     anchor="w", padx=16, pady=6)
        entrada = tk.Entry(vista_clave, show="•",
                           font=("Segoe UI", 12))
        entrada.pack(fill="x", padx=16, pady=6)
        self._fruti_entrada_clave = entrada

        def activar():
            clave = entrada.get().strip().upper()
            if not clave_fruti_valida(clave):
                messagebox.showerror("Fruti Novela",
                                     "Esa clave no sirve. Revísala.")
                return
            try:
                os.makedirs(os.path.dirname(ARCHIVO_FRUTINOVELA),
                            exist_ok=True)
                with open(ARCHIVO_FRUTINOVELA, "w",
                          encoding="utf-8") as f:
                    f.write(clave)
            except Exception:
                messagebox.showerror("Fruti Novela",
                                     "No se pudo guardar la clave.")
                return
            self.fruti_activa = True
            entrada.delete(0, "end")
            self._refrescar_panel_fruti()

        tk.Button(vista_clave, text="Activar Fruti Novela",
                  bg=AZUL, fg=SOBRE_AZUL,
                  font=("Segoe UI", 12, "bold"),
                  command=activar).pack(padx=16, pady=10)

        # --- Vista de creación (con la llave activa) ---
        vista_crear = tk.Frame(panel, bg=BG)
        self._fruti_vista_crear = vista_crear
        tk.Label(vista_crear,
                 text="El formato de las frutinovelas que "
                      "pegan, tal cual: capítulos de ~64 s en "
                      "8 escenas de ~8 s, gancho con el "
                      "conflicto en los primeros 3 s, giro al "
                      "60 %, final en silencio con "
                      "«Continuará…», subtítulos karaoke con "
                      "la palabra en amarillo, y personajes "
                      "3D de cuerpo completo con su fruta, "
                      "que se mueven, gesticulan y hablan "
                      "cada uno con su voz fija.",
                 bg=BG, fg=SUAVE, justify="left",
                 wraplength=500).pack(anchor="w", padx=16,
                                      pady=(2, 4))
        # --- IA de calidad (Pollinations) — 1.25, punto 13 ---
        # El dueño lo pidió integrado: cualquier usuario crea
        # su cuenta GRATIS de Pollinations, pega su clave aquí
        # y la Fruti Novela usa los modelos buenos (imagen y
        # video IA). Sin clave, el programa trabaja con la
        # calidad básica y este aviso lo dice claro. La clave
        # se guarda con Guardar en fruti_realista.json, que es
        # lo que fruti_engine lee (api_key / video_api_key).
        seccion_ia = tk.Frame(vista_crear, bg="#12204a")
        seccion_ia.pack(fill="x", padx=16, pady=(8, 4))
        tk.Label(seccion_ia, text="✨ IA de calidad (Pollinations)",
                 bg="#12204a", fg=TEXTO,
                 font=("Segoe UI", 12, "bold")).pack(
                     anchor="w", padx=10, pady=(8, 2))
        tk.Label(seccion_ia,
                 text="Con tu clave gratuita de Pollinations, "
                      "los personajes salen con la mejor "
                      "calidad y hasta en video con movimiento "
                      "real. Cada persona crea su cuenta gratis "
                      "y pega su propia clave, una sola vez.\n"
                      "Modelos modernos: el programa usa los "
                      "modelos actuales de tu cuenta — imagen "
                      "FLUX.2 Flex y video Wan 3.0 — no modelos "
                      "viejos.",
                 bg="#12204a", fg=SUAVE, justify="left",
                 wraplength=470).pack(anchor="w", padx=10)
        ia_estado = tk.Label(seccion_ia, text="", bg="#12204a",
                             fg=AZUL, font=("Segoe UI", 11, "bold"),
                             justify="left", wraplength=470)
        ia_estado.pack(anchor="w", padx=10, pady=(6, 2))
        self._fruti_ia_estado = ia_estado
        ia_entrada = tk.Entry(seccion_ia, show="•",
                              font=("Segoe UI", 12))
        ia_entrada.pack(fill="x", padx=10, pady=4)
        self._fruti_ia_entrada = ia_entrada
        fila_ia = tk.Frame(seccion_ia, bg="#12204a")
        fila_ia.pack(anchor="w", padx=10, pady=(2, 10))

        def ia_refrescar():
            if clave_pollinations_guardada():
                ia_estado.config(
                    text="✅ Ya tienes tu clave guardada: tu "
                         "Fruti Novela usa la IA de calidad.")
            else:
                ia_estado.config(
                    text="⚠️ Todavía no tienes clave guardada: "
                         "tu Fruti Novela trabaja con la "
                         "calidad básica.")

        self._fruti_ia_refrescar = ia_refrescar

        def ia_abrir_cuenta():
            import webbrowser
            webbrowser.open(URL_CUENTA_POLLINATIONS)

        def ia_guardar():
            clave = ia_entrada.get().strip()
            if not clave:
                messagebox.showerror(
                    "IA de calidad",
                    "Primero pega tu clave en la casilla.")
                return
            try:
                guardar_clave_pollinations(clave)
            except Exception:
                messagebox.showerror(
                    "IA de calidad",
                    "No se pudo guardar tu clave. Inténtalo "
                    "de nuevo.")
                return
            ia_entrada.delete(0, "end")
            ia_refrescar()
            messagebox.showinfo(
                "IA de calidad",
                "¡Clave guardada! Desde ahora tu Fruti "
                "Novela usa la IA de calidad de tu cuenta.")

        def ia_probar():
            clave = (ia_entrada.get().strip()
                     or clave_pollinations_guardada())
            ia_estado.config(text="Probando tu clave…")

            def trabajo():
                funciona, mensaje = probar_clave_pollinations(
                    clave)

                def ui():
                    ia_estado.config(text=mensaje)
                    if not funciona:
                        messagebox.showerror("IA de calidad",
                                             mensaje)
                try:
                    self.after(0, ui)
                except Exception:
                    pass
            threading.Thread(target=trabajo, daemon=True).start()

        tk.Button(fila_ia, text="Crear mi cuenta gratis",
                  bg=PANEL, fg=TEXTO, relief="flat",
                  font=("Segoe UI", 11),
                  command=ia_abrir_cuenta).pack(side="left",
                                                 ipadx=8, ipady=3)
        tk.Button(fila_ia, text="Guardar clave", bg=AZUL,
                  fg=SOBRE_AZUL, relief="flat",
                  font=("Segoe UI", 11, "bold"),
                  command=ia_guardar).pack(side="left", padx=8,
                                           ipadx=8, ipady=3)
        tk.Button(fila_ia, text="Probar clave", bg=PANEL,
                  fg=TEXTO, relief="flat",
                  font=("Segoe UI", 11),
                  command=ia_probar).pack(side="left",
                                          ipadx=8, ipady=3)
        ia_refrescar()

        tk.Label(vista_crear, text="¿Cuántos capítulos quieres?",
                 bg=BG, fg=TEXTO, font=("Segoe UI", 12)).pack(
                     anchor="w", padx=16, pady=6)
        capitulos = tk.Spinbox(vista_crear, from_=1, to=12,
                               width=6, font=("Segoe UI", 12))
        capitulos.pack(anchor="w", padx=16)
        self._fruti_capitulos = capitulos
        tk.Label(vista_crear, text="Calidad del video:",
                 bg=BG, fg=TEXTO, font=("Segoe UI", 12)).pack(
                     anchor="w", padx=16, pady=(12, 4))
        # Valor interno que entiende fruti_engine -> texto
        # para el usuario.
        calidades_fruti = [("720", "720 · Rápida"),
                           ("1080", "1080 · Vertical (Reels y Shorts)"),
                           ("2k", "2K · Más calidad, tarda más"),
                           ("4k", "4K · La mejor calidad, tarda mucho más")]
        calidad_fruti = tk.StringVar(value="1080")
        self._fruti_calidad = calidad_fruti
        fila_calidad = tk.Frame(vista_crear, bg=BG)
        fila_calidad.pack(anchor="w", padx=16)
        _combo_opciones(
            fila_calidad, calidad_fruti,
            [(texto, valor) for valor, texto in calidades_fruti],
            width=34, font=("Segoe UI", 11)).pack(anchor="w")
        tk.Label(vista_crear,
                 text="Pega o escribe tu guion aquí "
                      "(una línea por personaje, así: "
                      "FRESA: tu texto):",
                 bg=BG, fg=TEXTO, font=("Segoe UI", 12)).pack(
                     anchor="w", padx=16, pady=(12, 4))
        caja = tk.Text(vista_crear, height=12,
                       font=("Segoe UI", 11), wrap="word")
        caja.pack(fill="both", expand=True, padx=16)
        self._fruti_caja = caja
        estado_fruti = tk.Label(vista_crear, text="", bg=BG,
                                fg=AZUL,
                                font=("Segoe UI", 11, "bold"),
                                justify="left", wraplength=480)
        estado_fruti.pack(anchor="w", padx=16, pady=(8, 0))
        self._fruti_estado = estado_fruti

        # Entrega hilo→pantalla por COLA (como el resto del
        # programa desde la 1.20/1.22): el hilo de producción
        # SOLO deja funciones en la cola y el bombeo, que
        # corre en el hilo de la ventana principal, las
        # ejecuta. El bombeo vive mientras el panel está
        # visible.
        self._fruti_cola = queue.Queue()

        def _fruti_bombear():
            if not getattr(self, "_fruti_visible", False):
                return
            while True:
                try:
                    fn = self._fruti_cola.get_nowait()
                except queue.Empty:
                    break
                try:
                    fn()
                except Exception:
                    pass
            try:
                self.after(150, _fruti_bombear)
            except Exception:
                pass

        self._fruti_bombear = _fruti_bombear

        def crear():
            # Todo lo de la pantalla se lee aquí, en el hilo
            # principal.
            guion = caja.get("1.0", "end").strip()
            if not guion:
                messagebox.showerror(
                    "Fruti Novela",
                    "Primero pega o escribe tu guion.")
                return
            if fruti_engine is None:
                messagebox.showerror(
                    "Fruti Novela",
                    "Falta el motor de la Fruti Novela en este "
                    "programa. Actualiza ChipeoClip a la "
                    "última versión.")
                return
            try:
                _titulo, dialogos = fruti_engine.parse_guion(guion)
            except Exception:
                dialogos = []
            if not dialogos:
                messagebox.showerror(
                    "Fruti Novela",
                    "Tu guion no tiene líneas que el programa "
                    "entienda.\nEscribe una línea por "
                    "personaje, así:\n"
                    "FRESA: ¡Banana! ¡Te vi hablando con la "
                    "Piña!\n"
                    "BANANA: No es lo que tú crees...")
                return
            try:
                n = int(capitulos.get())
            except Exception:
                n = 3
            n = max(1, min(12, n))
            calidad = calidad_fruti.get()
            carpeta = os.path.join(self.carpeta_base,
                                   "fruti_novela")
            try:
                os.makedirs(carpeta, exist_ok=True)
                import datetime
                nombre = ("pedido_" +
                          datetime.datetime.now().strftime(
                              "%Y%m%d_%H%M%S") + ".txt")
                with open(os.path.join(carpeta, nombre), "w",
                          encoding="utf-8") as f:
                    f.write(f"Capítulos: {n}\nCalidad: "
                            f"{calidad}\n\nGUION:\n{guion}\n")
            except Exception:
                messagebox.showerror(
                    "Fruti Novela", "No se pudo guardar tu pedido.")
                return

            # El mismo tope diario de la versión gratis
            # aplica a los capítulos: cada capítulo cuenta
            # como un video.
            puede, info = puede_crear_video_hoy(self.config_datos)
            if not puede:
                registrar_evento(
                    "limite_dia_alcanzado",
                    f"Fruti Novela · versión gratis: "
                    f"{info['usados']}/{info['limite']} videos hoy")
                messagebox.showwarning(
                    "Límite de hoy",
                    "Llegaste al límite de hoy: la versión "
                    f"gratis deja crear hasta {info['limite']} "
                    "videos por día.\n\nVuelve mañana o activa "
                    "tu licencia para seguir creando sin "
                    "límite de videos por día.")
                return

            boton_crear.config(state="disabled")
            estado_fruti.config(text="Empezando la producción…")

            def _fruti_ui(fn):
                self._fruti_cola.put(fn)

            # Progreso de UNO EN UNO (regla del dueño): el
            # motor reporta el % de cada capítulo y aquí se
            # pasa por cada entero hasta el % global, sin
            # saltos, en la etiqueta del panel.
            ultimo_pct = [-1]

            def _reportar(pct):
                pct = max(0, min(100, int(pct)))

                def ui(pct=pct):
                    for v in range(ultimo_pct[0] + 1, pct + 1):
                        estado_fruti.config(
                            text="Produciendo tu Fruti "
                                 f"Novela… {v}%")
                    if pct > ultimo_pct[0]:
                        ultimo_pct[0] = pct

                _fruti_ui(ui)

            def trabajo():
                # Hilo de trabajo: NUNCA toca la pantalla
                # directamente; todo mensaje va por _fruti_ui.
                try:
                    guiones = dividir_guion_en_capitulos(guion, n)
                    hechos = []
                    for i, guion_cap in enumerate(guiones,
                                                  start=1):
                        _fruti_ui(lambda i=i: estado_fruti.config(
                            text=f"Produciendo capítulo {i} de "
                                 f"{n}… esto puede tardar unos "
                                 "minutos."))
                        salida = os.path.join(
                            carpeta, f"capitulo_{i}.mp4")
                        info = fruti_engine.producir_capitulo(
                            guion_cap, salida, calidad=calidad,
                            parte=i,
                            progreso=lambda p, i=i: _reportar(
                                ((i - 1) + p / 100.0) / n * 100))
                        hechos.append(info)
                        registrar_evento("fruti_capitulo", salida)
                        avisar_clip_listo(salida, "frutinovela")
                        registrar_video_creado_hoy()
                    nombres = "\n".join(
                        os.path.basename(h["salida"])
                        for h in hechos)
                    _fruti_ui(lambda: estado_fruti.config(
                        text="¡Listo! Tu Fruti Novela quedó "
                             "hecha."))
                    _fruti_ui(lambda: messagebox.showinfo(
                        "Fruti Novela",
                        f"¡Listo! Se produjeron {len(hechos)} "
                        f"capítulo(s) en vertical, listos para "
                        f"Instagram, TikTok, Facebook y "
                        f"YouTube.\n\n{nombres}\n\n"
                        f"Carpeta donde quedaron:\n{carpeta}"))
                except Exception as e:
                    detalle = str(e) or e.__class__.__name__
                    registrar_evento(
                        "error", f"Fruti Novela: {detalle}")
                    _fruti_ui(lambda: estado_fruti.config(
                        text="Hubo un problema; no se terminó "
                             "la producción."))
                    _fruti_ui(lambda: messagebox.showerror(
                        "Fruti Novela",
                        "No se pudo producir tu Fruti "
                        "Novela.\n\n"
                        f"Detalle: {detalle}\n\n"
                        "Revisa tu guion y tu conexión a "
                        "internet (las voces la necesitan) e "
                        "inténtalo de nuevo. El programa "
                        "sigue abierto."))
                finally:
                    _fruti_ui(lambda: boton_crear.config(
                        state="normal"))

            threading.Thread(target=trabajo, daemon=True).start()

        boton_crear = tk.Button(
            vista_crear, text="CREAR MI FRUTI NOVELA", bg=AZUL,
            fg=SOBRE_AZUL, font=("Segoe UI", 13, "bold"),
            command=crear)
        boton_crear.pack(padx=16, pady=12)
        self._fruti_boton_crear = boton_crear
        self._refrescar_panel_fruti()

    def _refrescar_panel_fruti(self):
        """Muestra la vista que toca dentro del panel: la de
        la clave si Fruti Novela no está activada, o la de
        crear si ya tiene su llave."""
        if getattr(self, "fruti_activa", False):
            self._fruti_vista_clave.pack_forget()
            self._fruti_vista_crear.pack(fill="both",
                                         expand=True)
        else:
            self._fruti_vista_crear.pack_forget()
            self._fruti_vista_clave.pack(fill="both",
                                         expand=True)

    def _entrar_fruti(self):
        """Entra al modo Fruti Novela DENTRO de la ventana
        principal: se guarda el empaque de todo lo que el
        área principal está mostrando y se cambia por el
        panel de Fruti Novela."""
        if getattr(self, "_fruti_visible", False):
            return
        # 1.33: la vista previa vive fuera del área con
        # scroll (fija arriba); al entrar a Fruti se esconde
        # a mano y _cambiar_modo la repone al volver a un
        # modo de trabajo.
        try:
            self.panel_vista.pack_forget()
        except Exception:
            pass
        try:
            self._guardar_estado_modo(self.modo)
        except Exception:
            pass
        if self.modo in MODOS_TRABAJO:
            self._fruti_modo_previo = self.modo
        esclavos = []
        for w in self._main.pack_slaves():
            if w is self.panel_fruti:
                continue
            try:
                info = dict(w.pack_info())
            except Exception:
                continue
            esclavos.append((w, info))
        self._fruti_esclavos = esclavos
        for w, _info in esclavos:
            try:
                w.pack_forget()
            except Exception:
                pass
        self.panel_fruti.pack(fill="both", expand=True)
        self.modo = "frutinovela"
        self._fruti_visible = True
        self._refrescar_panel_fruti()
        for m, b in self.botones_modo.items():
            try:
                b.config(bg=AZUL if m == "frutinovela" else PANEL,
                         fg=SOBRE_AZUL if m == "frutinovela"
                         else SUAVE)
            except Exception:
                pass
        self.estado.config(
            text="Fruti Novela: todo se hace aquí mismo, en "
                 "la ventana principal.")
        try:
            self.after(150, self._fruti_bombear)
        except Exception:
            pass

    def _salir_fruti(self):
        """Sale del modo Fruti Novela: el área principal
        vuelve EXACTAMENTE como estaba (mismo empaque de
        cada fila) y el modo anterior queda restaurado para
        que _cambiar_modo siga su curso normal."""
        if not getattr(self, "_fruti_visible", False):
            return
        self._fruti_visible = False
        try:
            self.panel_fruti.pack_forget()
        except Exception:
            pass
        for w, info in getattr(self, "_fruti_esclavos", []):
            try:
                datos = dict(info)
                master = datos.pop("in", None)
                if master is not None:
                    datos["in_"] = master
                datos.pop("after", None)
                datos.pop("before", None)
                w.pack(**datos)
            except Exception:
                try:
                    w.pack(fill="x")
                except Exception:
                    pass
        self._fruti_esclavos = []
        self.modo = getattr(self, "_fruti_modo_previo",
                            "normal")


    def _refrescar_boton_clientes(self):
        """Crea o quita el botón 👥 Clientes según la licencia
        guardada: el panel de clientes es SOLO para el dueño
        (licencia de por vida, serie DUENO). Con una licencia de
        cliente normal el botón ni siquiera se crea."""
        es_dueno = licencia_guardada_es_dueno()
        if es_dueno and self.boton_clientes is None:
            b = tk.Button(self._side, text="👥 Clientes", bg=PANEL,
                          fg=SUAVE, anchor="w", font=("Segoe UI", 11),
                          padx=16, pady=4, relief="flat",
                          activebackground=AZUL, activeforeground="white",
                          command=lambda: self._cambiar_modo("clientes"))
            b.pack(anchor="w", fill="x")
            self.boton_clientes = b
            self.botones_modo["clientes"] = b
        elif not es_dueno and self.boton_clientes is not None:
            self.boton_clientes.destroy()
            self.boton_clientes = None
            self.botones_modo.pop("clientes", None)
        # 1.26 (punto E): el Panel del dueño, también solo
        # con la llave de dueño, como en la web.
        if es_dueno and getattr(self, "boton_panel", None) is None:
            bp = tk.Button(self._side, text="📊 Panel del dueño",
                           bg=PANEL, fg=SUAVE, anchor="w",
                           font=("Segoe UI", 11), padx=16, pady=4,
                           relief="flat", activebackground=AZUL,
                           activeforeground="white",
                           command=lambda: self._cambiar_modo("panel"))
            bp.pack(anchor="w", fill="x")
            self.boton_panel = bp
            self.botones_modo["panel"] = bp
        elif not es_dueno and getattr(self, "boton_panel", None) is not None:
            self.boton_panel.destroy()
            self.boton_panel = None
            self.botones_modo.pop("panel", None)

    def _ia_revisar_hilo(self):
        """Revisa la IA en un hilo (1.25, punto 4): deja el
        modelo de caras bajado (233 KB, solo la primera
        vez), mira qué piezas cargaron y deja el texto en
        self._ia_texto_pendiente para que _vista_tick lo
        pinte en la barra lateral. Si algo falta, el texto
        dice QUÉ falta y por qué — nada de silencio."""
        texto = "🧠 La IA no pudo cargar en esta computadora."
        try:
            import ia_local
            try:
                ia_local.asegurar_modelo_caras()
            except Exception:
                pass
            est = ia_local.estado_ia()
            faltas = []
            if not est.get("ojos_motor"):
                faltas.append(
                    "los ojos no vinieron en este programa "
                    "(falta la librería de visión)")
            elif not est.get("ojos"):
                faltas.append(
                    "falta el modelo de caras y no se pudo "
                    "bajar (revisa tu internet y reabre el "
                    "programa)")
            if not est.get("oidos"):
                faltas.append(
                    "los oídos no vinieron en este programa "
                    "(falta la librería de voz)")
            if not faltas:
                texto = "🧠 IA activa: ojos ✓ · oídos ✓"
            else:
                texto = "🧠 IA a medias: " + "; ".join(faltas)
            registrar_evento("ia_estado", texto)
        except Exception:
            pass
        self._ia_texto_pendiente = texto

    def _cargar_licencia(self):
        import datetime
        try:
            with open(ARCHIVO_LICENCIA, encoding="utf-8-sig") as f:
                contenido = f.read().strip()
            if "|" in contenido:
                clave, fecha_txt = contenido.split("|", 1)
                fecha = datetime.date.fromisoformat(fecha_txt.strip())
            else:
                clave, fecha = contenido, datetime.date.today()
            clave = _limpiar_clave(clave)
            if clave and clave_valida(clave):
                self.lic_estado.config(text="Licencia activada ✓")
                self.lic_vence.config(text=texto_vigencia(clave, fecha))
            elif clave:
                # 1.25 (punto 5): si hay una clave guardada
                # pero no valida, se DICE — antes este camino
                # se tragaba en silencio y el programa se
                # quedaba en «Sin activar» sin explicar nada,
                # con la licencia sin aplicar.
                self.lic_estado.config(
                    text="Licencia no válida ⚠")
                self.lic_vence.config(
                    text="Revisa la clave guardada o "
                         "actívala de nuevo abajo.")
        except Exception:
            pass

    def _progreso(self, valor):
        # El motor llama esto desde un hilo de trabajo: la pantalla solo
        # se toca en el hilo principal, así que se agenda con after(0).
        self.after(0, self._progreso_ui, int(valor))

    def _progreso_ui(self, valor):
        # 1.25 (resto del punto 10): el % que se VE nunca
        # salta. Los motores reportan el avance a su ritmo
        # (5, 23, 61, 90…) y la regla del dueño es verlo
        # subir de 1 en 1 (0, 1, 2, 3… 100). Aquí, que es el
        # ÚNICO sitio donde se pinta el progreso principal,
        # el valor nuevo queda como OBJETIVO y un caminador
        # con `after` sube la barra y el número de uno en
        # uno hasta alcanzarlo. Si el valor baja (empieza un
        # trabajo nuevo), se pone directo: eso es un reinicio,
        # no un salto del avance.
        valor = max(0, min(100, int(valor)))
        try:
            actual = int(float(self.barra["value"]))
        except Exception:
            actual = 0
        self._progreso_objetivo = valor
        if valor <= actual:
            self.barra["value"] = valor
            self.porcentaje.config(text=f"{valor}%")
            return
        if not getattr(self, "_progreso_caminando", False):
            self._progreso_caminando = True
            self._progreso_paso()

    def _progreso_paso(self):
        """Sube el progreso visible de 1 en 1 hasta el
        objetivo que dejó _progreso_ui (1.25, punto 10)."""
        objetivo = getattr(self, "_progreso_objetivo", 0)
        try:
            actual = int(float(self.barra["value"]))
        except Exception:
            actual = 0
        if actual >= objetivo:
            self._progreso_caminando = False
            return
        nuevo = actual + 1
        self.barra["value"] = nuevo
        self.porcentaje.config(text=f"{nuevo}%")
        # Cada entero se PINTA antes de seguir (1.25): sin
        # este refresco, si la ventana está ocupada, dos
        # pasos se juntan en un solo refresco y el número se
        # ve saltar (3 -> 5), que es justo lo que el dueño
        # prohibió. La espera mínima por paso deja que cada
        # entero tenga su propio cuadro en pantalla.
        try:
            self.porcentaje.update_idletasks()
            self.barra.update_idletasks()
        except Exception:
            pass
        # Si falta mucho, camina más rápido para no quedarse
        # atrás del trabajo; al final va suave, de 1 en 1.
        falta = objetivo - nuevo
        espera = 30 if falta <= 10 else (20 if falta <= 40
                                         else 15)
        try:
            self.after(espera, self._progreso_paso)
        except Exception:
            self._progreso_caminando = False

    # ---------- 1.33: Limpiar por apartado ----------
    def _vaciar_carpeta(self, carpeta):
        """Borra TODO lo que haya dentro de una carpeta
        (archivos y subcarpetas) sin borrar la carpeta
        misma. Devuelve cuántas entradas se borraron.
        Solo se llama con las carpetas del programa
        (clips y descargas de un apartado, o las dos
        raíces en el Limpiar todo)."""
        n = 0
        try:
            if not carpeta or not os.path.isdir(carpeta):
                return 0
            for nombre in os.listdir(carpeta):
                ruta = os.path.join(carpeta, nombre)
                try:
                    if os.path.isdir(ruta) and \
                            not os.path.islink(ruta):
                        shutil.rmtree(ruta,
                                      ignore_errors=True)
                    else:
                        os.remove(ruta)
                    n += 1
                except Exception:
                    pass
        except Exception:
            pass
        return n

    def _limpiar_apartado(self, modo, nombre=None,
                          carpetas_modos=None):
        """🧹 Limpiar de UN apartado (1.33): confirmación
        corta y se borran SOLO los clips y las descargas
        de ese apartado; su trabajo se detiene y su
        pantalla queda como recién abierta. La licencia,
        la configuración y los demás apartados NO se
        tocan."""
        nombre = nombre or VisorVideo._NOMBRES.get(
            modo, modo)
        carpetas_modos = carpetas_modos or [modo]
        if not messagebox.askyesno(
                "Limpiar " + nombre,
                f"¿Seguro? Se borran los clips y las "
                f"descargas del apartado {nombre} y se "
                f"detiene su trabajo.\n\n"
                "Los demás apartados, tu licencia y tu "
                "configuración NO se tocan."):
            return
        est = self._estado_modo(modo)
        stop = est.get("stop_event")
        if stop is not None:
            try:
                stop.set()
            except Exception:
                pass
        for m in carpetas_modos:
            self._vaciar_carpeta(os.path.join(
                self._carpeta_clips(), m))
            self._vaciar_carpeta(os.path.join(
                self._carpeta_descargas(), m))
        # Las fichas de Mis clips de este apartado salen
        # del registro (sus archivos ya no existen).
        try:
            fichas = cargar_mis_clips()
            base_c = os.path.abspath(self._carpeta_clips())
            quedan = []
            for e in fichas:
                ruta_e = os.path.abspath(e.get("ruta", ""))
                dentro = any(
                    ruta_e.startswith(os.path.join(
                        base_c, m) + os.sep)
                    for m in carpetas_modos)
                if not dentro:
                    quedan.append(e)
            if len(quedan) != len(fichas):
                _guardar_mis_clips(quedan)
        except Exception:
            pass
        # El apartado queda como recién abierto.
        try:
            self.modos_estado[modo] = _estado_modo_nuevo()
        except Exception:
            pass
        if self.modo == modo:
            try:
                self._aplicar_estado_modo_ui(modo)
                self._pintar_resultados()
                self.estado.config(
                    text=f"Apartado {nombre} limpio: sin "
                         "clips ni descargas, como recién "
                         "abierto.")
            except Exception:
                pass
        registrar_evento(
            "limpieza_apartado",
            f"Se limpió el apartado {nombre}.")
        self._notificar(
            "limpieza",
            f"Apartado {nombre} limpio.")

    def _limpiar_apartado_actual(self):
        """El botón «🧹 Limpiar este apartado» de la
        ventana principal: limpia el modo que se está
        viendo."""
        modo = self.modo
        if modo not in MODOS_TRABAJO:
            return
        self._limpiar_apartado(modo)

    def _limpiar_todos_los_clips(self, win_mc=None):
        """El 🧹 de la ventana Mis clips (1.33): borra
        TODOS los clips terminados de todos los apartados
        y vacía el registro. El material del en vivo en
        curso (buffer y pedazos) NO se toca aquí: eso lo
        limpia el apartado En vivo o el Limpiar todo de
        Configuración. Si se pasa la ventana, se cierra y
        se reabre ya limpia."""
        if not messagebox.askyesno(
                "Limpiar Mis clips",
                "¿Seguro? Se borran TODOS tus clips "
                "guardados, de todos los apartados.\n\n"
                "Tu licencia y tu configuración NO se "
                "tocan."):
            return
        for m in MODOS_TRABAJO:
            carpeta_m = os.path.join(
                self._carpeta_clips(), m)
            try:
                if os.path.isdir(carpeta_m):
                    for nombre_f in os.listdir(carpeta_m):
                        if nombre_f.startswith("_"):
                            continue
                        ruta_f = os.path.join(
                            carpeta_m, nombre_f)
                        try:
                            if os.path.isfile(ruta_f):
                                os.remove(ruta_f)
                        except Exception:
                            pass
            except Exception:
                pass
        try:
            _guardar_mis_clips([])
        except Exception:
            pass
        registrar_evento(
            "limpieza_mis_clips",
            "Se borraron todos los clips desde Mis clips.")
        if win_mc is not None:
            try:
                win_mc.destroy()
            except Exception:
                pass
            self._abrir_carpeta_clips()

    def _limpiar_todo(self, borrar_archivos=False):
        """«🧹 Limpiar todo» (1.20; en la 1.33 vive en
        Configuración y borra también los archivos):
        empezar de cero sin cerrar el programa. Pide
        confirmación en español simple y, si acepta:
        1) para TODO lo que esté corriendo (monitor de en
        vivo, descargas, renders, retransmisión) reusando
        la parada completa de _cerrar_todo — eventos de
        parada, visores cerrados, hilos esperados y todos
        los procesos hijos muertos, sin huérfanos;
        2) borra el buffer de segmentos del en vivo;
        3) reinicia el estado de cada modo (link, progreso,
        resultados, clips en pantalla) como recién abierto;
        4) la dona «Carga del día» de la SESIÓN vuelve a
        cero (solo lo que se ve: el registro por huella
        que limita la versión gratis queda intacto, es la
        seguridad anti-abuso del dueño);
        5) repinta el modo actual limpio.
        Con borrar_archivos=True (el botón de
        Configuración, 1.33) además se borran TODOS los
        clips y TODAS las descargas de la computadora y el
        registro de Mis clips queda vacío.
        NO toca la licencia ni la configuración guardada:
        eso es del usuario y queda como estaba."""
        if borrar_archivos:
            _pregunta = (
                "¿Seguro? Se detiene todo y se BORRAN "
                "todos los clips y todas las descargas "
                "que el programa guardó en esta "
                "computadora.\n\n"
                "Tu licencia y tu configuración NO se "
                "borran.")
        else:
            _pregunta = (
                "¿Seguro? Se detiene todo y se empieza de "
                "cero.\n\n"
                "Se paran el en vivo, las descargas y los "
                "trabajos que estén corriendo, y se limpian "
                "las listas y los contadores de la sesión.\n\n"
                "Tu licencia y tu configuración NO se borran.")
        if not messagebox.askyesno("Limpiar todo", _pregunta):
            return
        # 1) Parada completa (la misma del cierre limpio).
        self._cerrar_todo()
        self._rt_activa = False
        # 2) Buffer de segmentos del en vivo fuera.
        try:
            buffer = os.path.join(
                self._carpeta_clips(), "envivo",
                "_buffer_en_vivo")
            shutil.rmtree(buffer, ignore_errors=True)
        except Exception:
            pass
        if borrar_archivos:
            # 2b) TODOS los clips y TODAS las descargas
            # fuera (1.33): se vacían las dos carpetas raíz
            # del programa y el registro de Mis clips.
            self._vaciar_carpeta(self._carpeta_clips())
            self._vaciar_carpeta(self._carpeta_descargas())
            try:
                _guardar_mis_clips([])
            except Exception:
                pass
        # 3) Estados por modo como recién abiertos.
        for modo in list(self.modos_estado.keys()):
            self.modos_estado[modo] = _estado_modo_nuevo()
        # 4) Dona de la sesión desde cero.
        try:
            self._dona_base_sesion = uso_videos_hoy()
        except Exception:
            self._dona_base_sesion = None
        # 5) Pantalla del modo actual, limpia.
        try:
            if self.modo in MODOS_TRABAJO:
                self._aplicar_estado_modo_ui(self.modo)
            self._barra_determinada()
            self._progreso_ui(0)
            self._pintar_resultados()
            self.estado.config(
                text="Listo: todo limpio, como recién "
                     "abierto. Pega un link o elige un "
                     "archivo para empezar.")
            self._refrescar_panel_dia()
        except Exception:
            pass
        registrar_evento(
            "limpieza",
            "Botón Limpiar: se detuvo todo y la sesión "
            "empezó de cero.")
        self._notificar(
            "limpieza",
            "Se limpió todo: la sesión empezó de cero.")

    def _cerrar_todo(self):
        """Cierre limpio de TODO el trabajo (1.20). Falla real
        reportada por el dueño con la 1.19: cerraba el programa
        y «se quedaba abierto», a veces sin responder, con los
        ffmpeg del en vivo, la retransmisión y los renders
        vivos detrás. Ahora, antes de destruir la ventana:
        1) se avisa parar a todos los modos y a la
        retransmisión, 2) se cierran los visores abiertos,
        3) se espera un respiro corto a los hilos del en vivo
        y la retransmisión, y 4) se matan TODOS los procesos
        hijos registrados en el motor (monitor, retransmisión,
        canal del visor) para que no quede ni un huérfano.
        Ningún proceso reabre el programa: el único que lo
        reabre es el .bat de una actualización pedida, y solo
        después de reemplazar el .exe con éxito."""
        for est in self.modos_estado.values():
            ev = est.get("stop_event")
            if ev is not None:
                try:
                    ev.set()
                except Exception:
                    pass
            visor = est.get("visor")
            if visor is not None:
                try:
                    visor.cerrar()
                except Exception:
                    pass
        if getattr(self, "_rt_stop", None) is not None:
            try:
                self._rt_stop.set()
            except Exception:
                pass
        limite = time.monotonic() + 2.5
        for est in self.modos_estado.values():
            hilo = est.get("hilo")
            if hilo is not None and hilo.is_alive():
                try:
                    hilo.join(timeout=max(
                        0.0, limite - time.monotonic()))
                except Exception:
                    pass
        hilo_rt = getattr(self, "_rt_hilo", None)
        if hilo_rt is not None and hilo_rt.is_alive():
            try:
                hilo_rt.join(timeout=max(
                    0.0, limite - time.monotonic()))
            except Exception:
                pass
        try:
            clip_engine.matar_procesos_hijos()
        except Exception:
            pass

    def _confirmar_actualizacion(self):
        """Marca de arranque tras actualizarse solo
        (1.26, caso DLL _MEI): la versión nueva YA abrió
        bien y deja «actualizacion_ok.txt» junto al exe
        para que el actualizador lo sepa. Si esta marca
        no aparece, el actualizador reintenta el arranque
        y, si tampoco, vuelve solo a la versión anterior:
        el dueño nunca se queda con un error de DLL en
        pantalla ni sin programa."""
        try:
            carpeta = os.path.dirname(
                os.path.abspath(sys.executable))
            with open(os.path.join(
                    carpeta, "actualizacion_ok.txt"),
                    "w", encoding="utf-8") as f:
                f.write(VERSION)
            try:
                os.remove(os.path.join(
                    carpeta, "actualizacion_en_curso.txt"))
            except OSError:
                pass
            registrar_evento(
                "actualizacion",
                f"La versión {VERSION} abrió bien tras "
                "actualizarse sola (marca dejada al "
                "actualizador).")
        except Exception:
            pass

    def _cerrar_y_destruir(self):
        """La limpieza completa y después destruir la ventana:
        lo usa el cierre normal y el cierre por actualización
        (el .bat espera a que ESTE proceso muera para poder
        reemplazar el .exe; con los hijos muertos primero, el
        reemplazo no se traba)."""
        self._cerrar_todo()
        self.destroy()

    def _al_cerrar(self):
        self._cerrar_y_destruir()

    # ---------- Estado independiente por modo (1.14) ----------
    def _estado_modo(self, modo):
        if modo not in self.modos_estado:
            est = _estado_modo_nuevo()
            # 1.26: el encuadre arranca de la preferencia
            # guardada (es de toda la app, como las letras).
            est["encuadre"] = self.config_datos.get(
                "encuadre", "zoom")
            self.modos_estado[modo] = est
        return self.modos_estado[modo]

    def _guardar_estado_modo(self, modo):
        """Guarda en el dict lo que la pantalla muestra de `modo`."""
        if modo not in MODOS_TRABAJO or not hasattr(self, "link"):
            return
        est = self._estado_modo(modo)
        try:
            est["link"] = self.link.get()
            est["archivo"] = self.archivo_local
            est["duracion"] = self.duracion.get()
            est["cantidad"] = self.cantidad.get()
            est["formato"] = self.formato.get()
            est["calidad"] = self.calidad.get()
            est["cam_pos"] = self.cam_pos.get()
            est["angulo"] = self.angulo_podcast.get()
            est["duo_arriba"] = self.duo_arriba.get()
            est["texto_si"] = bool(self.texto_si.get())
            est["texto_anim"] = self.texto_anim.get()
            est["encuadre"] = self.encuadre.get()
            est["pedazo_min"] = int(self.pedazo_min.get())
            est["cam_esquina"] = _ESQUINA_TXT_A_CLAVE.get(
                self.cam_esquina_txt.get(), "auto")
            est["cam_frac"] = _CAM_TAMANOS.get(
                self.cam_tam_txt.get(), 0.33)
            est["marca"] = self.marca_path
            var_tam = getattr(self, "marca_tamano", None)
            est["marca_frac"] = _MARCA_TAMANOS.get(
                var_tam.get() if var_tam is not None else "Normal",
                0.20)
            est["estado"] = self.estado.cget("text")
            est["resultado"] = self.resultado.cget("text")
            est["progreso"] = int(float(self.barra["value"]))
        except Exception:
            pass

    def _aplicar_estado_modo_ui(self, modo):
        """Pone en pantalla el estado guardado de `modo`."""
        est = self._estado_modo(modo)
        self.archivo_local = est["archivo"]
        self.link.delete(0, "end")
        if est["link"]:
            self.link.insert(0, est["link"])
        self.duracion.set(est["duracion"])
        self.cantidad.set(est["cantidad"])
        self.formato.set(est["formato"])
        self.calidad.set(est["calidad"])
        self.cam_pos.set(est["cam_pos"])
        self.angulo_podcast.set(est["angulo"])
        self.duo_arriba.set(est.get("duo_arriba", "izquierda"))
        self.texto_si.set(est.get("texto_si", True))
        self.texto_anim.set(est.get("texto_anim", "color"))
        self.encuadre.set(est.get("encuadre", "zoom"))
        self.pedazo_min.set(est.get("pedazo_min", 10))
        self.cam_esquina_txt.set(_ESQUINA_CLAVE_A_TXT.get(
            est.get("cam_esquina", "auto"), "Automática"))
        self.cam_tam_txt.set(_CAM_TAMANO_TXT.get(
            est.get("cam_frac", 0.33), "Normal"))
        try:
            self.cam_info_lbl.config(text=est.get("cam_info", ""))
        except Exception:
            pass
        self.marca_path = est["marca"]
        self.marca_label.config(
            text=os.path.basename(est["marca"]) if est["marca"]
            else "Sin imagen todavía")
        self.resultado.config(text=est["resultado"])
        self._pintar_resultados()
        hilo = est.get("hilo")
        en_vivo_activo = (modo == "envivo" and hilo is not None
                          and hilo.is_alive())
        if en_vivo_activo:
            # El en vivo no tiene porcentaje total: barra en
            # movimiento y el tiempo viendo en vez de %.
            try:
                self.barra.config(mode="indeterminate")
                self.barra.start(50)
            except Exception:
                pass
            self.porcentaje.config(
                text=est.get("live_tiempo") or "Viendo en vivo…")
            self.estado.config(
                text=est["estado"] or "Viendo en vivo…")
        else:
            self._barra_determinada()
            self._progreso_ui(est["progreso"])
            if est["estado"]:
                self.estado.config(text=est["estado"])

    def _barra_determinada(self):
        try:
            self.barra.stop()
            self.barra.config(mode="determinate")
        except Exception:
            pass

    def _progreso_modo(self, modo, valor):
        """Progreso de un trabajo: siempre se guarda en SU modo y
        solo se pinta si ese modo es el que se está viendo."""
        valor = int(valor)
        self._estado_modo(modo)["progreso"] = valor
        self.after(0, lambda: self._progreso_ui_modo(modo, valor))

    def _progreso_ui_modo(self, modo, valor):
        if self.modo == modo:
            self._progreso_ui(valor)
        if valor >= 100:
            # Un trabajo terminó: la dona y las tarjetas del día
            # se actualizan con el conteo nuevo.
            self._refrescar_panel_dia()

    def _set_estado_modo(self, modo, texto):
        self._estado_modo(modo)["estado"] = texto
        self.after(0, lambda: self._estado_ui_modo(modo, texto))

    def _estado_ui_modo(self, modo, texto):
        if self.modo == modo:
            self.estado.config(text=texto)

    def _set_resultado_modo(self, modo, texto):
        self._estado_modo(modo)["resultado"] = texto
        self.after(0, lambda: self._resultado_ui_modo(modo, texto))

    def _resultado_ui_modo(self, modo, texto):
        if self.modo == modo:
            self.resultado.config(text=texto)
            self._pintar_resultados()
        # Un resultado nuevo suele ser un clip/video terminado:
        # el panel del día (dona y tarjetas) se refresca también.
        self._refrescar_panel_dia()

    # ---------- Resultados con miniaturas y botón Ver (1.16) --
    def _registrar_resultados_modo(self, modo, rutas, anexar=False):
        """Guarda los clips recién creados en el estado del
        modo y, si ese modo se está viendo, pinta sus filas
        con miniatura y botón Ver."""
        est = self._estado_modo(modo)
        if anexar:
            est["clips_resultado"] = \
                (est.get("clips_resultado") or []) + list(rutas)
        else:
            est["clips_resultado"] = list(rutas)
        # 1.26 (punto D): cada clip creado entra en Mis
        # clips guardados (con el tope de la licencia).
        for r in rutas:
            registrar_mis_clip(
                r, modo=modo,
                motivo=(est.get("motivos_resultado") or {}
                        ).get(r, ""))
        # 1.26: la carpeta del modo también rueda — se
        # quedan los 50 clips más nuevos (el dueño vio
        # «un grupete como de cien videítos cortos»).
        try:
            clip_engine.podar_clips_carpeta(
                os.path.join(self._carpeta_clips(), modo))
        except Exception:
            pass
        if self.modo == modo:
            self.after(0, self._pintar_resultados)

    def _poner_motivo_resultado(self, modo, ruta, motivo):
        """El motivo de un clip (1.26): se guarda en el
        estado del modo, en su ficha de Mis clips y, si el
        modo se está viendo, su tarjeta se repinta."""
        est = self._estado_modo(modo)
        motivos = est.get("motivos_resultado")
        if not isinstance(motivos, dict):
            motivos = {}
            est["motivos_resultado"] = motivos
        motivos[ruta] = motivo
        poner_motivo_mis_clip(ruta, motivo)
        if self.modo == modo:
            self.after(0, self._pintar_resultados)

    def _pintar_resultados(self):
        """Repinta el panel de resultados del modo ACTUAL:
        una fila por clip, con su miniatura (un frame real
        del clip) y su botón «👁 Ver»."""
        if not hasattr(self, "panel_resultados"):
            return
        for w in self.panel_resultados.winfo_children():
            w.destroy()
        self._thumbs_refs = []
        est = self._estado_modo(self.modo)
        rutas = [r for r in (est.get("clips_resultado") or [])
                 if r and os.path.isfile(r)]
        # 1.22 (punto D): también aparecen los clips que ya
        # están en la carpeta de este modo aunque no estén
        # en la lista de la sesión (creados por el monitor,
        # por el visor o en una sesión anterior): la galería
        # refleja la carpeta, no solo lo último creado.
        try:
            carpeta_modo = os.path.join(
                self._carpeta_clips(), self.modo)
            en_disco = []
            for n in os.listdir(carpeta_modo):
                if n.startswith("_"):
                    continue
                if os.path.splitext(n)[1].lower() in \
                        clip_engine._EXTS_DESCARGA:
                    en_disco.append(
                        os.path.join(carpeta_modo, n))
            en_disco.sort(key=lambda r: os.path.getmtime(r),
                          reverse=True)
            vistos = {os.path.abspath(r) for r in rutas}
            for r in en_disco:
                if os.path.abspath(r) not in vistos:
                    rutas.append(r)
            rutas = rutas[:24]
        except Exception:
            pass
        if not rutas:
            return
        tk.Label(self.panel_resultados,
                 text="🎬 Tus clips — dale a «Ver» para verlos "
                      "moviéndose aquí mismo:",
                 bg=BG, fg=SUAVE,
                 font=("Segoe UI", 10, "bold")).pack(
                     anchor="w", pady=(2, 4))
        for ruta in rutas:
            # Tarjeta GRANDE por clip (1.25, resto del punto
            # 8): el dueño quiere VER el diseño en grande
            # para elegir qué clip le gusta, no una miniatura
            # donde no se aprecia nada. La imagen va grande
            # (hasta 360×540, con su proporción: el clip
            # vertical se ve alto, como en el teléfono), el
            # nombre debajo y los botones bajo el nombre.
            fila = tk.Frame(self.panel_resultados, bg="#12204a")
            fila.pack(fill="x", pady=6)
            lbl = tk.Label(fila, text="…", bg="#12204a",
                           fg=SUAVE)
            lbl.pack(pady=(10, 4))
            tk.Label(fila, text="🎬 " + os.path.basename(ruta),
                     bg="#12204a", fg=TEXTO,
                     font=("Segoe UI", 11, "bold")).pack(pady=2)
            # El motivo del clip (1.26): por qué la IA lo
            # sacó (los automáticos del En vivo lo traen;
            # los demás, si lo tienen).
            motivo_r = (est.get("motivos_resultado") or {}
                        ).get(ruta)
            if motivo_r:
                tk.Label(fila, text=motivo_r,
                         bg="#12204a", fg="#a3e635",
                         font=("Segoe UI", 10, "bold")).pack(
                             pady=(0, 2))
            botones = tk.Frame(fila, bg="#12204a")
            botones.pack(pady=(2, 10))
            # «Ver aquí» (1.26): el clip se reproduce EN SU
            # TARJETA, en vertical, sin abrir otra ventana
            # y sin detener el en vivo.
            btn_play = tk.Button(
                botones, text="▶ Ver aquí", bg=AZUL_OSCURO,
                fg="white", relief="flat",
                font=("Segoe UI", 11, "bold"))
            btn_play.config(
                command=lambda r=ruta, l=lbl, b=btn_play:
                self._card_toggle_play(r, l, b))
            btn_play.pack(side="left", padx=6, ipadx=10,
                          ipady=3)
            tk.Button(botones, text="👁 Ver", bg=AZUL,
                      fg=SOBRE_AZUL, relief="flat",
                      font=("Segoe UI", 11, "bold"),
                      command=lambda r=ruta: self._ver_clip(r)
                      ).pack(side="left", padx=6, ipadx=10,
                             ipady=3)
            # Publicar ESTE clip (1.22, punto F): abre la
            # ventana de publicar con el clip ya elegido.
            tk.Button(botones, text="📤 Publicar", bg=PANEL,
                      fg=TEXTO, relief="flat",
                      font=("Segoe UI", 11),
                      command=lambda r=ruta:
                          self._abrir_publicar(r)
                      ).pack(side="left", padx=6, ipadx=10,
                             ipady=3)
            self._cargar_thumb(ruta, lbl, grande=True)

    def _cargar_thumb(self, ruta, lbl, grande=False):
        """Saca un frame real del clip en un hilo y lo pone
        como imagen de su tarjeta cuando esté listo. Con
        grande=True (resultados y Mis clips, 1.25) la imagen
        se extrae y se muestra EN GRANDE para apreciar el
        diseño; sin él queda la miniatura chica de antes."""
        def trabajo():
            try:
                carpeta = os.path.join(
                    self._carpeta_clips(), self.modo)
                os.makedirs(carpeta, exist_ok=True)
                png = os.path.join(
                    carpeta,
                    "_thumb_" + str(abs(hash(ruta)) % 999999)
                    + ".png")
                dur = clip_engine.video_duration_seconds(ruta)
                clip_engine.extraer_frame_visor(
                    ruta, min(1.0, max(0.1, dur / 2)), png,
                    ancho=540 if grande else 160)
                # La foto la pone _vista_tick en el hilo de
                # la ventana (ver su drenado de _thumbs_cola).
                self._thumbs_cola.put((lbl, png, grande))
            except Exception:
                pass
        threading.Thread(target=trabajo, daemon=True).start()

    def _card_toggle_play(self, ruta, lbl, btn):
        """«Ver aquí» (1.26): reproduce el clip EN su
        tarjeta (frames reales en la imagen de la tarjeta,
        en su proporción — el vertical se ve parado como
        un teléfono). Otro toque lo para. El en vivo y los
        trabajos no se detienen: es solo la tarjeta."""
        plays = getattr(self, "_card_play", None)
        if plays is None:
            plays = self._card_play = {}
        info = plays.get(ruta)
        if info and info.get("on"):
            info["on"] = False
            try:
                btn.config(text="▶ Ver aquí")
            except Exception:
                pass
            return
        try:
            dur = clip_engine.video_duration_seconds(ruta)
        except Exception:
            dur = 0.0
        carpeta = os.path.join(self._carpeta_clips(),
                               self.modo)
        os.makedirs(carpeta, exist_ok=True)
        plays[ruta] = {
            "on": True, "lbl": lbl, "t": 0.4, "dur": dur,
            "png": os.path.join(
                carpeta, "_play_"
                + str(abs(hash(ruta)) % 999999) + ".png")}
        try:
            btn.config(text="⏸ Parar")
        except Exception:
            pass
        self._card_play_tick(ruta)

    def _card_play_tick(self, ruta):
        plays = getattr(self, "_card_play", {})
        info = plays.get(ruta)
        if not info or not info.get("on"):
            return
        lbl = info["lbl"]
        try:
            if not lbl.winfo_exists():
                plays.pop(ruta, None)
                return
        except Exception:
            plays.pop(ruta, None)
            return
        if info["dur"] > 0 and info["t"] >= info["dur"]:
            info["t"] = 0.4
        t = info["t"]
        info["t"] = t + 0.15

        def trabajo(t=t, lbl=lbl, ruta=ruta, info=info):
            try:
                clip_engine.extraer_frame_visor(
                    ruta, t, info["png"], ancho=270)
                self._thumbs_cola.put((lbl, info["png"], True))
            except Exception:
                pass
        threading.Thread(target=trabajo, daemon=True).start()
        # Las referencias de fotos no crecen sin fin.
        refs = getattr(self, "_thumbs_refs", [])
        if len(refs) > 40:
            del refs[:len(refs) - 40]
        try:
            self.after(150, lambda: self._card_play_tick(ruta))
        except Exception:
            pass

    def _ver_clip(self, ruta):
        """Abre el visor SOBRE ese clip: se ve moviéndose
        ahí mismo, sin salir del programa."""
        v = VisorVideo(self, self.modo, fuente_directa=ruta)
        self._registrar_dnd(v.win, self.modo)
        self._visores_resultados = getattr(
            self, "_visores_resultados", [])
        self._visores_resultados.append(v)

    def _notificar(self, tipo, detalle="", ruta_archivo=None,
                   modo="", con_archivo=True):
        """Aviso completo de un evento del programa (1.20):
        el dueño pidió que TODO lo que haga el programa
        avise. Tres salidas con el mismo evento:
        1) archivo de aviso en ~/ChipeoClip/avisos/ y
        ultimo_evento.json (avisar_evento), que es lo que
        Muse vigila para enterarse solo y avisarle;
        2) el historial del programa;
        3) la franja «🔔 Último aviso» del panel, visible
        dentro del programa (por la cola: seguro llamarlo
        desde cualquier hilo de trabajo).
        Con con_archivo=False solo sale el aviso visible
        (para eventos cuyo archivo ya escribió otro camino,
        como el clip listo de avisar_clip_listo)."""
        if con_archivo:
            avisar_evento(tipo, detalle, ruta_archivo, modo)
        else:
            try:
                registrar_evento("aviso_" + str(tipo), detalle)
            except Exception:
                pass
        try:
            self._avisos_cola.put("🔔 " + (detalle or str(tipo)))
        except Exception:
            pass

    def _mostrar_error_modo(self, modo, mensaje):
        registrar_evento("error", mensaje)
        # 1.20: el error de cualquier trabajo también avisa
        # (archivo + franja), no solo se muestra en el modo.
        self._notificar("error", mensaje, modo=modo)
        self._set_estado_modo(modo, "Hubo un problema en este modo.")
        self._set_resultado_modo(modo, mensaje)
        if self.modo == modo:
            self.after(0, lambda: messagebox.showerror(
                "ChipeoClip", mensaje))

    # Ayudantes para usar desde los hilos de trabajo sin tocar la
    # pantalla directamente (eso cuelga o revienta la ventana).
    def _set_estado(self, texto):
        self.after(0, lambda: self.estado.config(text=texto))

    def _set_resultado(self, texto):
        self.after(0, lambda: self.resultado.config(text=texto))

    def _mostrar_error(self, mensaje):
        registrar_evento("error", mensaje)
        amable = error_amable(mensaje)
        self._notificar("error", amable)
        self.after(0, lambda: messagebox.showerror(
            "ChipeoClip", amable))

    def _fuente(self):
        texto = self.link.get().strip()
        if self.archivo_local and texto == self.archivo_local:
            return ("archivo", texto)
        if texto.startswith("http"):
            return ("link", texto)
        if os.path.isfile(texto):
            return ("archivo", texto)
        return (None, texto)

    def _descargar_completo(self):
        tipo, fuente = self._fuente()
        if tipo != "link":
            messagebox.showinfo("Descargar", "Pega primero un link de video.")
            return

        def trabajo():
            registrar_evento("trabajo_inicio",
                             f"descarga completa · link: {fuente}")
            try:
                ruta = clip_engine.download_video(
                    fuente, self._carpeta_descargas(),
                    progress=self._progreso)
                self._progreso(100)
                self._set_resultado(f"Video completo guardado en:\n{ruta}")
                registrar_evento("descarga_completa", ruta)
                self._notificar(
                    "descarga_terminada",
                    "Descarga terminada: "
                    + os.path.basename(ruta), ruta)
            except Exception as e:
                self._mostrar_error(str(e))

        threading.Thread(target=trabajo, daemon=True).start()

    def _trabajo_en_vivo(self, datos, fuente):
        """Modo En vivo (1.14): se VE el stream en continuo con
        clip_engine.monitor_live y se van sacando clips sobre la
        marcha. Corre en el hilo de ESTE modo; su progreso es
        estado (tiempo viendo + clips), no un porcentaje total.
        El buffer rodante guarda los últimos 35 minutos en
        <salida del modo>/_buffer_en_vivo (segmentos seg_*.ts):
        el VISOR (1.15, botón Ver) se alimenta de ese buffer para
        mostrar el en vivo moviéndose y saltar hasta 30 minutos
        para atrás sin parar el monitoreo."""
        import threading as _th
        modo = "envivo"
        est = self._estado_modo(modo)
        stop_event = _th.Event()
        est["stop_event"] = stop_event
        est["clips_live"] = []
        # Estado crudo del monitor para el VISOR (1.16): el visor
        # lo muestra mientras no hay imagen (conectando /
        # esperando / error), en vez de un "Cargando…" eterno.
        est["live_error"] = None
        est["live_estado"] = "Conectando con el en vivo…"
        salida = datos["salida"]

        def _fmt(segundos):
            s = int(segundos)
            return f"{s // 3600}:{(s % 3600) // 60:02d}:{s % 60:02d}"

        def on_status(info):
            texto = (f"Viendo en vivo · {_fmt(info['viendo_segundos'])}"
                     f" viendo · {info['clips']} clip(s) sacados")
            # 1.28: el pedazo que se está bajando se ve en
            # vivo — porciento de 1 en 1, tiempo estimado
            # y megas — medido por el motor.
            prog = info.get("pedazo_progreso")
            if prog:
                texto += "\n" + formato_progreso_pedazo(prog)
                # El VISOR también lo enseña mientras
                # espera el primer pedazo (su pantalla de
                # espera nunca va muda ni con texto fijo).
                est["live_progreso_txt"] = \
                    formato_progreso_pedazo(prog)
            else:
                est["live_progreso_txt"] = ""
            est["live_tiempo"] = _fmt(info["viendo_segundos"])
            est["live_estado"] = info.get("estado", "")
            self._set_estado_modo(modo, texto)
            if self.modo == modo:
                self.after(0, lambda: self._live_ui_tick(est))

        def on_clip(ruta):
            est["clips_live"].append(ruta)
            # El clip del en vivo también sale con su
            # miniatura y su botón Ver en los resultados.
            self._registrar_resultados_modo(
                modo, [ruta], anexar=True)
            registrar_evento("clip_creado", ruta)
            # Contador de automáticos al día (1.26): el
            # botón chiquito dice cuántos van.
            self.after(0, self._refrescar_btn_clips_auto)
            avisar_clip_listo(ruta, modo)
            registrar_video_creado_hoy()
            # Aviso visible del clip del en vivo (1.20); el
            # archivo del evento ya lo dejó avisar_clip_listo.
            self._notificar(
                "clip_creado",
                "Clip del en vivo listo: "
                + os.path.basename(ruta), ruta, modo,
                con_archivo=False)
            self._set_resultado_modo(
                modo, "Clips del en vivo en " + salida + ":\n" +
                "\n".join(os.path.basename(c) for c in est["clips_live"]))

        def on_pedazo(numero_p, ruta_p, dur_p):
            # 1.26: un pedazo del en vivo cerró. El estado
            # dice la verdad (bajando en pedazos, viendo
            # con el retraso del pedazo, pedazo N listo) y
            # el visor web lo ofrece al momento.
            registrar_evento(
                "envivo_pedazo",
                f"Pedazo {numero_p} listo: {ruta_p}")
            self._set_estado_modo(
                modo,
                f"Bajando el en vivo en pedazos de "
                f"{datos.get('pedazo_min', 10)} min · viendo "
                f"con {datos.get('pedazo_min', 10)} min de "
                f"retraso · pedazo {numero_p} listo")
            visor_v = est.get("visor")
            if visor_v is not None:
                try:
                    visor_v._cola_ui.put(
                        ("pedazo", numero_p, ruta_p, dur_p))
                except Exception:
                    pass

        def on_motivo(ruta_m, motivo_m):
            # 1.26: la tarjeta del clip muestra su motivo
            # (y la ficha de Mis clips lo guarda).
            self._poner_motivo_resultado(modo, ruta_m,
                                         motivo_m)

        def on_evento_vivo(tipo_e, detalle_e):
            # 1.26: todo el monitor queda en el historial;
            # la limpieza rodante (pedazo viejo borrado,
            # clips viejos borrados) también se dice en el
            # estado, como en la web.
            registrar_evento(tipo_e, detalle_e)
            if tipo_e in ("envivo_pedazo_borrado",
                          "envivo_limpieza"):
                self._set_estado_modo(modo, detalle_e)

        registrar_evento("trabajo_inicio", f"modo envivo · link: {fuente}")
        try:
            # 1.22 (punto A): los cortes del En vivo salen
            # SIEMPRE VERTICALES (1080x1920, para redes y
            # teléfono), aunque el selector de formato del
            # modo haya quedado en horizontal por otro
            # trabajo: el En vivo es para redes. Y la
            # duración elegida se guarda en la configuración.
            datos["duracion"] = max(5, min(180,
                                     int(datos["duracion"])))
            try:
                self.config_datos["duracion_envivo"] = \
                    datos["duracion"]
                self._guardar_config()
            except Exception:
                pass
            res = clip_engine.monitor_live(
                fuente, salida, on_status=on_status, on_clip=on_clip,
                # 1.22: cada decisión del monitor (puntaje
                # contra umbral, clip creado o fallido) queda
                # en el historial.
                on_evento=on_evento_vivo,
                stop_event=stop_event, segment_seconds=10,
                # 1.18: los minutos del buffer salen del perfil
                # de la PC (la RAM manda); sin perfil, 35 como
                # en la 1.17.
                buffer_minutes=(self.config_datos.get("perfil_pc")
                                or {}).get("buffer_minutos_en_vivo",
                                           35),
                clip_seconds=datos["duracion"],
                # 1.22 (punto A): vertical SIEMPRE en el
                # En vivo, no el formato que traiga el modo.
                vertical=True, calidad=datos["calidad"],
                watermark_image=datos["marca"],
                watermark_frac=datos.get("marca_frac", 0.20),
                patrocinio=datos["patrocinio"],
                # 1.26: las letras de lo que se habla (el
                # interruptor y la animación DEL MODO), el
                # encuadre elegido, los pedazos de 5/10 min
                # y los avisos de pedazo y motivo.
                con_subtitulos=datos.get("con_subs", True),
                animacion_sub=datos.get("anim_texto",
                                        "color"),
                encuadre=datos.get("encuadre", "zoom"),
                pedazo_minutos=datos.get("pedazo_min", 10),
                on_pedazo=on_pedazo,
                on_motivo=on_motivo)
            clips = res["clips"]
            self._progreso_modo(modo, 100 if clips else 0)
            if stop_event.is_set():
                self._set_estado_modo(
                    modo, f"En vivo detenido · viste "
                    f"{_fmt(res['viendo_segundos'])} · "
                    f"{len(clips)} clip(s) sacados")
            else:
                self._set_estado_modo(
                    modo, f"La transmisión terminó · "
                    f"{len(clips)} clip(s) sacados")
            if clips:
                registrar_evento(
                    "trabajo_con_clip",
                    f"En vivo: {len(clips)} clip(s) en {salida}")
                self._notificar(
                    "trabajo_completado",
                    f"En vivo terminado: {len(clips)} "
                    f"clip(s) creados", None, "envivo")
                # Rendimiento del trabajo (1.20): qué
                # codificador usaron los clips del en vivo
                # (gráfica o procesador) queda en el
                # historial, igual que en los demás modos;
                # si la gráfica falló, también su motivo.
                _rend = clip_engine.ultimo_render() or {}
                registrar_evento(
                    "rendimiento",
                    f"En vivo · Encoder: "
                    f"{_rend.get('codec', '?')} · camino: "
                    f"{_rend.get('camino', '?')}")
                _err_gpu = clip_engine.ultimo_error_gpu()
                if _err_gpu:
                    registrar_evento(
                        "rendimiento_gpu_fallo", _err_gpu)
            else:
                registrar_evento(
                    "trabajo_sin_clip",
                    "En vivo terminó sin momentos sobre el umbral.")
                self._notificar(
                    "trabajo_sin_clip",
                    "El en vivo terminó sin clips nuevos",
                    None, "envivo")
        except Exception as e:
            # El error también queda en el estado del modo para
            # que el VISOR lo muestre en su barra (1.16): nada de
            # cargar para siempre sin decir por qué. 1.18: lo
            # que se muestra va en español simple (el detalle
            # técnico queda solo en el historial).
            est["live_error"] = error_amable(e, "en vivo")
            registrar_evento("trabajo_sin_clip", str(e))
            self._mostrar_error_modo(modo, error_amable(e, "en vivo"))
        finally:
            est["stop_event"] = None
            self.after(0, self._refrescar_btn_clips_auto)
            if self.modo == modo:
                self.after(0, self._barra_determinada)

    def _live_ui_tick(self, est):
        """Pinta el estado del en vivo si ese modo está en pantalla:
        barra en movimiento (sin % total) y tiempo viendo."""
        try:
            self.barra.config(mode="indeterminate")
            self.barra.start(50)
            self.porcentaje.config(
                text=est.get("live_tiempo") or "Viendo en vivo…")
        except Exception:
            pass
        # La tarjeta "EN VIVO · VIENDO" del dashboard se mueve
        # con el reloj del monitor.
        self._refrescar_panel_dia()
        self._refrescar_btn_clips_auto()

    def _crear(self):
        # Independencia por modo: si ESTE modo ya está trabajando,
        # no se pisa su trabajo. En En vivo, darle otra vez DETIENE
        # el monitoreo de este modo (y solo el de este modo).
        modo_actual = self.modo
        est_actual = self._estado_modo(modo_actual)
        hilo_actual = est_actual.get("hilo")
        if hilo_actual is not None and hilo_actual.is_alive():
            if modo_actual == "envivo" \
                    and est_actual.get("stop_event") is not None:
                est_actual["stop_event"].set()
                self._set_estado_modo(
                    modo_actual, "Deteniendo el en vivo…")
            else:
                messagebox.showinfo(
                    "ChipeoClip",
                    "Este modo ya está trabajando. Puedes cambiar a "
                    "otro modo y poner otro video ahí: cada modo "
                    "trabaja por su cuenta.")
            return
        # Tope diario de la versión gratis: si ya llegó a su
        # límite de hoy, se avisa claro y no se produce nada.
        puede, info = puede_crear_video_hoy(self.config_datos)
        if not puede:
            registrar_evento(
                "limite_dia_alcanzado",
                f"Versión gratis: {info['usados']}/{info['limite']} "
                "videos hoy")
            messagebox.showwarning(
                "Límite de hoy",
                "Llegaste al límite de hoy: la versión gratis deja "
                f"crear hasta {info['limite']} videos por día.\n\n"
                "Vuelve mañana o activa tu licencia para seguir "
                "creando sin límite de videos por día.")
            return
        tipo, fuente = self._fuente()
        if not tipo:
            messagebox.showinfo("ChipeoClip", "Pega un link o elige un archivo primero.")
            return
        # Todos los valores de la pantalla se leen aquí, en el hilo
        # principal; el hilo de trabajo no debe tocar la ventana.
        datos = {
            "modo": self.modo,
            "duracion": self.duracion.get(),
            "cantidad": self.cantidad.get(),
            "vertical": self.formato.get() == "vertical",
            "calidad": self.calidad.get(),
            "cam_pos": self.cam_pos.get(),
            "angulo": self.angulo_podcast.get(),
            "duo_arriba": self.duo_arriba.get(),
            "patrocinio": patrocinio_activo_para_clips(),
            "marca": self.marca_path,
            "marca_frac": _MARCA_TAMANOS.get(
                self.marca_tamano.get(), 0.20),
            # Texto en pantalla (1.16): manda el interruptor y
            # la animación DEL MODO actual, no un ajuste global.
            "con_subs": bool(self.texto_si.get()),
            "anim_texto": self.texto_anim.get(),
            # Encuadre vertical (1.26) y tamaño del pedazo
            # del En vivo (1.26): los widgets ya quedaron
            # guardados en el estado del modo por
            # _guardar_estado_modo; se leen del estado para
            # que el trabajo use lo de SU modo.
            "encuadre": self._estado_modo(self.modo).get(
                "encuadre", "zoom"),
            "pedazo_min": self._estado_modo(self.modo).get(
                "pedazo_min", 10),
            # Cámara de Gamer (1.16) y motor de render (1.16).
            "cam_esquina": _ESQUINA_TXT_A_CLAVE.get(
                self.cam_esquina_txt.get(), "auto"),
            "cam_frac": _CAM_TAMANOS.get(
                self.cam_tam_txt.get(), 0.33),
            # 1.21: etiqueta SIN probar el hardware aquí: esto
            # se lee en el hilo de la ventana y la prueba de
            # encoders tarda segundos (congelaba la interfaz al
            # darle a crear si el perfil aún no había aplicado).
            "encoder_txt": clip_engine.etiqueta_encoder_sin_probar(),
            # Paralelismo del trabajo (1.17): cuántos clips se
            # procesan a la vez según los núcleos de la PC.
            "paralelo": clip_engine.paralelismo_clips(),
            # Carpeta PROPIA por modo (1.14): dos modos a la vez no
            # se pisan descargas, subtítulos ni clips entre sí.
            "salida": os.path.join(self._carpeta_clips(), self.modo),
            "descargas": os.path.join(self._carpeta_descargas(), self.modo),
        }
        modo_trabajo = datos["modo"]

        def trabajo():
            # Todo el reporte de este trabajo va a SU modo: se
            # guarda en su dict y solo se pinta si ese modo es el
            # que el usuario está viendo en este momento.
            prog = lambda v: self._progreso_modo(modo_trabajo, v)
            set_estado = lambda t: self._set_estado_modo(modo_trabajo, t)
            set_resultado = lambda t: self._set_resultado_modo(modo_trabajo, t)
            if modo_trabajo == "envivo":
                # 1.22 (auditoría): el En vivo va a su
                # monitor SIEMPRE, con link o con archivo.
                # Antes un archivo local caía al corte
                # normal y el monitor nunca arrancaba.
                self._trabajo_en_vivo(datos, fuente)
                return
            registrar_evento(
                "trabajo_inicio",
                f"modo {datos['modo']} · {tipo}: {fuente}")
            # Rendimiento (1.16, reforzado en 1.17): se VE qué
            # está trabajando — la tarjeta gráfica o el
            # procesador, A FONDO — y cuántos clips van a la
            # vez, para que el dueño lo compruebe en el
            # Administrador de tareas.
            sufijo_rendimiento = (
                f" Usando {datos['encoder_txt']} a fondo · "
                f"{datos.get('paralelo', 1)} clips a la vez.")
            set_estado(f"Usando {datos['encoder_txt']} "
                       f"a fondo para trabajar · "
                       f"{datos.get('paralelo', 1)} clips a la vez…")
            registrar_evento(
                "encoder",
                f"{datos['encoder_txt']} · "
                f"{datos.get('paralelo', 1)} clips a la vez")
            try:
                salida = datos["salida"]
                if tipo == "link":
                    set_estado("Descargando el video…")
                    # La descarga cuenta como el primer 30% de la barra,
                    # para que el progreso nunca salte hacia atrás.
                    entrada = clip_engine.download_video(
                        fuente, datos["descargas"],
                        progress=lambda v: prog(max(5, int(v * 0.3))),
                        live_from_start=False)
                    self._notificar(
                        "descarga_terminada",
                        "Descarga terminada: "
                        + os.path.basename(entrada), entrada,
                        datos["modo"])
                else:
                    entrada = fuente
                    prog(30)
                subs = None
                if datos["con_subs"]:
                    if tipo == "link":
                        set_estado(
                            "Buscando los subtítulos del video…")
                        subs = clip_engine.download_subtitles(
                            fuente, datos["descargas"])
                    if not subs:
                        # 1.17: también se buscan DENTRO del
                        # archivo (pista incrustada). Antes, con
                        # un archivo local ni se intentaba: el
                        # clip salía sin texto EN SILENCIO (la
                        # falla del Gamer del dueño en la 1.16).
                        subs = clip_engine.\
                            extraer_subtitulos_incrustados(
                                entrada, datos["descargas"])
                    if not subs:
                        # 1.24 (punto C): respaldo de
                        # TRANSCRIPCIÓN — la IA oye lo que se
                        # habla y escribe la letra. Estaba
                        # conectado SOLO en el visor: en el
                        # flujo principal, si el video no
                        # traía subtítulos, el clip de Podcast
                        # salía SIN LA LETRA aunque el texto
                        # estuviera activado (la falla que el
                        # dueño probó en su PC con la 1.23).
                        set_estado(
                            "Ese video no traía subtítulos: "
                            "los estoy creando oyendo lo que "
                            "se habla…")
                        try:
                            subs = clip_engine.subtitulos_ia(
                                entrada, datos["descargas"])
                        except Exception:
                            subs = None
                    if not subs:
                        set_estado(
                            "No se pudieron crear los "
                            "subtítulos; sigo sin ellos (queda "
                            "avisado en el resultado).")
                # Regla 1.17: si el texto está en Sí y NO hay
                # subtítulos de ninguna parte, el resultado lo
                # AVISA (nunca silencio) y queda en el historial.
                sin_texto = bool(datos["con_subs"] and not subs)
                if sin_texto:
                    registrar_evento(
                        "sin_subtitulos",
                        f"modo {datos['modo']}: no se pudieron "
                        f"crear los subtítulos (ni los del "
                        f"video, ni la transcripción); el "
                        f"trabajo sale SIN texto aunque la "
                        f"opción está en Sí")
                if datos["modo"] in ("caricatura", "fotonovela"):
                    set_estado(
                        f"Convirtiendo el video a {datos['modo']}…")
                    salida_video = clip_engine.make_styled_video(
                        entrada, salida,
                        estilo=datos["modo"],
                        vertical=datos["vertical"],
                        calidad=datos["calidad"],
                        watermark_image=datos["marca"],
                        watermark_frac=datos.get("marca_frac", 0.20),
                        progress=prog,
                        subtitle_file=subs,
                        animacion_sub=datos["anim_texto"],
                        encuadre=datos.get("encuadre", "zoom"))
                    prog(100)
                    set_estado("¡Listo! Tu video convertido está hecho.")
                    texto_resultado = ("Video creado en:\n"
                                       + salida_video)
                    if sin_texto:
                        texto_resultado += (
                            "\n⚠ No se pudieron crear los "
                            "subtítulos; salió sin texto")
                    set_resultado(texto_resultado)
                    self._registrar_resultados_modo(
                        modo_trabajo, [salida_video])
                    if datos["patrocinio"]:
                        try:
                            clip_engine.agregar_patrocinio(
                                salida_video, datos["patrocinio"])
                        except Exception:
                            pass
                    registrar_evento("clip_creado", salida_video)
                    avisar_clip_listo(salida_video, modo_trabajo)
                    registrar_video_creado_hoy()
                    self._notificar(
                        "clip_creado",
                        "Video listo: "
                        + os.path.basename(salida_video),
                        salida_video, modo_trabajo,
                        con_archivo=False)
                    self._notificar(
                        "trabajo_completado",
                        f"Trabajo terminado: video convertido "
                        f"({datos['modo']})", salida_video,
                        modo_trabajo)
                    registrar_evento(
                        "trabajo_con_clip",
                        f"Video convertido ({datos['modo']}): "
                        f"{os.path.basename(salida_video)}")
                    return
                if datos["modo"] == "podcast":
                    set_estado(
                        "Cortando tus clips de Podcast con el ángulo "
                        "elegido…" + sufijo_rendimiento)
                    clips = clip_engine.make_podcast_clips(
                        entrada, salida,
                        clip_seconds=datos["duracion"],
                        clip_count=datos["cantidad"],
                        angulo=datos["angulo"],
                        duo_arriba=datos.get("duo_arriba",
                                             "izquierda"),
                        watermark_image=datos["marca"],
                        watermark_frac=datos.get("marca_frac", 0.20),
                        progress=prog,
                        calidad=datos["calidad"],
                        subtitle_file=subs,
                        vertical=datos["vertical"],
                        patrocinio=datos["patrocinio"],
                        animacion_sub=datos["anim_texto"])
                elif datos["modo"] == "gamer":
                    # Cámara (1.16): antes de cortar, se busca
                    # el RECUADRO de la facecam y se AVISA en
                    # el estado qué se encontró o qué esquina
                    # se va a usar. El rectángulo detectado
                    # viaja al motor para recortarlo EXACTO.
                    rect_cam = None
                    if os.path.isfile(entrada):
                        aviso_cam = self._detectar_camara_modo(
                            entrada, "gamer")
                        set_estado(aviso_cam)
                        det_g = self._estado_modo("gamer").get(
                            "cam_det") or {}
                        if det_g.get("encontrada"):
                            rect_cam = det_g.get("rect")
                    set_estado("Cortando tus clips en modo Gamer…"
                               + sufijo_rendimiento)
                    clips = clip_engine.make_gamer_clips(
                        entrada, salida,
                        clip_seconds=datos["duracion"],
                        clip_count=datos["cantidad"],
                        cam_position=datos["cam_pos"],
                        watermark_image=datos["marca"],
                        watermark_frac=datos.get("marca_frac", 0.20),
                        progress=prog,
                        calidad=datos["calidad"],
                        patrocinio=datos["patrocinio"],
                        subtitle_file=subs,
                        animacion_sub=datos["anim_texto"],
                        cam_esquina=datos["cam_esquina"],
                        cam_frac=datos["cam_frac"],
                        cam_rect=rect_cam)
                else:
                    set_estado("Cortando tus clips…"
                               + sufijo_rendimiento)
                    clips = clip_engine.make_clips(
                        entrada, salida,
                        clip_seconds=datos["duracion"],
                        clip_count=datos["cantidad"],
                        vertical=datos["vertical"],
                        watermark_image=datos["marca"],
                        watermark_frac=datos.get("marca_frac", 0.20),
                        progress=prog,
                        calidad=datos["calidad"],
                        subtitle_file=subs,
                        patrocinio=datos["patrocinio"],
                        animacion_sub=datos["anim_texto"],
                        encuadre=datos.get("encuadre", "zoom"))
                prog(100)
                set_estado("¡Listo! Tus clips están hechos.")
                texto_resultado = (
                    "Clips creados en " + salida + ":\n" +
                    "\n".join(os.path.basename(c) for c in clips))
                if sin_texto:
                    # El aviso va EN EL RESULTADO, visible
                    # (regla 1.17): nunca sin texto en silencio.
                    texto_resultado += (
                        "\n⚠ No se pudieron crear los "
                        "subtítulos; el clip salió sin texto")
                set_resultado(texto_resultado)
                # Resultados CON miniatura y botón Ver (1.16):
                # nada de terminar en una lista de letras.
                self._registrar_resultados_modo(modo_trabajo, clips)
                if clips:
                    for ruta_clip in clips:
                        registrar_evento("clip_creado", ruta_clip)
                        avisar_clip_listo(ruta_clip, modo_trabajo)
                        registrar_video_creado_hoy()
                    # Avisos de todo (1.20): el clip creado ya
                    # dejó su archivo por avisar_clip_listo;
                    # aquí va el aviso visible y el de trabajo
                    # completado con su archivo de evento.
                    self._notificar(
                        "clip_creado",
                        "Clip listo: "
                        + os.path.basename(clips[-1]),
                        clips[-1], modo_trabajo, con_archivo=False)
                    self._notificar(
                        "trabajo_completado",
                        f"Trabajo terminado: {len(clips)} "
                        f"clip(s) creados", None, modo_trabajo)
                    registrar_evento(
                        "trabajo_con_clip",
                        f"{len(clips)} clip(s) creados en {salida}")
                    # Rendimiento REAL del trabajo (1.17): el
                    # camino que usó el render (GPU total, GPU
                    # decodificando o CPU), el encoder y el
                    # paralelo quedan en el historial.
                    _rend = clip_engine.ultimo_render() or {}
                    registrar_evento(
                        "rendimiento",
                        f"Encoder: {_rend.get('codec', '?')} · "
                        f"camino: {_rend.get('camino', '?')} · "
                        f"clips en paralelo: "
                        f"{datos.get('paralelo', 1)}")
                    # 1.20: si la gráfica se intentó y falló,
                    # el motivo queda en el historial (antes
                    # el respaldo al procesador era silencioso
                    # y parecía que la gráfica «no se usaba»
                    # sin explicación).
                    _err_gpu = clip_engine.ultimo_error_gpu()
                    if _err_gpu:
                        registrar_evento(
                            "rendimiento_gpu_fallo", _err_gpu)
                else:
                    registrar_evento(
                        "trabajo_sin_clip",
                        "El motor terminó pero no devolvió ningún clip.")
                    self._notificar(
                        "trabajo_sin_clip",
                        "El trabajo terminó, pero no se creó "
                        "ningún clip", None, modo_trabajo)
            except Exception as e:
                registrar_evento("trabajo_sin_clip", str(e))
                self._mostrar_error_modo(modo_trabajo, str(e))

        hilo = threading.Thread(target=trabajo, daemon=True)
        self._estado_modo(modo_trabajo)["hilo"] = hilo
        hilo.start()


# ---------- Instalación real al primer arranque (1.22, N) --
# El dueño bajaba un .exe suelto (Descargas, Escritorio…) y
# cada actualización sufría: el actualizador no tenía una
# casa fija. Desde la 1.22, al primer arranque el programa
# se INSTALA a sí mismo en su carpeta fija (~/ChipeoClip),
# crea su acceso directo en el Escritorio y se relanza
# desde ahí; el actualizador trabaja siempre sobre esa
# ruta fija. Si ya corre desde la ruta instalada, no se
# duplica. Cualquier fallo de la instalación NO bloquea el
# arranque: el programa sigue desde donde esté.
def ruta_exe_instalado(base=None):
    """La ruta fija del ejecutable instalado."""
    base = base or os.path.expanduser("~/ChipeoClip")
    return os.path.join(base, "ChipeoClip.exe")


def necesita_instalarse(exe_actual, destino):
    """True si el ejecutable actual NO es el de la ruta
    fija instalada (comparación insensible a mayúsculas,
    como las rutas de Windows)."""
    try:
        return os.path.normcase(os.path.abspath(exe_actual)) \
            != os.path.normcase(os.path.abspath(destino))
    except Exception:
        return False


def crear_acceso_directo(destino_exe):
    """Crea «ChipeoClip.lnk» en el Escritorio apuntando al
    ejecutable instalado (PowerShell + WScript.Shell, sin
    dependencias). Solo Windows; devuelve True si se creó."""
    if os.name != "nt":
        return False
    try:
        escritorio = os.path.join(
            os.path.expanduser("~"), "Desktop")
        lnk = os.path.join(escritorio, "ChipeoClip.lnk")
        if os.path.exists(lnk):
            return True
        ps = (
            "$s = (New-Object -ComObject WScript.Shell)"
            f".CreateShortcut('{lnk}');"
            f"$s.TargetPath = '{destino_exe}';"
            f"$s.WorkingDirectory = "
            f"'{os.path.dirname(destino_exe)}';"
            "$s.Description = 'ChipeoClip'; $s.Save()")
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive",
             "-Command", ps],
            capture_output=True, timeout=30,
            creationflags=0x08000000)
        return os.path.exists(lnk)
    except Exception:
        return False


def instalarse_si_falta():
    """Primer arranque del .exe (solo Windows empaquetado):
    si no corre desde la ruta fija, se copia a ella, crea
    el acceso directo y se relanza desde la casa. Devuelve
    True si se relanzó (el proceso actual debe salir)."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return False
    try:
        actual = os.path.abspath(sys.executable)
        destino = ruta_exe_instalado()
        if not necesita_instalarse(actual, destino):
            crear_acceso_directo(destino)
            return False
        os.makedirs(os.path.dirname(destino), exist_ok=True)
        tmp = destino + ".instalando"
        shutil.copyfile(actual, tmp)
        if os.path.getsize(tmp) != os.path.getsize(actual):
            os.remove(tmp)
            return False
        os.replace(tmp, destino)
        crear_acceso_directo(destino)
        try:
            registrar_evento(
                "instalacion",
                f"El programa se instaló en {destino} y se "
                f"relanza desde ahí.")
        except Exception:
            pass
        subprocess.Popen(
            [destino] + sys.argv[1:],
            creationflags=0x00000008 | 0x00000200 | 0x08000000,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True)
        return True
    except Exception:
        return False


if __name__ == "__main__":
    # 1.26: la ventana del visor web corre en su propio
    # proceso (el exe se relanza con --visor-web URL
    # TITULO): pywebview y Tkinter no pueden compartir el
    # hilo principal. Ver visor_web.py.
    if "--visor-web" in sys.argv:
        _i = sys.argv.index("--visor-web")
        import visor_web as _visor_web
        _visor_web.ejecutar_ventana(
            sys.argv[_i + 1],
            sys.argv[_i + 2] if len(sys.argv) > _i + 2
            else "ChipeoClip · Visor")
        sys.exit(0)
    if instalarse_si_falta():
        sys.exit(0)
    _app = App()
    if getattr(sys, "frozen", False):
        # ¿Este arranque viene de una actualización
        # automática? El actualizador dejó su bandera
        # junto al exe: a los 1.5 s de abrir, la app deja
        # la marca de «abrí bien» (ver
        # _confirmar_actualizacion).
        try:
            _bandera_upd = os.path.join(
                os.path.dirname(
                    os.path.abspath(sys.executable)),
                "actualizacion_en_curso.txt")
            if os.path.isfile(_bandera_upd):
                _app.after(1500,
                           _app._confirmar_actualizacion)
        except Exception:
            pass
    if "--actualizar-ahora" in sys.argv:
        # Disparo directo para la PRUEBA del actualizador
        # (1.26): el ciclo completo se demuestra sin
        # esperar al vigilante de reposo.
        _app.after(2000, _app._actualizar)
    _app.mainloop()
