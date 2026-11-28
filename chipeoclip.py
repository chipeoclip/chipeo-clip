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
import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import clip_engine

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
        self._build_ui()

    def _build_ui(self):
        # ---------- Menu izquierdo ----------
        side = tk.Frame(self, bg=PANEL, width=200)
        side.pack(side="left", fill="y")
        tk.Label(side, text="⬢ ChipeoClip", bg=PANEL, fg=TEXTO,
                 font=("Segoe UI", 15, "bold")).pack(anchor="w", padx=14, pady=14)
        for item in ["Cortar", "En vivo", "🎮 Gamer", "🎙 Podcast", "Descargar",
                     "Mis clips", "Carátula", "Subtítulos", "Marca de agua", "Publicar"]:
            tk.Label(side, text=item, bg=PANEL, fg=SUAVE,
                     font=("Segoe UI", 11)).pack(anchor="w", padx=16, pady=4)
        lic = tk.Frame(side, bg="#18222e")
        lic.pack(side="bottom", fill="x", padx=10, pady=12)
        tk.Label(lic, text="Licencia", bg="#18222e", fg=AZUL,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=10, pady=(8, 2))
        tk.Label(lic, text="Sin activar", bg="#18222e", fg=SUAVE,
                 font=("Segoe UI", 10)).pack(anchor="w", padx=10)
        self.clave = tk.Entry(lic, bg=BG, fg=TEXTO, insertbackground=TEXTO,
                              relief="flat")
        self.clave.pack(fill="x", padx=10, pady=(4, 2))
        tk.Button(lic, text="Activar", bg=AZUL_OSCURO, fg="white",
                  relief="flat", command=self._activar).pack(fill="x", padx=10, pady=(0, 8))

        # ---------- Area principal ----------
        main = tk.Frame(self, bg=BG)
        main.pack(side="left", fill="both", expand=True, padx=16, pady=14)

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

        fila3 = tk.Frame(main, bg=BG)
        fila3.pack(fill="x", pady=6)
        tk.Label(fila3, text="Marca de agua (tu nombre o tu marca):", bg=BG, fg=SUAVE,
                 font=("Segoe UI", 11)).pack(side="left")
        self.marca = tk.Entry(fila3, bg=PANEL, fg=TEXTO, insertbackground=TEXTO,
                              relief="flat", font=("Segoe UI", 11))
        self.marca.pack(side="left", fill="x", expand=True, ipady=4, padx=6)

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
    def _elegir_archivo(self):
        path = filedialog.askopenfilename(
            filetypes=[("Videos", "*.mp4 *.mkv *.mov *.webm"), ("Todos", "*.*")])
        if path:
            self.archivo_local = path
            self.link.delete(0, "end")
            self.link.insert(0, path)

    def _activar(self):
        clave = self.clave.get().strip()
        if not clave:
            messagebox.showinfo("Licencia", "Escribe tu clave de licencia.")
            return
        # Fase 1: la verificacion real contra la tienda se conecta en la Fase 4.
        messagebox.showinfo("Licencia", "Clave guardada. La activación con la tienda "
                                        "se conecta en la fase de licencias.")

    def _progreso(self, valor):
        self.barra["value"] = valor
        self.porcentaje.config(text=f"{valor}%")
        self.update_idletasks()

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
                    fuente, os.path.expanduser("~/ChipeoClip/descargas"),
                    progress=self._progreso)
                self.resultado.config(text=f"Video completo guardado en:\n{ruta}")
            except Exception as e:
                messagebox.showerror("ChipeoClip", str(e))

        threading.Thread(target=trabajo, daemon=True).start()

    def _crear(self):
        tipo, fuente = self._fuente()
        if not tipo:
            messagebox.showinfo("ChipeoClip", "Pega un link o elige un archivo primero.")
            return

        def trabajo():
            try:
                salida = os.path.expanduser("~/ChipeoClip/clips")
                if tipo == "link":
                    self.estado.config(text="Descargando el video…")
                    entrada = clip_engine.download_video(
                        fuente, os.path.expanduser("~/ChipeoClip/descargas"),
                        progress=self._progreso)
                else:
                    entrada = fuente
                    self._progreso(30)
                self.estado.config(text="Cortando tus clips…")
                clips = clip_engine.make_clips(
                    entrada, salida,
                    clip_seconds=self.duracion.get(),
                    clip_count=self.cantidad.get(),
                    vertical=(self.formato.get() == "vertical"),
                    watermark=self.marca.get().strip(),
                    progress=self._progreso)
                self._progreso(100)
                self.estado.config(text="¡Listo! Tus clips están hechos.")
                self.resultado.config(
                    text="Clips creados en " + salida + ":\n" +
                         "\n".join(os.path.basename(c) for c in clips))
            except Exception as e:
                messagebox.showerror("ChipeoClip", str(e))

        threading.Thread(target=trabajo, daemon=True).start()


if __name__ == "__main__":
    App().mainloop()
