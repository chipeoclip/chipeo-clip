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
import os
import shutil
import subprocess
import sys
import threading
import tkinter as tk
import urllib.request
from tkinter import filedialog, messagebox, ttk

import clip_engine

VERSION = "1.8"
URL_VERSION = "https://raw.githubusercontent.com/chipeoclip/chipeo-clip/main/version.txt"
URL_EXE_NUEVO = "https://github.com/chipeoclip/chipeo-clip/releases/download/ultima/ChipeoClip.exe"


def _version_mayor(remota, local):
    def partes(v):
        return [int(x) for x in v.strip().split(".") if x.isdigit()]
    return partes(remota) > partes(local)

ARCHIVO_LICENCIA = os.path.expanduser("~/ChipeoClip/licencia.txt")
ARCHIVO_CONFIG = os.path.expanduser("~/ChipeoClip/config.txt")
CARPETA_DEFECTO = os.path.expanduser("~/ChipeoClip")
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
    vence = fecha_activacion + datetime.timedelta(days=DIAS_LICENCIA)
    quedan = (vence - datetime.date.today()).days
    fecha_txt = f"{vence.day} de {MESES[vence.month - 1]} de {vence.year}"
    if quedan < 0:
        return f"Vencida el {fecha_txt}"
    if quedan == 0:
        return f"Vence hoy, {fecha_txt}"
    return f"Vence el {fecha_txt} · Quedan {quedan} días"

BG = "#14181d"
PANEL = "#1c232c"
AZUL = "#5b94e6"
AZUL_OSCURO = "#2b4a73"
TEXTO = "#e8eef5"
SUAVE = "#9fb2c8"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("ChipeoClip")
        self.geometry("980x640")
        self.configure(bg=BG)
        self.archivo_local = None
        self.con_subtitulos = False
        self.carpeta_base = CARPETA_DEFECTO
        self._build_ui()
        self._cargar_licencia()
        self._cargar_frutinovela()
        self._cargar_config()
        if not clip_engine.hay_ffmpeg():
            self.estado.config(
                text="Ojo: no se encontró FFmpeg en esta computadora; "
                     "sin eso no se pueden cortar los videos.")
        threading.Thread(target=self._revisar_actualizacion, daemon=True).start()

    def _build_ui(self):
        # ---------- Menu izquierdo ----------
        side = tk.Frame(self, bg=PANEL, width=200)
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
                           ("🔄 Update", "update"), ("⚙ Configuración", "config")]:
            b = tk.Button(side, text=item, bg=PANEL, fg=SUAVE, anchor="w",
                          font=("Segoe UI", 11), padx=16, pady=4, relief="flat",
                          activebackground=AZUL, activeforeground="white",
                          command=lambda m=modo: self._cambiar_modo(m))
            b.pack(anchor="w", fill="x")
            self.botones_modo[modo] = b
        lic = tk.Frame(side, bg="#18222e")
        lic.pack(side="bottom", fill="x", padx=10, pady=12)
        tk.Label(lic, text="Licencia", bg="#18222e", fg=AZUL,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=10, pady=(8, 2))
        self.lic_estado = tk.Label(lic, text="Sin activar", bg="#18222e", fg=SUAVE,
                                   font=("Segoe UI", 10))
        self.lic_estado.pack(anchor="w", padx=10)
        self.lic_vence = tk.Label(lic, text="", bg="#18222e", fg=SUAVE,
                                  font=("Segoe UI", 9))
        self.lic_vence.pack(anchor="w", padx=10)
        self.clave = tk.Entry(lic, bg=BG, fg=TEXTO, insertbackground=TEXTO,
                              relief="flat", show="•")
        self.clave.pack(fill="x", padx=10, pady=(4, 2))
        tk.Button(lic, text="Activar", bg=AZUL_OSCURO, fg="white",
                  relief="flat", command=self._activar).pack(fill="x", padx=10, pady=(0, 8))

        # ---------- Area principal ----------
        main = tk.Frame(self, bg=BG)
        main.pack(side="left", fill="both", expand=True, padx=16, pady=14)

        self.banner_update = tk.Frame(main, bg="#3a2f14")
        self.banner_label = tk.Label(self.banner_update,
                                     text="¡Hay una actualización disponible!",
                                     bg="#3a2f14", fg="#ffd76a",
                                     font=("Segoe UI", 11, "bold"))
        self.banner_label.pack(side="left", padx=10, pady=6)
        tk.Button(self.banner_update, text="Actualizar ahora", bg=AZUL, fg="#0e1420",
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
        tk.Radiobutton(fila2, text="Vertical", variable=self.formato, value="vertical",
                       bg=BG, fg=TEXTO, selectcolor=PANEL,
                       activebackground=BG).pack(side="left", padx=(14, 3))
        tk.Radiobutton(fila2, text="Horizontal", variable=self.formato, value="horizontal",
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
                       activebackground=BG).pack(side="left", padx=3)
        tk.Radiobutton(self.fila_gamer, text="Abajo", variable=self.cam_pos, value="abajo",
                       bg=BG, fg=TEXTO, selectcolor=PANEL,
                       activebackground=BG).pack(side="left")
        tk.Button(self.fila_gamer, text="Ver cómo queda", bg=AZUL_OSCURO, fg="white",
                  relief="flat", command=self._ver_preview_gamer).pack(side="left", padx=10)
        self.preview_label = tk.Label(main, bg=BG)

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

        tk.Button(main, text="CREAR MIS CLIPS", bg=AZUL, fg="#0e1420",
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
                     fg="white" if self.con_subtitulos else SUAVE)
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
        self.modo = modo
        for m, b in self.botones_modo.items():
            if m == "subtitulos":
                # Ese botón refleja si los subtítulos están prendidos;
                # no se apaga visualmente al cambiar de modo.
                b.config(bg=AZUL if self.con_subtitulos else PANEL,
                         fg="white" if self.con_subtitulos else SUAVE)
            else:
                b.config(bg=AZUL if m == modo else PANEL,
                         fg="white" if m == modo else SUAVE)
        if modo == "gamer":
            self.fila_gamer.pack(fill="x", pady=6, before=self.estado)
            self.estado.config(
                text="Modo Gamer: el juego grande y tu cámara en un cuadrito, sin estirarse.")
        else:
            self.fila_gamer.pack_forget()
            self.preview_label.pack_forget()
        if modo == "envivo":
            self.estado.config(
                text="Modo En vivo: pega el link de la transmisión y dale CREAR MIS CLIPS. "
                     "Se baja desde el principio y se corta.")
        elif modo == "podcast":
            self.formato.set("horizontal")
            if not self.con_subtitulos:
                # Se prenden los subtítulos directamente, sin volver a
                # entrar a _cambiar_modo (eso pisaba el modo y el menú).
                self.con_subtitulos = True
                self.botones_modo["subtitulos"].config(bg=AZUL, fg="white")
            self.estado.config(
                text="Modo Podcast: corta en horizontal y busca los subtítulos "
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
                     "En vivo, Gamer, Caricatura o Fotonovela.")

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
        tk.Button(win, text="Cerrar", bg=AZUL, fg="#0e1420", relief="flat",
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

    def _ver_preview_gamer(self):
        tipo, fuente = self._fuente()
        entrada = None
        if tipo == "archivo":
            entrada = fuente
        elif tipo == "link":
            carpeta = self._carpeta_descargas()
            if os.path.isdir(carpeta):
                for nombre in os.listdir(carpeta):
                    if nombre.startswith("video_completo."):
                        entrada = os.path.join(carpeta, nombre)
                        break
            if not entrada:
                messagebox.showinfo("Modo Gamer", "Primero dale a CREAR MIS CLIPS "
                                                  "para bajar el video, y después "
                                                  "ves cómo queda la cámara.")
                return
        if not entrada:
            messagebox.showinfo("Modo Gamer", "Pega un link o elige un archivo primero.")
            return
        cam_pos = self.cam_pos.get()
        carpeta_clips = self._carpeta_clips()

        def trabajo():
            try:
                destino = os.path.join(carpeta_clips, "preview_gamer.png")
                os.makedirs(carpeta_clips, exist_ok=True)
                clip_engine.make_gamer_preview(entrada, destino,
                                               cam_position=cam_pos)
                # La imagen se crea en el hilo principal (abajo), no aquí.
                self.after(0, lambda: self._mostrar_preview_gamer(destino))
            except Exception as e:
                self._mostrar_error(str(e))

        threading.Thread(target=trabajo, daemon=True).start()

    def _mostrar_preview_gamer(self, destino):
        try:
            img = tk.PhotoImage(file=destino)
            img = img.subsample(2)
        except Exception as e:
            messagebox.showerror("ChipeoClip", str(e))
            return
        self._preview_img = img
        self.preview_label.config(image=img)
        self.preview_label.pack(anchor="w", pady=4)
        self.estado.config(
            text="Así queda tu cámara en el modo Gamer: el cuadrito "
                 "chiquito es la cámara, sin estirarse.")

    def _abrir_config(self):
        win = tk.Toplevel(self)
        win.title("Configuración")
        win.configure(bg=BG)
        win.geometry("460x300")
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
        tk.Label(win, text=f"Versión del programa: {VERSION}", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(14, 2))
        tk.Label(win, text="El programa se actualiza solo: si hay una versión "
                           "nueva, te avisa arriba con un botón para actualizar.",
                 bg=BG, fg=SUAVE, font=("Segoe UI", 10), wraplength=420,
                 justify="left").pack(anchor="w", padx=16)
        tk.Button(win, text="Cerrar", bg=AZUL, fg="#0e1420", relief="flat",
                  font=("Segoe UI", 10, "bold"),
                  command=win.destroy).pack(pady=16, ipadx=20)

    def _elegir_archivo(self):
        path = filedialog.askopenfilename(
            filetypes=[("Videos", "*.mp4 *.mkv *.mov *.webm"), ("Todos", "*.*")])
        if path:
            self.archivo_local = path
            self.link.delete(0, "end")
            self.link.insert(0, path)

    def _cargar_config(self):
        try:
            with open(ARCHIVO_CONFIG, encoding="utf-8") as f:
                ruta = f.read().strip()
            if ruta and os.path.isdir(ruta):
                self.carpeta_base = ruta
        except OSError:
            pass
        self.carpeta_label.config(text=self.carpeta_base)

    def _elegir_carpeta(self):
        ruta = filedialog.askdirectory(title="Elige dónde se guardan las descargas y los clips")
        if ruta:
            self.carpeta_base = ruta
            self.carpeta_label.config(text=ruta)
            try:
                os.makedirs(os.path.expanduser("~/ChipeoClip"), exist_ok=True)
                with open(ARCHIVO_CONFIG, "w", encoding="utf-8") as f:
                    f.write(ruta)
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
        self.lic_estado.config(text="Licencia activada ✓")
        self.lic_vence.config(text=texto_vigencia(clave, hoy))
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
        win.geometry("520x560")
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

            tk.Button(win, text="Activar Fruti Novela", bg=AZUL, fg="white",
                      font=("Segoe UI", 12, "bold"),
                      command=activar).pack(padx=16, pady=10)
            return

        tk.Label(win, text="¿Cuántos capítulos quieres?",
                 bg=BG, fg=TEXTO, font=("Segoe UI", 12)).pack(anchor="w",
                                                              padx=16, pady=6)
        capitulos = tk.Spinbox(win, from_=1, to=12, width=6,
                               font=("Segoe UI", 12))
        capitulos.pack(anchor="w", padx=16)
        tk.Label(win, text="Pega o escribe tu guion aquí:",
                 bg=BG, fg=TEXTO, font=("Segoe UI", 12)).pack(anchor="w",
                                                              padx=16,
                                                              pady=(12, 4))
        caja = tk.Text(win, height=14, font=("Segoe UI", 11), wrap="word")
        caja.pack(fill="both", expand=True, padx=16)

        def crear():
            guion = caja.get("1.0", "end").strip()
            if not guion:
                messagebox.showerror("Fruti Novela",
                                     "Primero pega o escribe tu guion.")
                return
            try:
                n = int(capitulos.get())
            except Exception:
                n = 3
            carpeta = os.path.join(self.carpeta_base, "fruti_novela")
            try:
                os.makedirs(carpeta, exist_ok=True)
                import datetime
                nombre = ("pedido_" +
                          datetime.datetime.now().strftime("%Y%m%d_%H%M%S") +
                          ".txt")
                with open(os.path.join(carpeta, nombre), "w",
                          encoding="utf-8") as f:
                    f.write(f"Capítulos: {n}\n\nGUION:\n{guion}\n")
            except Exception:
                messagebox.showerror("Fruti Novela",
                                     "No se pudo guardar tu pedido.")
                return
            messagebox.showinfo(
                "Fruti Novela",
                f"Listo: tu pedido quedó guardado con {n} capítulo(s).\n"
                "Tus capítulos se producen en vertical, listos para "
                "Instagram, TikTok, Facebook y YouTube.")
            win.destroy()

        tk.Button(win, text="CREAR MI FRUTI NOVELA", bg=AZUL, fg="white",
                  font=("Segoe UI", 13, "bold"),
                  command=crear).pack(padx=16, pady=12)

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

    # Ayudantes para usar desde los hilos de trabajo sin tocar la
    # pantalla directamente (eso cuelga o revienta la ventana).
    def _set_estado(self, texto):
        self.after(0, lambda: self.estado.config(text=texto))

    def _set_resultado(self, texto):
        self.after(0, lambda: self.resultado.config(text=texto))

    def _mostrar_error(self, mensaje):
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
            try:
                ruta = clip_engine.download_video(
                    fuente, self._carpeta_descargas(),
                    progress=self._progreso)
                self._progreso(100)
                self._set_resultado(f"Video completo guardado en:\n{ruta}")
            except Exception as e:
                self._mostrar_error(str(e))

        threading.Thread(target=trabajo, daemon=True).start()

    def _crear(self):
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
            "marca": self.marca_path,
            "con_subs": self.con_subtitulos,
            "salida": self._carpeta_clips(),
            "descargas": self._carpeta_descargas(),
        }

        def trabajo():
            try:
                salida = datos["salida"]
                if tipo == "link":
                    self._set_estado("Descargando el video…")
                    # La descarga cuenta como el primer 30% de la barra,
                    # para que el progreso nunca salte hacia atrás.
                    entrada = clip_engine.download_video(
                        fuente, datos["descargas"],
                        progress=lambda v: self._progreso(max(5, int(v * 0.3))),
                        live_from_start=(datos["modo"] == "envivo"))
                else:
                    entrada = fuente
                    self._progreso(30)
                subs = None
                if tipo == "link" and datos["con_subs"]:
                    self._set_estado("Buscando los subtítulos del video…")
                    subs = clip_engine.download_subtitles(
                        fuente, datos["descargas"])
                    if not subs:
                        self._set_estado(
                            "Ese video no traía subtítulos; sigo sin ellos.")
                if datos["modo"] in ("caricatura", "fotonovela"):
                    self._set_estado(
                        f"Convirtiendo el video a {datos['modo']}…")
                    salida_video = clip_engine.make_styled_video(
                        entrada, salida,
                        estilo=datos["modo"],
                        vertical=datos["vertical"],
                        calidad=datos["calidad"],
                        watermark_image=datos["marca"],
                        progress=self._progreso)
                    self._progreso(100)
                    self._set_estado("¡Listo! Tu video convertido está hecho.")
                    self._set_resultado("Video creado en:\n" + salida_video)
                    return
                if datos["modo"] == "gamer":
                    self._set_estado("Cortando tus clips en modo Gamer…")
                    clips = clip_engine.make_gamer_clips(
                        entrada, salida,
                        clip_seconds=datos["duracion"],
                        clip_count=datos["cantidad"],
                        cam_position=datos["cam_pos"],
                        watermark_image=datos["marca"],
                        progress=self._progreso,
                        calidad=datos["calidad"])
                else:
                    self._set_estado("Cortando tus clips…")
                    clips = clip_engine.make_clips(
                        entrada, salida,
                        clip_seconds=datos["duracion"],
                        clip_count=datos["cantidad"],
                        vertical=datos["vertical"],
                        watermark_image=datos["marca"],
                        progress=self._progreso,
                        calidad=datos["calidad"],
                        subtitle_file=subs)
                self._progreso(100)
                self._set_estado("¡Listo! Tus clips están hechos.")
                self._set_resultado(
                    "Clips creados en " + salida + ":\n" +
                    "\n".join(os.path.basename(c) for c in clips))
            except Exception as e:
                self._mostrar_error(str(e))

        threading.Thread(target=trabajo, daemon=True).start()


if __name__ == "__main__":
    App().mainloop()
