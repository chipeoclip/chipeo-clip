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
import shutil
import subprocess
import sys
import threading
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

VERSION = "1.14"
URL_VERSION = "https://raw.githubusercontent.com/chipeoclip/chipeo-clip/main/version.txt"
URL_EXE_NUEVO = "https://github.com/chipeoclip/chipeo-clip/releases/download/ultima/ChipeoClip.exe"


def _version_mayor(remota, local):
    def partes(v):
        return [int(x) for x in v.strip().split(".") if x.isdigit()]
    return partes(remota) > partes(local)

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
                     "zoom", "fijo")
POSICIONES_PATRO = ("abajo-derecha", "abajo-izquierda",
                    "arriba-derecha", "arriba-izquierda")


def agregar_patrocinador(nombre, enlace, logo="", ruta_patrocinios=None,
                         animacion="suave", posicion="abajo-derecha",
                         segundos=5, repetir=0, en_clips=True):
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
    if not (enlace.startswith("http://") or enlace.startswith("https://")):
        raise ValueError(
            "El enlace debe empezar con http:// o https:// "
            "(ejemplo: https://ejemplo.com).")
    if animacion not in ANIMACIONES_PATRO:
        animacion = "suave"
    if posicion not in POSICIONES_PATRO:
        posicion = "abajo-derecha"
    try:
        segundos = int(segundos)
    except (TypeError, ValueError):
        segundos = 5
    try:
        repetir = int(repetir)
    except (TypeError, ValueError):
        repetir = 0
    patrocinios = cargar_patrocinios(ruta_patrocinios)
    patrocinador = {"nombre": nombre, "enlace": enlace, "logo": logo,
                    "animacion": animacion, "posicion": posicion,
                    "segundos": max(1, segundos),
                    "repetir": max(0, repetir),
                    "en_clips": bool(en_clips)}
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
    "limite_videos_dia_free": 3,
    "uso_videos_dia": {"fecha": "", "cantidad": 0},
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
            if datos.get("angulo_podcast") not in ("mitad", "grupo",
                                                   "hablante"):
                datos["angulo_podcast"] = "mitad"
            datos["limite_videos_dia_free"] = _limite_dia_valido(
                datos.get("limite_videos_dia_free"))
            datos["uso_videos_dia"] = _uso_dia_valido(
                datos.get("uso_videos_dia"))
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
    if salida.get("angulo_podcast") not in ("mitad", "grupo", "hablante"):
        salida["angulo_podcast"] = "mitad"
    salida["limite_videos_dia_free"] = _limite_dia_valido(
        salida.get("limite_videos_dia_free"))
    salida["uso_videos_dia"] = _uso_dia_valido(salida.get("uso_videos_dia"))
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


def generar_clave(serial):
    """Crea una clave de licencia para un número de serie (ej: DUENO1)."""
    serial = serial.strip().upper()
    firma = hashlib.sha256(f"{_SAL_LICENCIA}::{serial}".encode()).hexdigest().upper()[:6]
    return f"CC-{serial}-{firma}"


def clave_valida(clave):
    """Revisa que la clave tenga la firma correcta de su serie."""
    partes = clave.strip().upper().split("-")
    if len(partes) != 3 or partes[0] != "CC":
        return False
    return generar_clave(partes[1]) == clave.strip().upper()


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


def generar_clave_con_dias(dias, tipo="licencia"):
    """Genera una clave NUEVA de cliente con los días codificados en
    la serie (ver dias_de_la_clave), para que el programa respete esa
    duración al activarla. tipo: "licencia" (CC-...) o "fruti"
    (FN-...). La serie es aleatoria (6 caracteres) + "D" + días, y la
    firma es la misma de siempre. Devuelve la clave completa."""
    import secrets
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
    serial = f"{base}D{dias}"
    if tipo == "fruti":
        return generar_clave_fruti(serial)
    return generar_clave(serial)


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
        with open(ruta, encoding="utf-8") as f:
            contenido = f.read().strip()
    except OSError:
        return False
    clave = contenido.split("|", 1)[0].strip()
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


def leer_clave_guardada(ruta_licencia=None):
    """La clave de licencia guardada en esta computadora (o '')."""
    ruta = ruta_licencia or ARCHIVO_LICENCIA
    try:
        with open(ruta, encoding="utf-8") as f:
            contenido = f.read().strip()
    except OSError:
        return ""
    return contenido.split("|", 1)[0].strip()


def tipo_licencia_actual(ruta_licencia=None):
    """'dueno', 'paga' o 'free' según la clave guardada.

    - dueno: clave válida con serie DUENO (de por vida, sin topes).
    - paga: clave válida de cliente (cualquier serie que no sea
      FREE...): es la licencia que se vende, sin tope diario.
    - free: sin clave, clave inválida o clave con serie FREE...:
      la versión gratis/prueba, con tope de videos por día.
    """
    clave = leer_clave_guardada(ruta_licencia)
    if clave and clave_valida(clave):
        if es_licencia_dueno(clave):
            return "dueno"
        serial = clave.strip().upper().split("-")[1]
        if not serial.startswith("FREE"):
            return "paga"
    return "free"


def uso_videos_hoy(datos=None, hoy=None):
    """Cuántos videos van hoy según el conteo guardado. Si la
    fecha guardada no es hoy, el conteo de hoy es 0."""
    import datetime
    if datos is None:
        datos = cargar_config_datos()
    hoy = hoy or datetime.date.today()
    uso = _uso_dia_valido(datos.get("uso_videos_dia"))
    if uso["fecha"] != hoy.isoformat():
        return 0
    return uso["cantidad"]


def puede_crear_video_hoy(datos=None, ruta_licencia=None, hoy=None):
    """(se_puede, info) para producir un video más hoy.

    info trae: tipo de licencia, tope del día, videos usados hoy
    y cuántos quedan (None cuando no hay tope). El dueño y la
    licencia paga siempre pueden; la versión gratis, solo hasta
    llegar a su tope del día.
    """
    if datos is None:
        datos = cargar_config_datos()
    tipo = tipo_licencia_actual(ruta_licencia)
    limite = _limite_dia_valido(datos.get("limite_videos_dia_free"))
    usados = uso_videos_hoy(datos, hoy)
    info = {"tipo": tipo, "limite": limite, "usados": usados,
            "restantes": None}
    if tipo != "free":
        return True, info
    info["restantes"] = max(0, limite - usados)
    return usados < limite, info


def registrar_video_creado_hoy(ruta_json=None, hoy=None):
    """Suma 1 al conteo de videos de hoy en el config.json y
    devuelve el nuevo conteo. Lee y guarda el archivo en el
    momento, para que el conteo quede bien aunque el programa
    se cierre justo después. Si cambió el día, empieza de 0."""
    import datetime
    hoy = hoy or datetime.date.today()
    datos = cargar_config_datos(ruta_json)
    nuevos = uso_videos_hoy(datos, hoy) + 1
    datos["uso_videos_dia"] = {"fecha": hoy.isoformat(),
                               "cantidad": nuevos}
    guardar_config_datos(datos, ruta_json)
    return nuevos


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


def _estado_modo_nuevo(texto=""):
    return {"link": "", "archivo": None, "progreso": 0,
            "estado": texto, "resultado": "", "stop_event": None,
            "hilo": None, "duracion": 30, "cantidad": 3,
            "formato": "vertical", "calidad": "maxima",
            "cam_pos": "arriba", "angulo": "mitad", "marca": None,
            "live_tiempo": "", "clips_live": []}


class App(tk.Tk):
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
            "fotonovela": _estado_modo_nuevo("Modo Fotonovela"),
        }
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._al_cerrar)
        self._cargar_licencia()
        self._cargar_frutinovela()
        self._cargar_config()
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
        # ---------- Menu izquierdo ----------
        side = tk.Frame(self, bg=PANEL, width=200)
        self._side = side
        side.pack(side="left", fill="y")
        self._logo_img = self._cargar_logo()
        if self._logo_img is not None:
            tk.Label(side, image=self._logo_img, bg=PANEL).pack(anchor="w", padx=14, pady=(12, 8))
        self.modo = "normal"
        self.botones_modo = {}
        for item, modo in [("Cortar", "normal"), ("En vivo", "envivo"),
                           ("🎮 Gamer", "gamer"), ("🎙 Podcast", "podcast"),
                           ("🎨 Caricatura", "caricatura"), ("📖 Fotonovela", "fotonovela"),
                           ("Descargar", "descargar"), ("Mis clips", "misclips"),
                           ("Carátula", "caratula"), ("Subtítulos", "subtitulos"),
                           ("Marca de agua", "marca"), ("Publicar", "publicar"),
                           ("🍓 Fruti Novela", "frutinovela"),
                           ("📜 Historial", "historial"),
                           ("🤝 Patrocinios", "patrocinios"),
                           ("🔄 Update", "update"), ("⚙ Configuración", "config")]:
            b = tk.Button(side, text=item, bg=PANEL, fg=SUAVE, anchor="w",
                          font=("Segoe UI", 11), padx=16, pady=4, relief="flat",
                          activebackground=AZUL, activeforeground="white",
                          command=lambda m=modo: self._cambiar_modo(m))
            b.pack(anchor="w", fill="x")
            self.botones_modo[modo] = b
        # El botón de Clientes va al FINAL del menú, justo encima del
        # panel de Licencia, y SOLO existe para el dueño.
        self.boton_clientes = None
        self._refrescar_boton_clientes()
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
        self.clave = tk.Entry(lic, bg=BG, fg=TEXTO, insertbackground=TEXTO,
                              relief="flat", show="•")
        self.clave.pack(fill="x", padx=10, pady=(4, 2))
        tk.Button(lic, text="Activar", bg=AZUL_OSCURO, fg="white",
                  relief="flat", command=self._activar).pack(fill="x", padx=10, pady=(0, 8))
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

        # ---------- Area principal ----------
        main = tk.Frame(self, bg=BG)
        main.pack(side="left", fill="both", expand=True, padx=16, pady=14)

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

        tk.Label(main, text="Paso 1 · Pega el link del video o de la transmisión en vivo "
                            "(Kick, TikTok, YouTube) o sube un archivo",
                 bg=BG, fg=TEXTO, font=("Segoe UI", 11, "bold")).pack(anchor="w")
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
        tk.Label(fila2, text="Duración del clip:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.duracion = tk.IntVar(value=30)
        for seg in (20, 30, 40, 60):
            tk.Radiobutton(fila2, text=f"{seg}s", variable=self.duracion, value=seg,
                           bg=BG, fg=TEXTO, selectcolor=PANEL,
                           activebackground=BG).pack(side="left", padx=3)
        tk.Label(fila2, text="   Cantidad:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.cantidad = tk.IntVar(value=3)
        tk.Spinbox(fila2, from_=1, to=20, textvariable=self.cantidad, width=4,
                   bg=PANEL, fg=TEXTO, relief="flat").pack(side="left")
        self.formato = tk.StringVar(value="vertical")
        tk.Radiobutton(fila2, text="Vertical · Redes sociales (teléfono)",
                       variable=self.formato, value="vertical",
                       bg=BG, fg=TEXTO, selectcolor=PANEL,
                       activebackground=BG).pack(side="left", padx=(14, 3))
        tk.Radiobutton(fila2, text="Horizontal · YouTube",
                       variable=self.formato, value="horizontal",
                       bg=BG, fg=TEXTO, selectcolor=PANEL,
                       activebackground=BG).pack(side="left")
        tk.Label(fila2, text="   Calidad:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.calidad = tk.StringVar(value="maxima")
        for texto, valor in [("Máxima", "maxima"), ("Alta", "alta"), ("Media", "media")]:
            tk.Radiobutton(fila2, text=texto, variable=self.calidad, value=valor,
                           bg=BG, fg=TEXTO, selectcolor=PANEL,
                           activebackground=BG).pack(side="left", padx=2)

        self.fila_gamer = tk.Frame(main, bg=BG)
        tk.Label(self.fila_gamer, text="Modo Gamer · ¿Dónde va la cámara?:", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.cam_pos = tk.StringVar(value="arriba")
        tk.Radiobutton(self.fila_gamer, text="Arriba", variable=self.cam_pos, value="arriba",
                       bg=BG, fg=TEXTO, selectcolor=PANEL,
                       activebackground=BG,
                       ).pack(side="left", padx=3)
        tk.Radiobutton(self.fila_gamer, text="Abajo", variable=self.cam_pos, value="abajo",
                       bg=BG, fg=TEXTO, selectcolor=PANEL,
                       activebackground=BG,
                       ).pack(side="left")
        tk.Button(self.fila_gamer, text="Ver cómo queda", bg=AZUL_OSCURO, fg="white",
                  relief="flat", command=self._ver_preview_gamer).pack(side="left", padx=10)
        self.preview_label = tk.Label(main, bg=BG)

        self.fila_podcast = tk.Frame(main, bg=BG)
        tk.Label(self.fila_podcast, text="Modo Podcast · Ángulo:", bg=BG,
                 fg=SUAVE, font=("Segoe UI", 11)).pack(side="left")
        self.angulo_podcast = tk.StringVar(
            value=self.config_datos.get("angulo_podcast", "mitad"))
        for texto, valor in [("Dos personas · mitad y mitad", "mitad"),
                             ("Grupo · el que habla en un cuadrito", "grupo"),
                             ("El que habla grande · grupo en un cuadrito",
                              "hablante")]:
            tk.Radiobutton(self.fila_podcast, text=texto,
                           variable=self.angulo_podcast, value=valor,
                           bg=BG, fg=TEXTO, selectcolor=PANEL,
                           activebackground=BG,
                           command=self._angulo_cambio).pack(side="left",
                                                             padx=3)
        tk.Button(self.fila_podcast, text="Ver cómo queda", bg=AZUL_OSCURO,
                  fg="white", relief="flat",
                  command=self._ver_preview_podcast).pack(side="left", padx=10)

        fila3 = tk.Frame(main, bg=BG)
        fila3.pack(fill="x", pady=6)
        tk.Label(fila3, text="Tu marca de agua (una imagen sin fondo):", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.marca_path = None
        tk.Button(fila3, text="Subir mi imagen", bg=PANEL, fg=TEXTO, relief="flat",
                  command=self._elegir_marca).pack(side="left", padx=6, ipady=4)
        self.marca_label = tk.Label(fila3, text="Sin imagen todavía", bg=BG, fg=SUAVE,
                                    font=("Segoe UI", 10))
        self.marca_label.pack(side="left")

        fila_carpeta = tk.Frame(main, bg=BG)
        fila_carpeta.pack(fill="x", pady=6)
        tk.Label(fila_carpeta, text="¿Dónde se guarda todo en tu computadora?:", bg=BG,
                 fg=SUAVE, font=("Segoe UI", 11)).pack(side="left")
        tk.Button(fila_carpeta, text="Elegir carpeta", bg=PANEL, fg=TEXTO, relief="flat",
                  command=self._elegir_carpeta).pack(side="left", padx=6, ipady=4)
        self.carpeta_label = tk.Label(fila_carpeta, text="", bg=BG, fg=SUAVE,
                                      font=("Segoe UI", 10))
        self.carpeta_label.pack(side="left")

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

        tk.Button(main, text="CREAR MIS CLIPS", bg=AZUL, fg=SOBRE_AZUL,
                  font=("Segoe UI", 14, "bold"), relief="flat",
                  command=self._crear).pack(fill="x", pady=10, ipady=8)

    # ---------- Acciones ----------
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

    def _cambiar_modo(self, modo):
        if modo == "config":
            self._abrir_config()
            return
        if modo == "marca":
            self._elegir_marca()
            return
        if modo == "subtitulos":
            self.con_subtitulos = not self.con_subtitulos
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
            self._abrir_frutinovela()
            return
        if modo == "historial":
            self._abrir_historial()
            return
        if modo == "clientes":
            self._abrir_clientes()
            return
        if modo == "patrocinios":
            self._abrir_patrocinios()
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
        if modo in MODOS_TRABAJO:
            self._aplicar_estado_modo_ui(modo)
        for m, b in self.botones_modo.items():
            if m == "subtitulos":
                # Ese botón refleja si los subtítulos están prendidos;
                # no se apaga visualmente al cambiar de modo.
                b.config(bg=AZUL if self.con_subtitulos else PANEL,
                         fg=SOBRE_AZUL if self.con_subtitulos else SUAVE)
            else:
                b.config(bg=AZUL if m == modo else PANEL,
                         fg=SOBRE_AZUL if m == modo else SUAVE)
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
        if modo not in ("gamer", "podcast"):
            self.preview_label.pack_forget()
        if modo == "envivo":
            self.estado.config(
                text="Modo En vivo: pega el link de la transmisión y dale CREAR MIS CLIPS. "
                     "Se VE en vivo sin bajarlo completo y va sacando clips sobre la "
                     "marcha, dure lo que dure. Para detenerlo, dale CREAR MIS CLIPS "
                     "otra vez estando en este modo.")
        elif modo == "podcast":
            # La orientación NO se fuerza: manda la que el usuario
            # eligió (Vertical · Redes sociales / Horizontal · YouTube)
            # y la calidad elegida vale igual para las dos.
            if not self.con_subtitulos:
                # Se prenden los subtítulos directamente, sin volver a
                # entrar a _cambiar_modo (eso pisaba el modo y el menú).
                self.con_subtitulos = True
                self.botones_modo["subtitulos"].config(bg=AZUL, fg=SOBRE_AZUL)
            self.estado.config(
                text="Modo Podcast: elige el ángulo y la orientación "
                     "(Vertical · Redes sociales o Horizontal · YouTube); "
                     "busca los subtítulos del video para quemarlos en "
                     "los clips.")
        elif modo == "normal":
            self.estado.config(text="Analizando en vivo · Buscando momentos buenos")
        elif modo in ("caricatura", "fotonovela"):
            self.estado.config(
                text=f"Modo {modo.capitalize()}: pega el link o elige el video y dale "
                     "al botón grande; se convierte el video completo a ese estilo.")
        elif modo not in ("gamer",):
            self.estado.config(
                text="Esa parte se conecta en la siguiente fase. Por ahora usa Cortar, "
                     "En vivo, Gamer, Caricatura o Fotonovela.")
        # Si este modo ya tenía trabajo o progreso guardado, manda
        # SU texto de estado, no el texto de bienvenida del modo.
        if modo in MODOS_TRABAJO:
            est = self._estado_modo(modo)
            hilo = est.get("hilo")
            if (hilo is not None and hilo.is_alive()) \
                    or est["progreso"] or est["resultado"]:
                if est["estado"]:
                    self.estado.config(text=est["estado"])

    def _abrir_carpeta_clips(self):
        carpeta = self._carpeta_clips()
        os.makedirs(carpeta, exist_ok=True)
        try:
            os.startfile(carpeta)  # Windows
        except Exception:
            messagebox.showinfo("Mis clips", f"Tus clips están en:\n{carpeta}")

    def _abrir_publicar(self):
        import webbrowser
        win = tk.Toplevel(self)
        win.title("Publicar")
        win.configure(bg=BG)
        win.geometry("440x340")
        tk.Label(win, text="Publicar tu clip", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=16, pady=12)
        tk.Label(win, text="Elige la red: se abre su página oficial de subir "
                           "videos. Ahí entras con tu cuenta una sola vez y "
                           "subes el clip que hiciste.",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 10), wraplength=400,
                 justify="left").pack(anchor="w", padx=16)
        for nombre, url in [
            ("YouTube", "https://www.youtube.com/upload"),
            ("TikTok", "https://www.tiktok.com/upload"),
            ("Facebook (Reels)", "https://www.facebook.com/reel/create"),
            ("Instagram", "https://www.instagram.com/"),
        ]:
            tk.Button(win, text=nombre, bg=PANEL, fg=TEXTO, relief="flat",
                      font=("Segoe UI", 11),
                      command=lambda u=url: webbrowser.open(u)).pack(
                          fill="x", padx=16, pady=4, ipady=4)
        tk.Button(win, text="Cerrar", bg=AZUL, fg=SOBRE_AZUL, relief="flat",
                  font=("Segoe UI", 10, "bold"),
                  command=win.destroy).pack(pady=12, ipadx=20)

    def _fuente_local_o_descargada(self):
        tipo, fuente = self._fuente()
        if tipo == "archivo":
            return fuente
        if tipo == "link":
            carpeta = self._carpeta_descargas()
            if os.path.isdir(carpeta):
                for nombre in os.listdir(carpeta):
                    if nombre.startswith("video_completo."):
                        return os.path.join(carpeta, nombre)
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
                clip_engine.make_real_preview(fuente, destino)
                self.after(0, lambda: self._mostrar_preview(
                    destino,
                    "Previsualización real: arriba la cámara de la "
                    "persona y abajo tu video completo."))
            except Exception as e:
                self.after(0, lambda: self.estado.config(
                    text=f"No se pudo cargar la previsualización: {e}"))

        threading.Thread(target=trabajo, daemon=True).start()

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
            messagebox.showerror("ChipeoClip", str(e))
            return
        self._preview_img = img
        self.preview_label.config(image=img)
        self.preview_label.pack(anchor="w", pady=4)
        self.estado.config(text=texto)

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
        win.geometry("580x720")
        tk.Label(win, text="🤝 Patrocinios", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=16,
                                                     pady=12)
        tk.Label(win, text="Tus patrocinadores salen en el encabezado "
                           "de arriba del programa: 'Patrocinado por: ...'",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 10),
                 wraplength=520, justify="left").pack(anchor="w", padx=16)
        lista = tk.Listbox(win, bg=PANEL, fg=TEXTO, relief="flat",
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

        tk.Label(win, text="Agregar patrocinador:", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=16,
                                                     pady=(4, 2))
        ent_nombre = tk.Entry(win, bg=PANEL, fg=TEXTO,
                              insertbackground=TEXTO, relief="flat",
                              font=("Segoe UI", 10))
        ent_nombre.pack(fill="x", padx=16, ipady=4)
        tk.Label(win, text="Nombre", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=16)
        ent_enlace = tk.Entry(win, bg=PANEL, fg=TEXTO,
                              insertbackground=TEXTO, relief="flat",
                              font=("Segoe UI", 10))
        ent_enlace.pack(fill="x", padx=16, ipady=4)
        tk.Label(win, text="Enlace (debe empezar con https://)", bg=BG,
                 fg=SUAVE, font=("Segoe UI", 9)).pack(anchor="w", padx=16)
        fila_logo = tk.Frame(win, bg=BG)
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
        tk.Label(win, text="Logo (opcional): una imagen PNG o JPG",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 9)).pack(anchor="w",
                                                             padx=16)
        tk.Label(win, text="El logo sale SOBRE los clips, como la marca "
                           "de agua, pero con animación:",
                 bg=BG, fg=TEXTO, font=("Segoe UI", 10, "bold")).pack(
                     anchor="w", padx=16, pady=(8, 2))
        var_anim = tk.StringVar(value="Suave (aparece y desaparece "
                                      "poco a poco)")
        combo_anim = ttk.Combobox(
            win, textvariable=var_anim, state="readonly",
            values=["Suave (aparece y desaparece poco a poco)",
                    "Desliza desde una esquina",
                    "De izquierda a derecha",
                    "Sube y se va",
                    "Zoom (entra agrandándose)",
                    "Sin animación (fijo mientras dura)"],
            font=("Segoe UI", 10))
        combo_anim.pack(fill="x", padx=16, ipady=2)
        tk.Label(win, text="Animación del logo en los clips", bg=BG,
                 fg=SUAVE, font=("Segoe UI", 9)).pack(anchor="w", padx=16)
        var_pos = tk.StringVar(value="abajo-derecha")
        fila_pos = tk.Frame(win, bg=BG)
        fila_pos.pack(fill="x", padx=16)
        for texto_pos, valor_pos in [("Abajo · derecha", "abajo-derecha"),
                                     ("Abajo · izquierda", "abajo-izquierda"),
                                     ("Arriba · derecha", "arriba-derecha"),
                                     ("Arriba · izquierda", "arriba-izquierda")]:
            tk.Radiobutton(fila_pos, text=texto_pos, variable=var_pos,
                           value=valor_pos, bg=BG, fg=TEXTO,
                           selectcolor=PANEL,
                           activebackground=BG).pack(side="left", padx=2)
        fila_tiempos = tk.Frame(win, bg=BG)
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
        tk.Checkbutton(win, text="Mostrar en los clips", variable=var_enclips,
                       bg=BG, fg=TEXTO, selectcolor=PANEL,
                       activebackground=BG, font=("Segoe UI", 10)).pack(
                           anchor="w", padx=16, pady=2)

        _ANIM_POR_TEXTO = {
            "Suave (aparece y desaparece poco a poco)": "suave",
            "Desliza desde una esquina": "desliza",
            "De izquierda a derecha": "izquierda",
            "Sube y se va": "sube",
            "Zoom (entra agrandándose)": "zoom",
            "Sin animación (fijo mientras dura)": "fijo",
        }

        def agregar():
            try:
                agregar_patrocinador(
                    ent_nombre.get(), ent_enlace.get(),
                    logo=ent_logo.get(),
                    animacion=_ANIM_POR_TEXTO.get(var_anim.get(), "suave"),
                    posicion=var_pos.get(),
                    segundos=var_seg.get(), repetir=var_rep.get(),
                    en_clips=var_enclips.get())
            except ValueError as e:
                messagebox.showerror("Patrocinios", str(e))
                return
            registrar_evento("patrocinador_agregado",
                             ent_nombre.get().strip())
            ent_nombre.delete(0, "end")
            ent_enlace.delete(0, "end")
            ent_logo.delete(0, "end")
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

        fila_botones = tk.Frame(win, bg=BG)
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
        win.geometry("470x600")
        tk.Label(win, text="⚙ Configuración", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=16, pady=12)
        tk.Label(win, text="Carpeta donde se guardan las descargas y los clips:",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 10)).pack(anchor="w", padx=16)
        fila = tk.Frame(win, bg=BG)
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

        tk.Label(win, text="Inicio del programa:", bg=BG, fg=TEXTO,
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

        tk.Checkbutton(win, text="Iniciar con Windows", variable=var_win,
                       command=cambiar_inicio_windows, bg=BG, fg=TEXTO,
                       selectcolor=PANEL, activebackground=BG,
                       activeforeground=TEXTO, font=("Segoe UI", 10),
                       anchor="w").pack(fill="x", padx=16)
        tk.Checkbutton(win, text="Iniciar minimizado", variable=var_min,
                       command=cambiar_inicio_minimizado, bg=BG, fg=TEXTO,
                       selectcolor=PANEL, activebackground=BG,
                       activeforeground=TEXTO, font=("Segoe UI", 10),
                       anchor="w").pack(fill="x", padx=16)

        tk.Label(win, text="Tema:", bg=BG, fg=TEXTO,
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

        fila_tema = tk.Frame(win, bg=BG)
        fila_tema.pack(anchor="w", padx=16)
        for valor, texto in [("oscuro", "Oscuro"), ("claro", "Claro")]:
            tk.Radiobutton(fila_tema, text=texto, variable=var_tema,
                           value=valor, command=cambiar_tema, bg=BG,
                           fg=TEXTO, selectcolor=PANEL, activebackground=BG,
                           activeforeground=TEXTO,
                           font=("Segoe UI", 10)).pack(side="left", padx=4)

        tk.Label(win, text="Correo del programa (contacto y soporte):",
                 bg=BG, fg=TEXTO, font=("Segoe UI", 11, "bold")).pack(
                     anchor="w", padx=16, pady=(16, 2))
        fila_correo = tk.Frame(win, bg=BG)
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
        tk.Label(win, text="Es el correo oficial de ChipeoClip: se muestra "
                           "junto a la Licencia como correo de soporte.",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 9), wraplength=420,
                 justify="left").pack(anchor="w", padx=16, pady=(2, 0))

        tk.Label(win, text=f"Versión del programa: {VERSION}", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(14, 2))
        tk.Label(win, text="El programa se actualiza solo: si hay una versión "
                           "nueva, te avisa arriba con un botón para actualizar.",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 10), wraplength=420,
                 justify="left").pack(anchor="w", padx=16)
        tk.Button(win, text="Cerrar", bg=AZUL, fg=SOBRE_AZUL, relief="flat",
                  font=("Segoe UI", 10, "bold"),
                  command=win.destroy).pack(pady=16, ipadx=20)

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
        tk.Label(win, text="👥 Clientes", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=16,
                                                     pady=12)
        lbl_resumen = tk.Label(win, text="", bg=BG, fg=TEXTO,
                               font=("Segoe UI", 11, "bold"))
        lbl_resumen.pack(anchor="w", padx=16)
        tk.Label(win, text="Resumen general de esta instalación:",
                 bg=BG, fg=AZUL, font=("Segoe UI", 10, "bold")).pack(
                     anchor="w", padx=16, pady=(6, 0))
        lbl_general = tk.Label(win, text="", bg=BG, fg=SUAVE,
                               font=("Segoe UI", 10), wraplength=560,
                               justify="left")
        lbl_general.pack(anchor="w", padx=16)

        # ---------- Generador de licencias (solo dueño, 1.13) ------
        # Esta ventana ya solo la abre el dueño; se refuerza con la
        # misma verificación antes de mostrar la sección.
        if licencia_guardada_es_dueno():
            tk.Label(win, text="🎁 Generar licencia", bg=BG, fg=TEXTO,
                     font=("Segoe UI", 11, "bold")).pack(
                         anchor="w", padx=16, pady=(10, 2))
            fila_tipo = tk.Frame(win, bg=BG)
            fila_tipo.pack(fill="x", padx=16)
            var_tipo_gen = tk.StringVar(value="licencia")
            tk.Radiobutton(
                fila_tipo, text="Licencia ChipeoClip",
                variable=var_tipo_gen, value="licencia", bg=BG,
                fg=TEXTO, selectcolor=PANEL, activebackground=BG,
                activeforeground=TEXTO,
                font=("Segoe UI", 10)).pack(side="left")
            tk.Radiobutton(
                fila_tipo, text="Fruti Novela", variable=var_tipo_gen,
                value="fruti", bg=BG, fg=TEXTO, selectcolor=PANEL,
                activebackground=BG, activeforeground=TEXTO,
                font=("Segoe UI", 10)).pack(side="left", padx=10)
            fila_dias = tk.Frame(win, bg=BG)
            fila_dias.pack(fill="x", padx=16, pady=(4, 0))
            tk.Label(fila_dias, text="Días de vigencia:", bg=BG,
                     fg=TEXTO, font=("Segoe UI", 10)).pack(side="left")
            var_dias_gen = tk.StringVar(value="30")
            for _d in ("7", "30", "90", "365"):
                tk.Radiobutton(
                    fila_dias, text=_d, variable=var_dias_gen,
                    value=_d, bg=BG, fg=TEXTO, selectcolor=PANEL,
                    activebackground=BG, activeforeground=TEXTO,
                    font=("Segoe UI", 10)).pack(side="left", padx=2)
            ent_dias_gen = tk.Entry(fila_dias, width=6, bg=PANEL,
                                    fg=TEXTO, insertbackground=TEXTO,
                                    relief="flat",
                                    font=("Segoe UI", 10))
            ent_dias_gen.pack(side="left", padx=(8, 2))
            tk.Label(fila_dias, text="u otro número de días", bg=BG,
                     fg=SUAVE, font=("Segoe UI", 9)).pack(side="left")
            ent_gen_nombre = tk.Entry(win, bg=PANEL, fg=TEXTO,
                                      insertbackground=TEXTO,
                                      relief="flat",
                                      font=("Segoe UI", 10))
            ent_gen_nombre.pack(fill="x", padx=16, pady=(6, 0), ipady=4)
            tk.Label(win, text="Nombre del cliente (opcional: si lo "
                               "escribes, la licencia queda registrada)",
                     bg=BG, fg=SUAVE, font=("Segoe UI", 9)).pack(
                         anchor="w", padx=16)
            ent_gen_correo = tk.Entry(win, bg=PANEL, fg=TEXTO,
                                      insertbackground=TEXTO,
                                      relief="flat",
                                      font=("Segoe UI", 10))
            ent_gen_correo.pack(fill="x", padx=16, ipady=4)
            tk.Label(win, text="Correo del cliente (opcional)",
                     bg=BG, fg=SUAVE, font=("Segoe UI", 9)).pack(
                         anchor="w", padx=16)
            lbl_clave_gen = tk.Label(win, text="", bg=PANEL, fg=AZUL,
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
                        dias, var_tipo_gen.get())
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
                        f"{var_tipo_gen.get()}")
                    ent_gen_nombre.delete(0, "end")
                    ent_gen_correo.delete(0, "end")
                    refrescar()
                else:
                    registrar_evento(
                        "licencia_generada",
                        f"(sin registrar) · {dias} días · "
                        f"{var_tipo_gen.get()}")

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

            fila_gen = tk.Frame(win, bg=BG)
            fila_gen.pack(fill="x", padx=16, pady=(6, 2))
            tk.Button(fila_gen, text="🎁 Generar licencia", bg=AZUL,
                      fg=SOBRE_AZUL, relief="flat",
                      font=("Segoe UI", 10, "bold"),
                      command=generar).pack(side="left")
            tk.Button(fila_gen, text="Copiar clave", bg=PANEL,
                      fg=TEXTO, relief="flat", font=("Segoe UI", 10),
                      command=copiar_generada).pack(side="left", padx=8)

        lista = tk.Listbox(win, bg=PANEL, fg=TEXTO, relief="flat",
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
                lista.insert(
                    "end",
                    f"{c.get('nombre', '')} · {c.get('correo', '')} · "
                    f"serie {c.get('serie', '')} · desde "
                    f"{c.get('fecha_registro', '')} · {vence_txt} · "
                    f"{estado_txt}")
                series_en_lista.append(c.get("serie", ""))
            if not clientes:
                lista.insert("end", "Todavía no hay clientes registrados.")

        tk.Label(win, text="Agregar cliente:", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=16,
                                                     pady=(4, 2))
        ent_nombre = tk.Entry(win, bg=PANEL, fg=TEXTO,
                              insertbackground=TEXTO, relief="flat",
                              font=("Segoe UI", 10))
        ent_nombre.pack(fill="x", padx=16, ipady=4)
        tk.Label(win, text="Nombre", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=16)
        ent_correo = tk.Entry(win, bg=PANEL, fg=TEXTO,
                              insertbackground=TEXTO, relief="flat",
                              font=("Segoe UI", 10))
        ent_correo.pack(fill="x", padx=16, ipady=4)
        tk.Label(win, text="Correo", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=16)
        ent_clave = tk.Entry(win, bg=PANEL, fg=TEXTO,
                             insertbackground=TEXTO, relief="flat",
                             font=("Segoe UI", 10), show="•")
        ent_clave.pack(fill="x", padx=16, ipady=4)
        tk.Label(win, text="Clave de licencia (CC-...)", bg=BG, fg=SUAVE,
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

        fila_botones = tk.Frame(win, bg=BG)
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
        tk.Label(win, text="Nota honesta: este registro vive en esta "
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

    def _activar(self):
        clave = self.clave.get().strip().upper()
        if not clave:
            messagebox.showinfo("Licencia", "Escribe tu clave de licencia.")
            return
        if not clave_valida(clave):
            messagebox.showerror("Licencia", "Esa clave no es válida. Revísala bien.")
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
        registrar_evento("licencia_activada",
                         f"Serie {clave.split('-')[1]}")
        messagebox.showinfo("Licencia", "¡Listo! Tu licencia quedó activada y oculta.")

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

    def _actualizar(self):
        if not getattr(sys, "frozen", False):
            messagebox.showinfo("Actualizar", "Estás corriendo el programa en modo "
                                              "prueba; la actualización automática "
                                              "funciona en el .exe instalado.")
            return
        self.banner_label.config(text="Descargando la actualización… no cierres el programa.")

        def trabajo():
            try:
                destino_tmp = os.path.join(os.environ.get("TEMP", "."),
                                           "ChipeoClip_nuevo.exe")
                # Descarga verificada: se comprueba que el archivo bajó
                # COMPLETO antes de reemplazar el programa. Si la descarga
                # se corta, no se toca el exe bueno (eso causaba el error
                # "Failed to load Python DLL" de la 1.7).
                req = urllib.request.Request(
                    URL_EXE_NUEVO, headers={"User-Agent": "ChipeoClip"})
                with urllib.request.urlopen(req, timeout=120) as r:
                    esperado = r.headers.get("Content-Length")
                    esperado = int(esperado) if esperado else 0
                    with open(destino_tmp, "wb") as f:
                        shutil.copyfileobj(r, f, 1024 * 256)
                real = os.path.getsize(destino_tmp)
                if esperado and real != esperado:
                    raise IOError(
                        f"la descarga se cortó ({real} de {esperado} bytes)")
                if real < 10_000_000:
                    raise IOError("la descarga llegó incompleta")
                with open(destino_tmp, "rb") as f:
                    if f.read(2) != b"MZ":
                        raise IOError("el archivo descargado no es válido")
                actual = sys.executable
                bat = os.path.join(os.environ.get("TEMP", "."), "chipeo_update.bat")
                with open(bat, "w", encoding="utf-8") as f:
                    f.write("@echo off\n")
                    f.write("timeout /t 3 /nobreak >nul\n")
                    f.write(f'move /y "{destino_tmp}" "{actual}"\n')
                    f.write(f'start "" "{actual}"\n')
                    f.write('del "%~f0"\n')
                subprocess.Popen(["cmd", "/c", bat], creationflags=0x08000000)
                self.after(0, self.destroy)
            except Exception as e:
                mensaje = f"No se pudo descargar la actualización: {e}"
                self.after(0, lambda: messagebox.showerror(
                    "Actualizar", mensaje))

        threading.Thread(target=trabajo, daemon=True).start()

    # ---------- Fruti Novela (módulo que se vende aparte) ----------
    def _cargar_frutinovela(self):
        self.fruti_activa = False
        try:
            if os.path.isfile(ARCHIVO_FRUTINOVELA):
                with open(ARCHIVO_FRUTINOVELA, encoding="utf-8") as f:
                    clave = f.read().strip()
                self.fruti_activa = clave_fruti_valida(clave)
        except Exception:
            self.fruti_activa = False

    def _abrir_frutinovela(self):
        win = tk.Toplevel(self)
        win.title("Fruti Novela")
        win.configure(bg=BG)
        win.geometry("540x720")
        tk.Label(win, text="🍓 Fruti Novela", bg=BG, fg=TEXTO,
                 font=("Segoe UI", 16, "bold")).pack(anchor="w", padx=16,
                                                      pady=(14, 2))
        if not self.fruti_activa:
            tk.Label(win, text="Esta opción se compra aparte.\n"
                               "Si ya la compraste, escribe tu clave de "
                               "Fruti Novela:",
                     bg=BG, fg=SUAVE, justify="left").pack(anchor="w",
                                                            padx=16, pady=6)
            entrada = tk.Entry(win, show="•", font=("Segoe UI", 12))
            entrada.pack(fill="x", padx=16, pady=6)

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
                win.destroy()
                self._abrir_frutinovela()

            tk.Button(win, text="Activar Fruti Novela", bg=AZUL, fg=SOBRE_AZUL,
                      font=("Segoe UI", 12, "bold"),
                      command=activar).pack(padx=16, pady=10)
            return

        tk.Label(win, text="¿Cuántos capítulos quieres?",
                 bg=BG, fg=TEXTO, font=("Segoe UI", 12)).pack(anchor="w",
                                                              padx=16, pady=6)
        capitulos = tk.Spinbox(win, from_=1, to=12, width=6,
                               font=("Segoe UI", 12))
        capitulos.pack(anchor="w", padx=16)
        tk.Label(win, text="Calidad del video:",
                 bg=BG, fg=TEXTO, font=("Segoe UI", 12)).pack(anchor="w",
                                                              padx=16,
                                                              pady=(12, 4))
        # Valor interno que entiende fruti_engine -> texto para el usuario
        calidades_fruti = [("720", "720 · Rápida"),
                           ("1080", "1080 · Vertical (Reels y Shorts)"),
                           ("2k", "2K · Más calidad, tarda más"),
                           ("4k", "4K · La mejor calidad, tarda mucho más")]
        calidad_fruti = tk.StringVar(value="1080")
        fila_calidad = tk.Frame(win, bg=BG)
        fila_calidad.pack(anchor="w", padx=16)
        for valor, texto in calidades_fruti:
            # Una opción por fila: con 4 calidades no caben en una sola
            # línea dentro de la ventana.
            tk.Radiobutton(fila_calidad, text=texto, variable=calidad_fruti,
                           value=valor, bg=BG, fg=TEXTO, selectcolor=PANEL,
                           activebackground=BG,
                           font=("Segoe UI", 11)).pack(anchor="w")
        tk.Label(win, text="Pega o escribe tu guion aquí "
                           "(una línea por personaje, así: FRESA: tu texto):",
                 bg=BG, fg=TEXTO, font=("Segoe UI", 12)).pack(anchor="w",
                                                              padx=16,
                                                              pady=(12, 4))
        caja = tk.Text(win, height=12, font=("Segoe UI", 11), wrap="word")
        caja.pack(fill="both", expand=True, padx=16)
        estado_fruti = tk.Label(win, text="", bg=BG, fg=AZUL,
                                font=("Segoe UI", 11, "bold"), justify="left",
                                wraplength=480)
        estado_fruti.pack(anchor="w", padx=16, pady=(8, 0))

        def _fruti_ui(fn):
            # Agenda cambios de pantalla en el hilo principal; si la
            # ventana ya se cerró, no pasa nada.
            def seguro():
                try:
                    if win.winfo_exists():
                        fn()
                except Exception:
                    pass
            try:
                win.after(0, seguro)
            except Exception:
                pass

        def crear():
            # Todo lo de la pantalla se lee aquí, en el hilo principal.
            guion = caja.get("1.0", "end").strip()
            if not guion:
                messagebox.showerror("Fruti Novela",
                                     "Primero pega o escribe tu guion.")
                return
            if fruti_engine is None:
                messagebox.showerror(
                    "Fruti Novela",
                    "Falta el motor de la Fruti Novela en este programa. "
                    "Actualiza ChipeoClip a la última versión.")
                return
            try:
                _titulo, dialogos = fruti_engine.parse_guion(guion)
            except Exception:
                dialogos = []
            if not dialogos:
                messagebox.showerror(
                    "Fruti Novela",
                    "Tu guion no tiene líneas que el programa entienda.\n"
                    "Escribe una línea por personaje, así:\n"
                    "FRESA: ¡Banana! ¡Te vi hablando con la Piña!\n"
                    "BANANA: No es lo que tú crees...")
                return
            try:
                n = int(capitulos.get())
            except Exception:
                n = 3
            n = max(1, min(12, n))
            calidad = calidad_fruti.get()
            carpeta = os.path.join(self.carpeta_base, "fruti_novela")
            try:
                os.makedirs(carpeta, exist_ok=True)
                import datetime
                nombre = ("pedido_" +
                          datetime.datetime.now().strftime("%Y%m%d_%H%M%S") +
                          ".txt")
                with open(os.path.join(carpeta, nombre), "w",
                          encoding="utf-8") as f:
                    f.write(f"Capítulos: {n}\nCalidad: {calidad}\n\n"
                            f"GUION:\n{guion}\n")
            except Exception:
                messagebox.showerror("Fruti Novela",
                                     "No se pudo guardar tu pedido.")
                return

            # El mismo tope diario de la versión gratis aplica a
            # los capítulos: cada capítulo cuenta como un video.
            puede, info = puede_crear_video_hoy(self.config_datos)
            if not puede:
                registrar_evento(
                    "limite_dia_alcanzado",
                    f"Fruti Novela · versión gratis: "
                    f"{info['usados']}/{info['limite']} videos hoy")
                messagebox.showwarning(
                    "Límite de hoy",
                    "Llegaste al límite de hoy: la versión gratis "
                    f"deja crear hasta {info['limite']} videos por "
                    "día.\n\nVuelve mañana o activa tu licencia "
                    "para seguir creando sin límite de videos por día.")
                return

            boton_crear.config(state="disabled")
            estado_fruti.config(text="Empezando la producción…")

            def trabajo():
                # Hilo de trabajo: NUNCA toca la pantalla directamente;
                # todo mensaje va por _fruti_ui (after en el hilo principal).
                try:
                    guiones = dividir_guion_en_capitulos(guion, n)
                    hechos = []
                    for i, guion_cap in enumerate(guiones, start=1):
                        _fruti_ui(lambda i=i: estado_fruti.config(
                            text=f"Produciendo capítulo {i} de {n}… "
                                 "esto puede tardar unos minutos."))
                        salida = os.path.join(carpeta, f"capitulo_{i}.mp4")
                        info = fruti_engine.producir_capitulo(
                            guion_cap, salida, calidad=calidad)
                        hechos.append(info)
                        registrar_evento("fruti_capitulo", salida)
                        registrar_video_creado_hoy()
                    nombres = "\n".join(
                        os.path.basename(h["salida"]) for h in hechos)
                    _fruti_ui(lambda: estado_fruti.config(
                        text="¡Listo! Tu Fruti Novela quedó hecha."))
                    _fruti_ui(lambda: messagebox.showinfo(
                        "Fruti Novela",
                        f"¡Listo! Se produjeron {len(hechos)} capítulo(s) "
                        f"en vertical, listos para Instagram, TikTok, "
                        f"Facebook y YouTube.\n\n{nombres}\n\n"
                        f"Carpeta donde quedaron:\n{carpeta}"))
                except Exception as e:
                    detalle = str(e) or e.__class__.__name__
                    registrar_evento("error", f"Fruti Novela: {detalle}")
                    _fruti_ui(lambda: estado_fruti.config(
                        text="Hubo un problema; no se terminó la producción."))
                    _fruti_ui(lambda: messagebox.showerror(
                        "Fruti Novela",
                        "No se pudo producir tu Fruti Novela.\n\n"
                        f"Detalle: {detalle}\n\n"
                        "Revisa tu guion y tu conexión a internet "
                        "(las voces la necesitan) e inténtalo de nuevo. "
                        "El programa sigue abierto."))
                finally:
                    _fruti_ui(lambda: boton_crear.config(state="normal"))

            threading.Thread(target=trabajo, daemon=True).start()

        boton_crear = tk.Button(win, text="CREAR MI FRUTI NOVELA", bg=AZUL,
                                fg=SOBRE_AZUL, font=("Segoe UI", 13, "bold"),
                                command=crear)
        boton_crear.pack(padx=16, pady=12)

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

    def _cargar_licencia(self):
        import datetime
        try:
            with open(ARCHIVO_LICENCIA, encoding="utf-8") as f:
                contenido = f.read().strip()
            if "|" in contenido:
                clave, fecha_txt = contenido.split("|", 1)
                fecha = datetime.date.fromisoformat(fecha_txt.strip())
            else:
                clave, fecha = contenido, datetime.date.today()
            if clave_valida(clave):
                self.lic_estado.config(text="Licencia activada ✓")
                self.lic_vence.config(text=texto_vigencia(clave, fecha))
        except (OSError, ValueError):
            pass

    def _progreso(self, valor):
        # El motor llama esto desde un hilo de trabajo: la pantalla solo
        # se toca en el hilo principal, así que se agenda con after(0).
        self.after(0, self._progreso_ui, int(valor))

    def _progreso_ui(self, valor):
        self.barra["value"] = valor
        self.porcentaje.config(text=f"{valor}%")

    def _al_cerrar(self):
        """Al cerrar la ventana se detienen limpio los monitores
        en vivo de cualquier modo (su ffmpeg se cierra solo)."""
        for est in self.modos_estado.values():
            ev = est.get("stop_event")
            if ev is not None:
                try:
                    ev.set()
                except Exception:
                    pass
        self.destroy()

    # ---------- Estado independiente por modo (1.14) ----------
    def _estado_modo(self, modo):
        if modo not in self.modos_estado:
            self.modos_estado[modo] = _estado_modo_nuevo()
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
            est["marca"] = self.marca_path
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
        self.marca_path = est["marca"]
        self.marca_label.config(
            text=os.path.basename(est["marca"]) if est["marca"]
            else "Sin imagen todavía")
        self.resultado.config(text=est["resultado"])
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

    def _mostrar_error_modo(self, modo, mensaje):
        registrar_evento("error", mensaje)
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
        self.after(0, lambda: messagebox.showerror("ChipeoClip", mensaje))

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
            except Exception as e:
                self._mostrar_error(str(e))

        threading.Thread(target=trabajo, daemon=True).start()

    def _trabajo_en_vivo(self, datos, fuente):
        """Modo En vivo (1.14): se VE el stream en continuo con
        clip_engine.monitor_live y se van sacando clips sobre la
        marcha. Corre en el hilo de ESTE modo; su progreso es
        estado (tiempo viendo + clips), no un porcentaje total.
        NOTA sobre los botones de últimos 5/2/1 minutos: el buffer
        rodante queda en <salida del modo>/_buffer_en_vivo con los
        últimos 10 minutos en segmentos seg_*.mp4, listo para que
        esos botones corten de ahí sin parar el monitoreo; la
        conexión de esos botones a este buffer queda pendiente
        para no complicar esta versión."""
        import threading as _th
        modo = "envivo"
        est = self._estado_modo(modo)
        stop_event = _th.Event()
        est["stop_event"] = stop_event
        est["clips_live"] = []
        salida = datos["salida"]

        def _fmt(segundos):
            s = int(segundos)
            return f"{s // 3600}:{(s % 3600) // 60:02d}:{s % 60:02d}"

        def on_status(info):
            texto = (f"Viendo en vivo · {_fmt(info['viendo_segundos'])}"
                     f" viendo · {info['clips']} clip(s) sacados")
            est["live_tiempo"] = _fmt(info["viendo_segundos"])
            self._set_estado_modo(modo, texto)
            if self.modo == modo:
                self.after(0, lambda: self._live_ui_tick(est))

        def on_clip(ruta):
            est["clips_live"].append(ruta)
            registrar_evento("clip_creado", ruta)
            registrar_video_creado_hoy()
            self._set_resultado_modo(
                modo, "Clips del en vivo en " + salida + ":\n" +
                "\n".join(os.path.basename(c) for c in est["clips_live"]))

        registrar_evento("trabajo_inicio", f"modo envivo · link: {fuente}")
        try:
            res = clip_engine.monitor_live(
                fuente, salida, on_status=on_status, on_clip=on_clip,
                stop_event=stop_event, segment_seconds=60,
                buffer_minutes=10, clip_seconds=datos["duracion"],
                vertical=datos["vertical"], calidad=datos["calidad"],
                watermark_image=datos["marca"],
                patrocinio=datos["patrocinio"])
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
            else:
                registrar_evento(
                    "trabajo_sin_clip",
                    "En vivo terminó sin momentos sobre el umbral.")
        except Exception as e:
            registrar_evento("trabajo_sin_clip", str(e))
            self._mostrar_error_modo(modo, str(e))
        finally:
            est["stop_event"] = None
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
            "patrocinio": patrocinio_activo_para_clips(),
            "marca": self.marca_path,
            "con_subs": self.con_subtitulos,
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
            if modo_trabajo == "envivo" and tipo == "link":
                self._trabajo_en_vivo(datos, fuente)
                return
            registrar_evento(
                "trabajo_inicio",
                f"modo {datos['modo']} · {tipo}: {fuente}")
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
                else:
                    entrada = fuente
                    prog(30)
                subs = None
                if tipo == "link" and datos["con_subs"]:
                    set_estado("Buscando los subtítulos del video…")
                    subs = clip_engine.download_subtitles(
                        fuente, datos["descargas"])
                    if not subs:
                        set_estado(
                            "Ese video no traía subtítulos; sigo sin ellos.")
                if datos["modo"] in ("caricatura", "fotonovela"):
                    set_estado(
                        f"Convirtiendo el video a {datos['modo']}…")
                    salida_video = clip_engine.make_styled_video(
                        entrada, salida,
                        estilo=datos["modo"],
                        vertical=datos["vertical"],
                        calidad=datos["calidad"],
                        watermark_image=datos["marca"],
                        progress=prog)
                    prog(100)
                    set_estado("¡Listo! Tu video convertido está hecho.")
                    set_resultado("Video creado en:\n" + salida_video)
                    if datos["patrocinio"]:
                        try:
                            clip_engine.agregar_patrocinio(
                                salida_video, datos["patrocinio"])
                        except Exception:
                            pass
                    registrar_evento("clip_creado", salida_video)
                    registrar_video_creado_hoy()
                    registrar_evento(
                        "trabajo_con_clip",
                        f"Video convertido ({datos['modo']}): "
                        f"{os.path.basename(salida_video)}")
                    return
                if datos["modo"] == "podcast":
                    set_estado(
                        "Cortando tus clips de Podcast con el ángulo "
                        "elegido…")
                    clips = clip_engine.make_podcast_clips(
                        entrada, salida,
                        clip_seconds=datos["duracion"],
                        clip_count=datos["cantidad"],
                        angulo=datos["angulo"],
                        watermark_image=datos["marca"],
                        progress=prog,
                        calidad=datos["calidad"],
                        subtitle_file=subs,
                        vertical=datos["vertical"],
                        patrocinio=datos["patrocinio"])
                elif datos["modo"] == "gamer":
                    set_estado("Cortando tus clips en modo Gamer…")
                    clips = clip_engine.make_gamer_clips(
                        entrada, salida,
                        clip_seconds=datos["duracion"],
                        clip_count=datos["cantidad"],
                        cam_position=datos["cam_pos"],
                        watermark_image=datos["marca"],
                        progress=prog,
                        calidad=datos["calidad"],
                        patrocinio=datos["patrocinio"])
                else:
                    set_estado("Cortando tus clips…")
                    clips = clip_engine.make_clips(
                        entrada, salida,
                        clip_seconds=datos["duracion"],
                        clip_count=datos["cantidad"],
                        vertical=datos["vertical"],
                        watermark_image=datos["marca"],
                        progress=prog,
                        calidad=datos["calidad"],
                        subtitle_file=subs,
                        patrocinio=datos["patrocinio"])
                prog(100)
                set_estado("¡Listo! Tus clips están hechos.")
                set_resultado(
                    "Clips creados en " + salida + ":\n" +
                    "\n".join(os.path.basename(c) for c in clips))
                if clips:
                    for ruta_clip in clips:
                        registrar_evento("clip_creado", ruta_clip)
                        registrar_video_creado_hoy()
                    registrar_evento(
                        "trabajo_con_clip",
                        f"{len(clips)} clip(s) creados en {salida}")
                else:
                    registrar_evento(
                        "trabajo_sin_clip",
                        "El motor terminó pero no devolvió ningún clip.")
            except Exception as e:
                registrar_evento("trabajo_sin_clip", str(e))
                self._mostrar_error_modo(modo_trabajo, str(e))

        hilo = threading.Thread(target=trabajo, daemon=True)
        self._estado_modo(modo_trabajo)["hilo"] = hilo
        hilo.start()


if __name__ == "__main__":
    App().mainloop()
