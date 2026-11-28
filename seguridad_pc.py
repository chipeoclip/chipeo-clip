# -*- coding: utf-8 -*-
"""
Seguridad por HUELLA de la computadora — versión 1.18 de ChipeoClip.

Lo que pidió el dueño desde el 2026-11-27 y quedó como PRIORIDAD
de la 1.18: la licencia y el conteo de videos gratis se amarran a
la COMPUTADORA MISMA, no al correo (la gente inventa correos) ni
al navegador (ChipeoClip es un .exe, no depende del navegador).

La huella es el hash SHA-256 de estos componentes de HARDWARE:

  - ID del procesador
  - Serial de la placa madre
  - Serial del disco principal
  - MachineGuid de Windows (identificador de la instalación)

Como los tres primeros son del hardware, FORMATEAR Windows no
cambia la huella: al reinstalar, los componentes son los mismos
y la huella sale igual. El MachineGuid sí puede cambiar al
formatear, por eso la huella ACEPTA coincidencia fuerte: si el
MachineGuid no coincide pero procesador+placa+disco sí, la
huella "de hardware" (sin MachineGuid) es la que manda para
comparar (ver huella_hardware()).

La IP se registra SOLO como señal extra de apoyo en el registro
de la PC (registro_pc.json): cambia sola (otro internet, otro
día) y NUNCA es candado. El correo queda solo como contacto.

CAMINO WINDOWS: los componentes se leen con PowerShell/CIM
(Win32_Processor, Win32_BaseBoard, Win32_DiskDrive) con respaldo
wmic, y el MachineGuid con el registro (winreg). Ese camino está
escrito pero NO probado en esta VM (esto es Linux): aquí se leen
los equivalentes de Linux (/proc/cpuinfo, DMI, /etc/machine-id)
para poder probar la lógica. Si un componente no se puede leer,
va vacío: el módulo NUNCA se rompe por eso; la huella se arma
con lo que haya (y si no hay NADA, devuelve "" y la app cae a su
comportamiento de siempre).
"""

import hashlib
import json
import os
import subprocess

_CACHE = {}


def _powershell_valor(comando_ps):
    """CAMINO WINDOWS (no probado en esta VM): un valor de texto
    con PowerShell/CIM, o None si no responde."""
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


def _wmic_valor(clase, propiedad):
    """CAMINO WINDOWS (respaldo, no probado en esta VM): wmic."""
    if os.name != "nt":
        return None
    try:
        r = subprocess.run(["wmic", clase, "get", propiedad],
                           capture_output=True, text=True, timeout=15,
                           creationflags=getattr(
                               subprocess, "CREATE_NO_WINDOW", 0))
        lineas = [l.strip() for l in (r.stdout or "").splitlines()
                  if l.strip() and
                  l.strip().lower() != propiedad.lower()]
        return lineas[0] if lineas else None
    except Exception:
        return None


def _machine_guid_windows():
    """CAMINO WINDOWS (no probado en esta VM): el MachineGuid
    del registro, HKLM\\SOFTWARE\\Microsoft\\Cryptography."""
    if os.name != "nt":
        return None
    try:
        import winreg
        with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography") as clave:
            valor, _ = winreg.QueryValueEx(clave, "MachineGuid")
            return str(valor).strip()
    except Exception:
        return None


def _leer_archivo(ruta):
    try:
        with open(ruta, encoding="utf-8", errors="ignore") as f:
            return f.read().strip()
    except OSError:
        return None


def _componentes_windows():
    """CAMINO WINDOWS (no probado en esta VM)."""
    cpu = _powershell_valor(
        "(Get-CimInstance Win32_Processor | "
        "Select-Object -First 1).ProcessorId") or _wmic_valor(
            "cpu", "ProcessorId")
    placa = _powershell_valor(
        "(Get-CimInstance Win32_BaseBoard | "
        "Select-Object -First 1).SerialNumber") or _wmic_valor(
            "baseboard", "SerialNumber")
    disco = _powershell_valor(
        "(Get-CimInstance Win32_DiskDrive | "
        "Sort-Object Index | Select-Object -First 1)"
        ".SerialNumber") or _wmic_valor("diskdrive", "SerialNumber")
    return {"procesador": cpu or "", "placa": placa or "",
            "disco": disco or "",
            "machine_guid": _machine_guid_windows() or ""}


def _componentes_linux():
    """Equivalentes Linux, SOLO para poder probar la lógica en
    esta VM; en la PC del usuario manda el camino Windows."""
    cpu = ""
    info = _leer_archivo("/proc/cpuinfo") or ""
    for linea in info.splitlines():
        if linea.lower().startswith("model name"):
            cpu = linea.split(":", 1)[1].strip()
            break
        if linea.lower().startswith("serial"):
            cpu = linea.split(":", 1)[1].strip()
    placa = (_leer_archivo("/sys/class/dmi/id/board_serial")
             or _leer_archivo("/sys/devices/virtual/dmi/id/board_serial")
             or "")
    disco = (_leer_archivo("/sys/class/dmi/id/product_serial") or "")
    guid = (_leer_archivo("/etc/machine-id")
            or _leer_archivo("/var/lib/dbus/machine-id") or "")
    return {"procesador": cpu, "placa": placa, "disco": disco,
            "machine_guid": guid}


def componentes_huella():
    """Dict con los componentes crudos de ESTA computadora.
    Nunca lanza: lo que no se pudo leer va como ""."""
    if "componentes" in _CACHE:
        return _CACHE["componentes"]
    try:
        if os.name == "nt":
            comp = _componentes_windows()
        else:
            comp = _componentes_linux()
    except Exception:
        comp = {"procesador": "", "placa": "", "disco": "",
                "machine_guid": ""}
    comp = {k: str(v or "").strip().upper() for k, v in comp.items()}
    # Seriales de relleno que ponen algunos fabricantes: no sirven
    # para distinguir una PC de otra; se tratan como no leídos.
    relleno = {"TO BE FILLED BY O.E.M.", "DEFAULT STRING",
               "NOT APPLICABLE", "NONE", "UNKNOWN", "O.E.M."}
    for k, v in comp.items():
        if v in relleno:
            comp[k] = ""
    _CACHE["componentes"] = comp
    return comp


def _hash_de(partes):
    base = "::".join(partes)
    if not base.replace("::", "").strip():
        return ""
    return hashlib.sha256(
        f"CHIPEOCLIP::huella::2026::{base}".encode()).hexdigest().upper()


def huella_computadora():
    """La huella COMPLETA (SHA-256, 64 hex) de esta computadora:
    procesador + placa + disco + MachineGuid. "" si no se pudo
    leer ningún componente."""
    if "huella" in _CACHE:
        return _CACHE["huella"]
    c = componentes_huella()
    h = _hash_de([c["procesador"], c["placa"], c["disco"],
                  c["machine_guid"]])
    _CACHE["huella"] = h
    return h


def huella_hardware():
    """La huella SOLO de hardware (procesador + placa + disco,
    SIN MachineGuid): es la que sobrevive a formatear Windows,
    porque los componentes no cambian al reinstalar."""
    if "huella_hw" in _CACHE:
        return _CACHE["huella_hw"]
    c = componentes_huella()
    h = _hash_de([c["procesador"], c["placa"], c["disco"]])
    _CACHE["huella_hw"] = h
    return h


def huella_corta(n=12):
    """Los primeros n caracteres de la huella de hardware: es
    lo que se muestra al usuario (para dictarla o mandarla) y
    lo que puede ir codificado dentro de una clave de licencia
    amarrada a una PC. "" si no hay huella."""
    h = huella_hardware()
    return h[:n] if h else ""


def misma_computadora(huella_guardada):
    """True si una huella guardada (completa o de hardware, o su
    forma corta de 8+ caracteres) corresponde a ESTA PC. Acepta
    la huella completa, la de hardware y la corta: así, formatear
    (que cambia el MachineGuid) no invalida el registro, porque
    la de hardware sigue coincidiendo."""
    guardada = str(huella_guardada or "").strip().upper()
    if not guardada:
        return False
    for candidata in (huella_computadora(), huella_hardware()):
        if not candidata:
            continue
        if guardada == candidata:
            return True
        if len(guardada) >= 8 and candidata.startswith(guardada):
            return True
    return False


def ip_local():
    """La IP local de esta PC (señal extra, NUNCA candado). Se
    obtiene sin salir a internet: se 'conecta' un socket UDP a
    una dirección pública y se lee la IP de salida local."""
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        finally:
            s.close()
    except Exception:
        return ""


def registrar_esta_pc(ruta_registro=None):
    """Deja el registro de ESTA computadora en registro_pc.json
    (junto a la licencia): huella completa y de hardware,
    componentes legibles (nombres, no secretos), la IP como
    señal extra y la fecha. Es el 'registro de la computadora'
    que pidió el dueño: queda constancia de en qué PC está
    instalado el programa. Devuelve el dict registrado (o None
    si no se pudo escribir). Nunca lanza."""
    import datetime
    ruta = ruta_registro or os.path.expanduser(
        "~/ChipeoClip/registro_pc.json")
    try:
        registro = {
            "huella": huella_computadora(),
            "huella_hardware": huella_hardware(),
            "huella_corta": huella_corta(),
            "componentes": componentes_huella(),
            "ip_local": ip_local(),
            "fecha_registro": datetime.datetime.now().isoformat(
                timespec="seconds"),
        }
        carpeta = os.path.dirname(ruta)
        if carpeta:
            os.makedirs(carpeta, exist_ok=True)
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(registro, f, ensure_ascii=False, indent=2)
        return registro
    except Exception:
        return None


if __name__ == "__main__":
    print("Componentes:", json.dumps(componentes_huella(),
                                     ensure_ascii=False, indent=2))
    print("Huella completa:", huella_computadora())
    print("Huella hardware:", huella_hardware())
    print("Huella corta:", huella_corta())
    print("IP local (señal extra):", ip_local())
