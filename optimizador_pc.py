# -*- coding: utf-8 -*-
"""
Optimizador de PC — BASE de la versión 1.18 de ChipeoClip.

UNA sola cosa hace este módulo: al abrirse el programa, analiza la
computadora donde está instalado (tarjeta gráfica, procesador y
memoria RAM) y calcula un PERFIL DE TRABAJO ajustado a ESA máquina:

- En una PC potente exprime todo: codifica con la tarjeta gráfica,
  decodifica con la gráfica, hace varios clips a la vez y guarda
  buffers grandes.
- En una PC débil se ajusta a lo que hay: un clip a la vez, todos
  los hilos del procesador y buffers chicos, para que igual vaya
  lo más rápido posible sin trabarse.

Es independiente a propósito (base de la 1.18): no importa nada de
chipeoclip.py ni de clip_engine.py, no usa dependencias nuevas
(solo la librería estándar) y se puede probar solo:

    python3 optimizador_pc.py

devuelve en pantalla el hardware detectado y el perfil calculado.

El día que se monte sobre la 1.17, la app lo llama UNA vez al
abrir, guarda el perfil en config.json (clave "perfil_pc") y el
motor (clip_engine.py) lee de ahí el encoder, el paralelismo, los
fragmentos de descarga y los buffers. Ver BASE_118.md.

NOTA WINDOWS: la detección de ENCODERS de ffmpeg (la que decide si
la GPU sirve de verdad) funciona igual en Windows porque prueba a
codificar un frame real. Los NOMBRES de la GPU/CPU en Windows se
leen con PowerShell/CIM y la RAM con ctypes (GlobalMemoryStatusEx):
ese camino está escrito y marcado, pero NO está probado en esta VM
(esto es Linux). Si algo de eso falla en Windows, el módulo no se
rompe: sigue con lo que sí pudo detectar (núcleos, encoders).
"""

import json
import os
import shutil
import subprocess
import sys

# ------------------------------------------------------------------
# Localizar ffmpeg igual que lo hace clip_engine.py: primero junto
# al ejecutable / junto a este archivo, después en el PATH.
# ------------------------------------------------------------------


def _ruta_ffmpeg():
    nombre = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    bases = []
    if getattr(sys, "frozen", False):
        bases.append(os.path.dirname(os.path.abspath(sys.executable)))
    bases.append(os.path.dirname(os.path.abspath(__file__)))
    bases.append(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))  # la carpeta de la app (1.18)
    for base in bases:
        cand = os.path.join(base, nombre)
        if os.path.isfile(cand):
            return cand
    return shutil.which(nombre) or nombre


FFMPEG = _ruta_ffmpeg()

# Proveedores de GPU, en el mismo orden y con las mismas etiquetas
# que ya usa clip_engine.py (1.16/1.17): (proveedor, codec, etiqueta,
# hwaccel de decodificación, es_dedicada).
_PROVEEDORES_GPU = (
    ("nvidia", "h264_nvenc", "tu tarjeta gráfica NVIDIA", "cuda", True),
    ("amd", "h264_amf", "tu tarjeta gráfica AMD", "d3d11va", True),
    ("intel", "h264_qsv", "tu tarjeta gráfica Intel (QuickSync)",
     "qsv", False),
)


# ------------------------------------------------------------------
# Detección de hardware
# ------------------------------------------------------------------


def _ram_total_gb():
    """RAM total en GB (float) o None si no se pudo leer."""
    # Linux/macOS: sysconf (librería estándar).
    try:
        paginas = os.sysconf("SC_PHYS_PAGES")
        tam = os.sysconf("SC_PAGE_SIZE")
        if paginas and tam:
            return paginas * tam / float(1024 ** 3)
    except (ValueError, OSError, AttributeError):
        pass
    # Linux: /proc/meminfo.
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            for linea in f:
                if linea.startswith("MemTotal:"):
                    return int(linea.split()[1]) / float(1024 ** 2)
    except OSError:
        pass
    # CAMINO WINDOWS (no probado en esta VM): GlobalMemoryStatusEx
    # por ctypes, sin dependencias.
    if os.name == "nt":
        try:
            import ctypes

            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            estado = _MEMORYSTATUSEX()
            estado.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(
                    ctypes.byref(estado)):
                return estado.ullTotalPhys / float(1024 ** 3)
        except Exception:
            pass
    return None


def _nombre_cpu():
    """Nombre del procesador (best effort) o None."""
    if os.name == "nt":
        # CAMINO WINDOWS (no probado en esta VM): CIM por PowerShell.
        return _powershell_valor(
            "(Get-CimInstance Win32_Processor | "
            "Select-Object -First 1).Name")
    try:
        with open("/proc/cpuinfo", encoding="utf-8",
                  errors="ignore") as f:
            for linea in f:
                if linea.lower().startswith("model name"):
                    return linea.split(":", 1)[1].strip()
    except OSError:
        pass
    return None


def _powershell_valor(comando_ps):
    """CAMINO WINDOWS (no probado en esta VM): ejecuta un comando
    corto de PowerShell y devuelve su salida de texto o None."""
    if os.name != "nt":
        return None
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive",
             "-Command", comando_ps],
            capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        salida = (r.stdout or "").strip()
        return salida.splitlines()[0].strip() if salida else None
    except Exception:
        return None


def _nombre_gpu_windows():
    """CAMINO WINDOWS (no probado en esta VM): nombre de la tarjeta
    gráfica con CIM; si PowerShell no responde, respaldo con wmic
    (deprecado en Windows nuevos, pero inofensivo si está)."""
    nombre = _powershell_valor(
        "(Get-CimInstance Win32_VideoController | "
        "Sort-Object AdapterRAM -Descending | "
        "Select-Object -First 1).Name")
    if nombre:
        return nombre
    try:
        r = subprocess.run(["wmic", "path", "win32_VideoController",
                            "get", "name"],
                           capture_output=True, text=True, timeout=15,
                           creationflags=getattr(
                               subprocess, "CREATE_NO_WINDOW", 0))
        lineas = [l.strip() for l in (r.stdout or "").splitlines()
                  if l.strip() and l.strip().lower() != "name"]
        return lineas[0] if lineas else None
    except Exception:
        return None


def _nombre_gpu_linux():
    """Best effort en Linux: lspci si existe. En la práctica el
    nombre es informativo; lo que manda es la prueba de encoder."""
    lspci = shutil.which("lspci")
    if not lspci:
        return None
    try:
        r = subprocess.run([lspci], capture_output=True, text=True,
                           timeout=10)
        for linea in (r.stdout or "").splitlines():
            if "VGA compatible controller:" in linea:
                return linea.split("VGA compatible controller:", 1
                                   )[1].strip()
    except Exception:
        pass
    return None


def _encoder_funciona(codec):
    """True si ffmpeg codifica un frame de verdad con ese codec
    (que el encoder exista en la lista NO garantiza que haya GPU;
    por eso se prueba, igual que en clip_engine._encoder_funciona).
    """
    # 1.21: prueba a 320x180 (antes 128x72): NVENC rechaza
    # cuadros de menos de 145 px de ancho, así que la prueba
    # chiquita hacía fallar la detección de la gráfica real y
    # el perfil salía "solo procesador" sin avisar.
    try:
        r = subprocess.run(
            [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
             "-i", "testsrc2=size=320x180:duration=0.2",
             "-c:v", codec, "-f", "null", "-"],
            capture_output=True, timeout=25)
        return r.returncode == 0
    except Exception:
        return False


def _benchmark_encoder(codec, segundos=2.0):
    """Mini-prueba de velocidad: codifica un video de prueba
    1280x720 (testsrc2 va a 25 fps) y devuelve los fps logrados
    (frames entre el tiempo real que tardó), o None si falló.
    Sirve para distinguir una gráfica/CPU rápida de una lenta
    sin creernos solo el nombre."""
    import time
    try:
        inicio = time.monotonic()
        r = subprocess.run(
            [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
             "-i", f"testsrc2=size=1280x720:duration={segundos}",
             "-c:v", codec, "-f", "null", "-"],
            capture_output=True, timeout=60)
        tardó = time.monotonic() - inicio
        if r.returncode == 0 and tardó > 0:
            return round(25.0 * segundos / tardó, 1)
    except Exception:
        pass
    return None


def detectar_hardware():
    """Analiza ESTA computadora y devuelve un dict con lo
    encontrado. Nunca lanza: lo que no se pudo saber va en None."""
    hw = {
        "nucleos": os.cpu_count() or 1,
        "ram_gb": _ram_total_gb(),
        "nombre_cpu": _nombre_cpu(),
        "nombre_gpu": None,
        "gpu": {
            "proveedor": None,      # "nvidia" | "amd" | "intel" | None
            "codec": "libx264",
            "etiqueta": "el procesador",
            "hwaccel": None,        # "cuda" | "d3d11va" | "qsv" | None
            "dedicada": False,
            "fps_prueba": None,
        },
    }
    if os.name == "nt":
        hw["nombre_gpu"] = _nombre_gpu_windows()
    else:
        hw["nombre_gpu"] = _nombre_gpu_linux()

    # La GPU que MANDA es la primera que codifica de verdad.
    for prov, codec, etiqueta, hwaccel, dedicada in _PROVEEDORES_GPU:
        if _encoder_funciona(codec):
            hw["gpu"] = {
                "proveedor": prov,
                "codec": codec,
                "etiqueta": etiqueta,
                "hwaccel": hwaccel,
                "dedicada": dedicada,
                "fps_prueba": _benchmark_encoder(codec),
            }
            break
    if hw["gpu"]["proveedor"] is None:
        hw["gpu"]["fps_prueba"] = _benchmark_encoder("libx264")
    return hw


# ------------------------------------------------------------------
# Cálculo del perfil de trabajo
# ------------------------------------------------------------------


def calcular_perfil(hw=None):
    """Devuelve el PERFIL DE TRABAJO para esta PC (dict listo para
    guardar en config.json). Reglas sensatas:

    - GPU dedicada (NVIDIA/AMD): encoder y decode por GPU,
      2-3 clips en paralelo según núcleos y RAM.
    - Solo QuickSync (integrada Intel): GPU para codificar,
      2 clips en paralelo como mucho.
    - Solo CPU: libx264 con todos los hilos; el paralelismo sale
      de los núcleos (fuerte 3, media 2, débil 1).
    - RAM manda en los buffers: poca RAM = buffer de en vivo y
      del visor chicos; mucha RAM = buffers grandes.
    """
    hw = hw or detectar_hardware()
    nucleos = max(1, int(hw.get("nucleos") or 1))
    ram = hw.get("ram_gb") or 4.0  # si no se pudo leer, prudente
    gpu = hw.get("gpu") or {}
    con_gpu = gpu.get("proveedor") is not None

    # Nivel general de la máquina.
    if con_gpu and gpu.get("dedicada") and nucleos >= 8 and ram >= 12:
        nivel = "potente"
    elif (con_gpu or nucleos >= 8) and ram >= 8:
        nivel = "media"
    elif nucleos <= 2 or ram < 6:
        nivel = "debil"
    else:
        nivel = "media"

    # Clips en paralelo.
    if con_gpu and gpu.get("dedicada"):
        paralelos = 3 if (nucleos >= 8 and ram >= 12) else 2
    elif con_gpu:
        paralelos = 2 if nucleos >= 6 else 1
    elif nucleos >= 12 and ram >= 16:
        paralelos = 3
    elif nucleos >= 6 and ram >= 8:
        paralelos = 2
    else:
        paralelos = 1

    # Hilos por ffmpeg: si hay trabajos en paralelo, se reparten
    # los núcleos; si hay uno solo, 0 = que ffmpeg use todos.
    if paralelos > 1:
        hilos = max(2, nucleos // paralelos)
    else:
        hilos = 0

    # Fragmentos de descarga simultáneos (yt-dlp).
    fragmentos = {"potente": 16, "media": 16, "debil": 8}[nivel]

    # Buffers según la RAM: minutos del buffer rodante del en vivo
    # y frames precargados del visor (a 12 fps).
    if ram < 6:
        buffer_vivo = 15
        visor_frames = 300
    elif ram < 12:
        buffer_vivo = 35
        visor_frames = 600
    else:
        buffer_vivo = 60
        visor_frames = 1200

    perfil = {
        "nivel": nivel,
        "encoder_video": gpu.get("codec", "libx264"),
        "encoder_etiqueta": gpu.get("etiqueta", "el procesador"),
        "hwaccel": gpu.get("hwaccel") if con_gpu else None,
        "clips_en_paralelo": paralelos,
        "hilos_ffmpeg": hilos,
        "fragmentos_descarga": fragmentos,
        "buffer_minutos_en_vivo": buffer_vivo,
        "visor_frames_max": visor_frames,
        # Huella simple del hardware: si al abrir el programa esto
        # no coincide con el perfil guardado, se recalcula solo
        # (la PC cambió de gráfica/RAM o el programa se mudó).
        "huella": {
            "nucleos": nucleos,
            "ram_gb": round(float(ram), 1),
            "gpu_proveedor": gpu.get("proveedor"),
            "nombre_gpu": hw.get("nombre_gpu"),
            "nombre_cpu": hw.get("nombre_cpu"),
        },
    }
    perfil["resumen"] = _resumen(perfil, hw)
    return perfil


def _resumen(perfil, hw):
    """Frase corta en español simple para mostrarle al usuario
    cómo se ajustó el programa a SU computadora."""
    if perfil["encoder_video"] != "libx264":
        base = f"Usando {perfil['encoder_etiqueta']} a fondo"
    else:
        base = "Usando el procesador a fondo"
    return (f"{base}: {perfil['clips_en_paralelo']} clip(s) a la "
            f"vez, descargas con {perfil['fragmentos_descarga']} "
            f"partes a la vez (PC nivel {perfil['nivel']}).")


def perfil_si_cambio(config_guardada=None):
    """Comodidad para la app: dado el perfil guardado en
    config.json (o None), devuelve (perfil, se_recalculo).
    Recalcula solo si no hay perfil o si la huella del hardware
    ya no coincide (cambió la PC o algún componente)."""
    hw = detectar_hardware()
    nuevo = calcular_perfil(hw)
    viejo = config_guardada or {}
    if viejo.get("huella") == nuevo["huella"] and \
            viejo.get("encoder_video") == nuevo["encoder_video"]:
        return viejo, False
    return nuevo, True


if __name__ == "__main__":
    hardware = detectar_hardware()
    perfil = calcular_perfil(hardware)
    print("=== HARDWARE DETECTADO ===")
    print(json.dumps(hardware, ensure_ascii=False, indent=2))
    print("=== PERFIL DE TRABAJO 1.18 ===")
    print(json.dumps(perfil, ensure_ascii=False, indent=2))
    print("Resumen para el usuario:", perfil["resumen"])
