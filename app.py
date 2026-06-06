"""
MarkItDown GUI
Convierte archivos y carpetas a Markdown usando microsoft/markitdown
Requisitos: pip install markitdown[all]
"""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import threading
import queue
import os
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

# ──────────────────────────────────────────
#  Colores y tipografía
# ──────────────────────────────────────────
BG       = "#0f1117"
SURFACE  = "#1a1d27"
CARD     = "#212433"
BORDER   = "#2e3248"
ACCENT   = "#5b8dee"
ACCENT2  = "#7c5bde"
SUCCESS  = "#3ecf8e"
WARNING  = "#f5a623"
ERROR    = "#e05252"
FG       = "#e8eaf6"
FG_DIM   = "#7880a0"
MONO     = ("Consolas", 9)
SANS     = ("Segoe UI", 10)
SANS_SM  = ("Segoe UI", 9)
SANS_LG  = ("Segoe UI", 13, "bold")
SANS_XL  = ("Segoe UI", 18, "bold")

SUPPORTED_EXT = {
    ".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls",
    ".html", ".htm", ".txt", ".csv", ".json", ".xml",
    ".zip", ".png", ".jpg", ".jpeg", ".gif", ".wav", ".mp3",
    ".epub", ".msg", ".rst",
}


# ──────────────────────────────────────────
#  Utilidades de conversión
# ──────────────────────────────────────────
def convert_file(src: Path, dst: Path) -> tuple[str, bool, str]:
    """Convierte un archivo a Markdown. Retorna (ruta, éxito, mensaje)."""
    try:
        from markitdown import MarkItDown
        md = MarkItDown()
        result = md.convert(str(src))
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(result.text_content, encoding="utf-8")
        return (str(src), True, f"OK → {dst.name}")
    except ImportError:
        return (str(src), False, "markitdown no instalado. Ejecuta: pip install markitdown[all]")
    except Exception as e:
        return (str(src), False, str(e))


def collect_files(paths: list[Path], recursive: bool, extensions: set) -> list[Path]:
    """Recopila archivos de una lista de rutas (archivos y/o carpetas)."""
    result = []
    for p in paths:
        if p.is_file():
            if p.suffix.lower() in extensions:
                result.append(p)
        elif p.is_dir():
            pattern = "**/*" if recursive else "*"
            for f in p.glob(pattern):
                if f.is_file() and f.suffix.lower() in extensions:
                    result.append(f)
    return sorted(set(result))


# ──────────────────────────────────────────
#  Widget: barra de progreso animada
# ──────────────────────────────────────────
class AnimBar(tk.Canvas):
    def __init__(self, parent, **kw):
        kw.setdefault("bg", SURFACE)
        super().__init__(parent, height=6, highlightthickness=0, **kw)
        self._val = 0.0
        self._bar = None
        self._glow = None
        self.bind("<Configure>", self._draw)

    def set(self, fraction: float):
        self._val = max(0.0, min(1.0, fraction))
        self._draw()

    def _draw(self, *_):
        w = self.winfo_width() or 400
        h = self.winfo_height() or 6
        self.delete("all")
        # track
        self.create_rectangle(0, 0, w, h, fill=CARD, outline="")
        # fill
        bw = int(w * self._val)
        if bw > 0:
            self.create_rectangle(0, 0, bw, h, fill=ACCENT, outline="")
            # glow
            self.create_rectangle(max(0, bw-20), 0, bw, h,
                                  fill=ACCENT2, outline="", stipple="gray50")


# ──────────────────────────────────────────
#  Widget: item de archivo en la cola
# ──────────────────────────────────────────
class FileRow(tk.Frame):
    def __init__(self, parent, filepath: Path, index: int):
        super().__init__(parent, bg=CARD if index % 2 == 0 else SURFACE,
                         pady=3)
        self.filepath = filepath
        self._status_var = tk.StringVar(value="pendiente")
        self._color = FG_DIM

        self.columnconfigure(1, weight=1)

        # icono extensión
        ext = filepath.suffix.lower().lstrip(".")
        ext_lbl = tk.Label(self, text=f".{ext}" if ext else "?",
                           font=("Consolas", 8, "bold"),
                           bg="#2a3050", fg=ACCENT, padx=6, pady=2,
                           relief="flat", width=6)
        ext_lbl.grid(row=0, column=0, padx=(8,6), pady=2, sticky="w")

        # nombre
        name_lbl = tk.Label(self, text=filepath.name,
                            font=SANS_SM, bg=self["bg"], fg=FG,
                            anchor="w", justify="left")
        name_lbl.grid(row=0, column=1, sticky="ew")

        # ruta padre
        parent_lbl = tk.Label(self, text=str(filepath.parent),
                              font=("Segoe UI", 8), bg=self["bg"], fg=FG_DIM,
                              anchor="w")
        parent_lbl.grid(row=1, column=1, sticky="ew", padx=(0,8))

        # estado
        self._status_lbl = tk.Label(self, textvariable=self._status_var,
                                    font=("Consolas", 8), bg=self["bg"],
                                    fg=FG_DIM, width=14, anchor="e")
        self._status_lbl.grid(row=0, column=2, padx=8)

    def set_status(self, text: str, color: str = FG_DIM):
        self._status_var.set(text)
        self._status_lbl.config(fg=color)


# ──────────────────────────────────────────
#  Ventana principal
# ──────────────────────────────────────────
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("MarkItDown GUI")
        self.geometry("860x700")
        self.minsize(700, 560)
        self.configure(bg=BG)

        # Estado
        self._source_paths: list[Path] = []
        self._output_dir: Path | None = None
        self._recursive = tk.BooleanVar(value=True)
        self._same_dir = tk.BooleanVar(value=True)
        self._workers = tk.IntVar(value=4)
        self._running = False
        self._q: queue.Queue = queue.Queue()
        self._rows: dict[str, FileRow] = {}
        self._done = 0
        self._total = 0

        self._build_ui()
        self._poll_queue()

    # ── UI ────────────────────────────────
    def _build_ui(self):
        # ─ Header
        hdr = tk.Frame(self, bg=BG)
        hdr.pack(fill="x", padx=20, pady=(18, 0))

        tk.Label(hdr, text="MarkItDown", font=SANS_XL,
                 bg=BG, fg=ACCENT).pack(side="left")
        tk.Label(hdr, text="  →  Markdown converter",
                 font=("Segoe UI", 13), bg=BG, fg=FG_DIM).pack(side="left", pady=(4,0))

        # ─ Panel fuente
        src_card = self._card(self, "📂  Archivos / Carpetas de origen")

        btn_row = tk.Frame(src_card, bg=CARD)
        btn_row.pack(fill="x", padx=12, pady=(0,8))

        self._btn("+ Archivos", btn_row, self._add_files, ACCENT).pack(side="left", padx=(0,6))
        self._btn("+ Carpeta",  btn_row, self._add_folder, ACCENT2).pack(side="left", padx=(0,6))
        self._btn("✕ Limpiar",  btn_row, self._clear_sources, "#555").pack(side="left")

        chk_row = tk.Frame(src_card, bg=CARD)
        chk_row.pack(fill="x", padx=12, pady=(0,10))
        self._chk("Explorar subcarpetas (recursivo)", chk_row, self._recursive).pack(side="left")

        # listbox de fuentes
        self._src_listbox = tk.Listbox(src_card, bg=SURFACE, fg=FG,
                                       font=MONO, selectmode="extended",
                                       relief="flat", bd=0, height=4,
                                       selectbackground=ACCENT, activestyle="none")
        self._src_listbox.pack(fill="x", padx=12, pady=(0,8))
        self._src_listbox.bind("<Delete>", self._remove_selected)

        # ─ Panel destino
        dst_card = self._card(self, "📁  Carpeta de salida")

        dst_row = tk.Frame(dst_card, bg=CARD)
        dst_row.pack(fill="x", padx=12, pady=(0,6))
        self._same_chk = self._chk("Misma carpeta que el archivo origen",
                                   dst_row, self._same_dir,
                                   command=self._toggle_dst)
        self._same_chk.pack(side="left")

        dst_pick = tk.Frame(dst_card, bg=CARD)
        dst_pick.pack(fill="x", padx=12, pady=(0,10))

        self._dst_entry = tk.Entry(dst_pick, font=MONO, bg=SURFACE, fg=FG,
                                   insertbackground=FG, relief="flat", bd=4,
                                   disabledbackground=CARD,
                                   disabledforeground=FG_DIM)
        self._dst_entry.pack(side="left", fill="x", expand=True, padx=(0,8))

        self._dst_btn = self._btn("Examinar…", dst_pick, self._pick_output, ACCENT)
        self._dst_btn.pack(side="left")

        self._toggle_dst()  # sincronizar estado inicial

        # ─ Opciones + Botones de acción (mismo card)
        opt_card = self._card(self, "⚙️  Opciones")

        opt_row = tk.Frame(opt_card, bg=CARD)
        opt_row.pack(fill="x", padx=12, pady=(0,10))

        tk.Label(opt_row, text="Hilos simultáneos:", font=SANS_SM,
                 bg=CARD, fg=FG_DIM).pack(side="left", padx=(0,8))
        spin = tk.Spinbox(opt_row, from_=1, to=16, textvariable=self._workers,
                          width=4, font=SANS, bg=SURFACE, fg=FG,
                          buttonbackground=SURFACE, relief="flat",
                          insertbackground=FG)
        spin.pack(side="left")

        # ─ Botones de acción (dentro del card de opciones)
        act_row = tk.Frame(opt_card, bg=CARD)
        act_row.pack(fill="x", padx=12, pady=(0,12))

        self._start_btn = self._btn("▶  Convertir", act_row,
                                    self._start_conversion,
                                    SUCCESS, big=True, fg="#0a3d24")
        self._start_btn.pack(side="left")

        self._stop_btn = self._btn("⏹  Detener", act_row,
                                   self._stop_conversion,
                                   ERROR, big=True, fg="#5a0a0a")
        self._stop_btn.pack(side="left", padx=(10,0))
        self._stop_btn.config(state="disabled")

        # ─ Progreso
        self._prog_bar = AnimBar(self, bg=SURFACE)
        self._prog_bar.pack(fill="x", padx=20, pady=(0,4))

        self._prog_lbl = tk.Label(self, text="Listo.", font=SANS_SM,
                                  bg=BG, fg=FG_DIM, anchor="w")
        self._prog_lbl.pack(fill="x", padx=22)

        # ─ Log
        log_card = self._card(self, "📋  Resultados", expand=True)

        log_wrap = tk.Frame(log_card, bg=SURFACE, relief="flat")
        log_wrap.pack(fill="both", expand=True, padx=12, pady=(0,10))

        self._log = tk.Text(log_wrap, bg=SURFACE, fg=FG, font=MONO,
                            relief="flat", bd=0, wrap="word",
                            state="disabled", cursor="arrow")
        sb = ttk.Scrollbar(log_wrap, command=self._log.yview)
        self._log.config(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self._log.pack(fill="both", expand=True)

        # tags de color para el log
        self._log.tag_config("ok",   foreground=SUCCESS)
        self._log.tag_config("err",  foreground=ERROR)
        self._log.tag_config("warn", foreground=WARNING)
        self._log.tag_config("info", foreground=ACCENT)
        self._log.tag_config("dim",  foreground=FG_DIM)

    # ── helpers de construcción ────────────
    def _card(self, parent, title: str, expand=False) -> tk.Frame:
        outer = tk.Frame(parent, bg=BORDER)
        outer.pack(fill="both" if expand else "x", expand=expand,
                   padx=20, pady=(10, 0))
        inner = tk.Frame(outer, bg=CARD)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        tk.Label(inner, text=title, font=("Segoe UI", 9, "bold"),
                 bg=CARD, fg=ACCENT, anchor="w").pack(
            fill="x", padx=12, pady=(8, 4))
        sep = tk.Frame(inner, bg=BORDER, height=1)
        sep.pack(fill="x", padx=12, pady=(0, 6))
        return inner

    def _btn(self, text, parent, cmd, color, big=False, fg="#fff"):
        f = ("Segoe UI", 11, "bold") if big else SANS_SM
        b = tk.Button(parent, text=text, command=cmd,
                      bg=color, fg=fg, font=f,
                      relief="flat", bd=0,
                      padx=16 if big else 12,
                      pady=8 if big else 5,
                      activebackground=color,
                      activeforeground=fg,
                      cursor="hand2")
        b.bind("<Enter>", lambda e: b.config(bg=self._lighten(color)))
        b.bind("<Leave>", lambda e: b.config(bg=color))
        return b

    def _chk(self, text, parent, var, command=None):
        return tk.Checkbutton(parent, text=text, variable=var,
                              font=SANS_SM, bg=parent["bg"], fg=FG,
                              selectcolor=SURFACE, activebackground=parent["bg"],
                              activeforeground=FG,
                              command=command)

    @staticmethod
    def _lighten(hex_color: str) -> str:
        try:
            h = hex_color.lstrip("#")
            r, g, b = int(h[0:2],16), int(h[2:4],16), int(h[4:6],16)
            r = min(255, r+30); g = min(255, g+30); b = min(255, b+30)
            return f"#{r:02x}{g:02x}{b:02x}"
        except Exception:
            return hex_color

    # ── acciones de fuente ─────────────────
    def _add_files(self):
        files = filedialog.askopenfilenames(
            title="Seleccionar archivos",
            filetypes=[
                ("Documentos soportados",
                 " ".join(f"*{e}" for e in sorted(SUPPORTED_EXT))),
                ("Todos los archivos", "*.*"),
            ]
        )
        for f in files:
            p = Path(f)
            if str(p) not in [str(x) for x in self._source_paths]:
                self._source_paths.append(p)
                self._src_listbox.insert("end", str(p))

    def _add_folder(self):
        folder = filedialog.askdirectory(title="Seleccionar carpeta")
        if folder:
            p = Path(folder)
            if str(p) not in [str(x) for x in self._source_paths]:
                self._source_paths.append(p)
                self._src_listbox.insert("end", str(p))

    def _remove_selected(self, _=None):
        for i in reversed(self._src_listbox.curselection()):
            self._src_listbox.delete(i)
            self._source_paths.pop(i)

    def _clear_sources(self):
        self._source_paths.clear()
        self._src_listbox.delete(0, "end")

    # ── destino ───────────────────────────
    def _toggle_dst(self):
        state = "disabled" if self._same_dir.get() else "normal"
        self._dst_entry.config(state=state)
        self._dst_btn.config(state=state)

    def _pick_output(self):
        folder = filedialog.askdirectory(title="Carpeta de salida")
        if folder:
            self._dst_entry.delete(0, "end")
            self._dst_entry.insert(0, folder)
            self._output_dir = Path(folder)

    # ── conversión ────────────────────────
    def _resolve_output(self, src: Path) -> Path:
        if self._same_dir.get():
            return src.with_suffix(".md")
        else:
            out_root = Path(self._dst_entry.get().strip())
            # mantener nombre, cambiar extensión
            return out_root / src.with_suffix(".md").name

    def _start_conversion(self):
        if not self._source_paths:
            messagebox.showwarning("Sin archivos",
                                   "Agrega al menos un archivo o carpeta.")
            return

        if not self._same_dir.get():
            out = self._dst_entry.get().strip()
            if not out:
                messagebox.showwarning("Sin destino",
                                       "Especifica la carpeta de salida.")
                return
            self._output_dir = Path(out)

        files = collect_files(self._source_paths,
                              self._recursive.get(),
                              SUPPORTED_EXT)
        if not files:
            messagebox.showinfo("Sin archivos",
                                "No se encontraron archivos soportados.")
            return

        self._running = True
        self._done = 0
        self._total = len(files)
        self._start_btn.config(state="disabled")
        self._stop_btn.config(state="normal")
        self._clear_log()
        self._log_line(
            f"▶  {self._total} archivo(s) · {self._workers.get()} hilo(s)\n",
            "info")
        self._prog_bar.set(0)
        self._prog_lbl.config(text=f"0 / {self._total}")

        threading.Thread(target=self._run_batch,
                         args=(files,), daemon=True).start()

    def _stop_conversion(self):
        self._running = False
        self._log_line("\n⏹  Detenido por el usuario.\n", "warn")

    def _run_batch(self, files: list[Path]):
        n_workers = self._workers.get()
        pairs = [(f, self._resolve_output(f)) for f in files]
        t0 = time.time()

        with ThreadPoolExecutor(max_workers=n_workers) as ex:
            futures = {ex.submit(convert_file, src, dst): src
                       for src, dst in pairs}
            for future in as_completed(futures):
                if not self._running:
                    ex.shutdown(wait=False, cancel_futures=True)
                    break
                src_path, ok, msg = future.result()
                self._q.put(("result", src_path, ok, msg))

        elapsed = time.time() - t0
        self._q.put(("done", elapsed))

    # ── cola de mensajes (hilo principal) ──
    def _poll_queue(self):
        try:
            while True:
                item = self._q.get_nowait()
                if item[0] == "result":
                    _, src, ok, msg = item
                    self._done += 1
                    tag = "ok" if ok else "err"
                    icon = "✓" if ok else "✗"
                    name = Path(src).name
                    self._log_line(f"  {icon}  {name}  —  {msg}\n", tag)
                    self._prog_bar.set(self._done / self._total)
                    self._prog_lbl.config(
                        text=f"{self._done} / {self._total}")
                elif item[0] == "done":
                    elapsed = item[1]
                    self._log_line(
                        f"\n✅  Completado en {elapsed:.1f}s\n", "ok")
                    self._running = False
                    self._start_btn.config(state="normal")
                    self._stop_btn.config(state="disabled")
        except queue.Empty:
            pass
        self.after(80, self._poll_queue)

    # ── log helpers ───────────────────────
    def _log_line(self, text: str, tag: str = ""):
        self._log.config(state="normal")
        ts = datetime.now().strftime("%H:%M:%S")
        self._log.insert("end", f"[{ts}] ", "dim")
        self._log.insert("end", text, tag)
        self._log.see("end")
        self._log.config(state="disabled")

    def _clear_log(self):
        self._log.config(state="normal")
        self._log.delete("1.0", "end")
        self._log.config(state="disabled")


# ──────────────────────────────────────────
#  Entry point
# ──────────────────────────────────────────
if __name__ == "__main__":
    app = App()
    app.mainloop()