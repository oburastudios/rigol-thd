"""Tkinter desktop window.

The measurement runs on its own thread and the window is updated from a
queue, so it never freezes while a deep-memory read is in progress.

Every label is looked up through :func:`rigol_thd.i18n.t`.  Tkinter builds
its widgets once, so changing the language rebuilds the window from the
same variables -- the values the user typed survive the switch.
"""
from __future__ import annotations

import os
import queue
import threading
import time
import traceback

from .analysis import DEFAULT_WINDOW, analyze, available_windows
from .i18n import t
from .platformsupport import enable_dpi_awareness, screen_scaling
from .report import (eng, format_text, write_csv, write_html, write_json,
                     write_pdf, write_waveform_csv)

#: Acquisition types, keyed by the label shown in the combobox.  The label
#: is translated, so the map is rebuilt whenever the language changes.
ACQ_ORDER = ("HRESolution", "NORMal", "AVERages", "PEAK")


def acq_labels() -> dict:
    """label -> SCPI acquisition type, in the current language."""
    return {t("web.acq_hres") if a == "HRESolution" else a: a
            for a in ACQ_ORDER}


def _require_tk():
    try:
        import tkinter  # noqa: F401
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(t("err.tkinter_missing")) from exc


class ThdApp:
    def __init__(self, root, defaults=None):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.root = root
        d = defaults or {}
        root.geometry("1340x860")
        root.minsize(1040, 660)

        self.scope = None
        # The hardware profile caps the record length and the sine fit, the
        # same way the command line and the web interface do; without it a
        # 200 M-point memory depth would be read whole.
        try:
            from .tuning import get_profile
            self.profile = get_profile(d.get("profile") or "auto")
        except Exception:
            from .tuning import PROFILES
            self.profile = dict(PROFILES["desktop"], name="desktop",
                                hardware="")
        self.q: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self.stop_flag = threading.Event()
        self.last = None            # (result, volts, metadata)
        self.trend_path = None
        self.busy = False
        self.acq_map = acq_labels()

        # --- variables ------------------------------------------------
        V = tk.StringVar
        self.v_res = V(value=d.get("scope") or d.get("sim") or "192.168.1.50")
        self.v_ch = tk.IntVar(value=d.get("ch", 1))
        self.v_auto = tk.BooleanVar(value=True)
        self.v_f0 = V(value="")
        self.v_cycles = tk.IntVar(value=d.get("cycles", 200))
        self.v_harm = tk.IntVar(value=d.get("harmonics", 20))
        self.v_window = V(value=d.get("window", DEFAULT_WINDOW))
        self.v_acq = V(value=next(iter(self.acq_map)))
        self.v_avg = tk.IntVar(value=16)
        self.v_coup = V(value="AC")
        self.v_bw = V(value="auto")
        self.v_hp = V(value="")
        self.v_bwhi = V(value="")
        self.v_sinefit = tk.BooleanVar(value=True)
        self.v_dark = tk.BooleanVar(value=False)
        self.v_interval = tk.DoubleVar(value=3.0)
        self.v_status = V(value=t("srv.ready"))
        self.v_idn = V(value=t("gui.no_link"))
        self.v_lang = V(value="")

        self._build()
        self.root.after(120, self._poll)

    # ------------------------------------------------------------------
    def _build(self):
        """Create every widget.  Called again after a language change."""
        tk, ttk = self.tk, self.ttk
        root = self.root
        pad = dict(padx=6, pady=3)
        root.title(t("gui.title"))
        self.acq_map = acq_labels()
        if self.v_acq.get() not in self.acq_map:
            self.v_acq.set(next(iter(self.acq_map)))

        # ---- connection strip ----------------------------------------
        top = ttk.Frame(root)
        top.pack(fill="x", padx=10, pady=(10, 4))
        ttk.Label(top, text=t("gui.device")).pack(side="left")
        ttk.Entry(top, textvariable=self.v_res, width=38).pack(side="left",
                                                               padx=6)
        self.btn_conn = ttk.Button(
            top, text=t("gui.disconnect") if self.scope is not None
            else t("gui.connect"), command=self.on_connect)
        self.btn_conn.pack(side="left", padx=3)
        ttk.Button(top, text=t("web.sim"),
                   command=self.on_sim).pack(side="left")
        ttk.Label(top, textvariable=self.v_idn, foreground="#666").pack(
            side="left", padx=14)
        self._build_language(top)

        # ---- status strip (packed first so it is never clipped) -------
        st = ttk.Frame(root)
        st.pack(side="bottom", fill="x", padx=10, pady=(0, 8))
        ttk.Label(st, textvariable=self.v_status).pack(side="left")
        self.prog = ttk.Progressbar(st, mode="determinate", length=240)
        self.prog.pack(side="right")

        # ---- main split ----------------------------------------------
        main = ttk.Panedwindow(root, orient="horizontal")
        main.pack(fill="both", expand=True, padx=10, pady=4)
        left = ttk.Frame(main, width=330)
        right = ttk.Frame(main)
        main.add(left, weight=0)
        main.add(right, weight=1)

        # ---- left: settings ------------------------------------------
        box = ttk.LabelFrame(left, text=t("gui.grp_scope"))
        box.pack(fill="x", **pad)

        def row(parent, label, widget, rr):
            ttk.Label(parent, text=label).grid(row=rr, column=0, sticky="w",
                                               padx=6, pady=2)
            widget.grid(row=rr, column=1, sticky="ew", padx=6, pady=2)
            parent.columnconfigure(1, weight=1)
            return rr + 1

        r = 0
        r = row(box, t("web.channel"), ttk.Spinbox(
            box, from_=1, to=4, textvariable=self.v_ch, width=8), r)
        r = row(box, t("web.acquisition"), ttk.Combobox(
            box, textvariable=self.v_acq, values=list(self.acq_map),
            state="readonly", width=16), r)
        r = row(box, t("web.averages"), ttk.Spinbox(
            box, from_=2, to=65536, textvariable=self.v_avg, width=8), r)
        r = row(box, t("web.coupling"), ttk.Combobox(
            box, textvariable=self.v_coup, values=["AC", "DC"],
            state="readonly", width=8), r)
        r = row(box, t("web.bwlimit"), ttk.Combobox(
            box, textvariable=self.v_bw, values=["auto", "OFF", "20M", "250M"],
            state="readonly", width=8), r)
        ttk.Checkbutton(box, text=t("gui.auto_setup"),
                        variable=self.v_auto).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=6, pady=(4, 6))

        box2 = ttk.LabelFrame(left, text=t("gui.grp_measure"))
        box2.pack(fill="x", **pad)
        r = 0
        r = row(box2, t("web.f0_auto"),
                ttk.Entry(box2, textvariable=self.v_f0, width=12), r)
        r = row(box2, t("web.cycles"), ttk.Spinbox(
            box2, from_=10, to=100000, increment=50,
            textvariable=self.v_cycles, width=10), r)
        r = row(box2, t("web.harmonics"), ttk.Spinbox(
            box2, from_=2, to=100, textvariable=self.v_harm, width=10), r)
        r = row(box2, t("web.window"), ttk.Combobox(
            box2, textvariable=self.v_window, values=available_windows(),
            state="readonly", width=16), r)
        r = row(box2, t("web.band_low"),
                ttk.Entry(box2, textvariable=self.v_hp, width=12), r)
        r = row(box2, t("web.band_high"),
                ttk.Entry(box2, textvariable=self.v_bwhi, width=12), r)
        ttk.Checkbutton(box2, text=t("gui.sinefit"),
                        variable=self.v_sinefit).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=6, pady=(4, 6))

        box3 = ttk.LabelFrame(left, text=t("gui.grp_run"))
        box3.pack(fill="x", **pad)
        br = ttk.Frame(box3)
        br.pack(fill="x", padx=6, pady=6)
        self.btn_once = ttk.Button(br, text=t("web.measure_once"),
                                   command=self.on_once)
        self.btn_once.pack(side="left")
        self.btn_cont = ttk.Button(br, text=t("web.measure_cont"),
                                   command=self.on_cont)
        self.btn_cont.pack(side="left", padx=4)
        self.btn_stop = ttk.Button(br, text=t("web.stop"),
                                   command=self.on_stop, state="disabled")
        self.btn_stop.pack(side="left")
        ir = ttk.Frame(box3)
        ir.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Label(ir, text=t("gui.interval")).pack(side="left")
        ttk.Spinbox(ir, from_=0.5, to=600, increment=0.5, width=7,
                    textvariable=self.v_interval).pack(side="left", padx=6)
        ttk.Checkbutton(ir, text=t("gui.dark"), variable=self.v_dark,
                        command=self._redraw).pack(side="left", padx=8)

        box4 = ttk.LabelFrame(left, text=t("gui.grp_export"))
        box4.pack(fill="x", **pad)
        er = ttk.Frame(box4)
        er.pack(fill="x", padx=6, pady=6)
        ttk.Button(er, text=t("gui.save_report"),
                   command=self.on_export).pack(side="left")
        ttk.Button(er, text=t("gui.save_wave"),
                   command=self.on_export_wave).pack(side="left", padx=4)

        # ---- lower left: summary values ------------------------------
        box5 = ttk.LabelFrame(left, text=t("gui.grp_result"))
        box5.pack(fill="both", expand=True, **pad)
        self.kpi = {}
        keys = [("f0", "f0"), ("V1", "V1"), ("THD", "THD (F)"),
                ("THDN", "THD+N"), ("SINAD", "SINAD"), ("SNR", "SNR"),
                ("ENOB", "ENOB"), ("SFDR", "SFDR"), ("DC", "DC"),
                ("CREST", t("gui.crest")), ("FITTHD", t("web.kpi_fit"))]
        for i, (key, label) in enumerate(keys):   # compact two-column grid
            rr, cc = i // 2, (i % 2) * 2
            ttk.Label(box5, text=label, foreground="#666").grid(
                row=rr, column=cc, sticky="w", padx=(8, 2), pady=1)
            var = self.tk.StringVar(value="-")
            ttk.Label(box5, textvariable=var,
                      font=("TkFixedFont", 9, "bold")).grid(
                row=rr, column=cc + 1, sticky="e", padx=(2, 8), pady=1)
            self.kpi[key] = var
        box5.columnconfigure(1, weight=1)
        box5.columnconfigure(3, weight=1)

        # ---- right: tabs ---------------------------------------------
        nb = ttk.Notebook(right)
        nb.pack(fill="both", expand=True)
        self.tab_plot = ttk.Frame(nb)
        nb.add(self.tab_plot, text=t("gui.tab_plot"))
        self.tab_tab = ttk.Frame(nb)
        nb.add(self.tab_tab, text=t("web.harmonics_card"))
        self.tab_txt = ttk.Frame(nb)
        nb.add(self.tab_txt, text=t("gui.tab_report"))
        self.nb = nb

        self._build_canvas()

        cols = ("n", "f", "vrms", "dbc", "pct", "phase", "note")
        heads = (t("col.order"), t("col.frequency"), t("col.vrms"),
                 t("col.dbc"), t("col.percent"), t("gui.col_phase"),
                 t("col.note"))
        tv = ttk.Treeview(self.tab_tab, columns=cols, show="headings",
                          height=24)
        for c, h in zip(cols, heads):
            tv.heading(c, text=h)
            tv.column(c, width=100 if c != "note" else 150,
                      anchor="e" if c != "note" else "w")
        tv.column("n", width=50)
        sb = ttk.Scrollbar(self.tab_tab, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree = tv

        txt = tk.Text(self.tab_txt, wrap="none", font=("TkFixedFont", 9))
        sb2 = ttk.Scrollbar(self.tab_txt, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=sb2.set, state="disabled")
        txt.pack(side="left", fill="both", expand=True)
        sb2.pack(side="right", fill="y")
        self.text = txt

        self._set_busy(self.busy, self.busy)
        if self.last:
            self._show(*self.last)

    def _build_canvas(self):
        import matplotlib
        matplotlib.use("TkAgg", force=False)
        from matplotlib.backends.backend_tkagg import (FigureCanvasTkAgg,
                                                       NavigationToolbar2Tk)
        from matplotlib.figure import Figure
        self.fig = Figure(figsize=(6.8, 5.2), dpi=100)
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.tab_plot)
        tb_frame = self.ttk.Frame(self.tab_plot)
        tb_frame.pack(side="bottom", fill="x")
        self.toolbar = NavigationToolbar2Tk(self.canvas, tb_frame,
                                            pack_toolbar=False)
        self.toolbar.update()
        self.toolbar.pack(side="left", fill="x")
        self.canvas.get_tk_widget().pack(side="top", fill="both", expand=True)

    # ---- language -----------------------------------------------------
    def _build_language(self, parent):
        from .i18n import available, current
        ttk = self.ttk
        langs = available()
        if len(langs) < 2:
            return
        self._lang_codes = {entry["name"]: entry["code"] for entry in langs}
        now = current()
        for entry in langs:
            if entry["code"] == now:
                self.v_lang.set(entry["name"])
        ttk.Label(parent, text=t("srv.banner_language").capitalize() + ":"
                  ).pack(side="right", padx=(8, 2))
        cb = ttk.Combobox(parent, textvariable=self.v_lang,
                          values=list(self._lang_codes), state="readonly",
                          width=12)
        cb.pack(side="right")
        cb.bind("<<ComboboxSelected>>", lambda _e: self._switch_language())

    def _switch_language(self):
        """Load another language and rebuild the window in place."""
        from .i18n import set_language
        code = (getattr(self, "_lang_codes", {}) or {}).get(self.v_lang.get())
        if not code:
            return
        set_language(code)
        try:
            from .settings import Settings
            store = Settings()
            store.update({"language": code})
        except Exception:
            pass                     # an unwritable settings file is not fatal
        for child in list(self.root.winfo_children()):
            child.destroy()
        self.v_status.set(t("srv.ready"))
        if self.scope is None:
            self.v_idn.set(t("gui.no_link"))
        self._build()

    # ------------------------------------------------------------------
    def _status(self, msg):
        self.v_status.set(msg)

    def _set_busy(self, busy, cont=False):
        self.busy = busy
        self.btn_once.configure(state="disabled" if busy else "normal")
        self.btn_cont.configure(state="disabled" if busy else "normal")
        self.btn_stop.configure(state="normal" if busy and cont
                                else "disabled")

    # ---- connection ---------------------------------------------------
    def on_sim(self):
        self.v_res.set(
            "sim:f0=1000,h2=-62,h3=-55,h5=-70,noise=3e-5,bits=8,hres=4")
        self.on_connect()

    def on_connect(self):
        from tkinter import messagebox
        if self.scope is not None:
            try:
                self.scope.close()
            except Exception:
                pass
            self.scope = None
            self.v_idn.set(t("gui.no_link"))
            self.btn_conn.configure(text=t("gui.connect"))
            self._status(t("gui.link_closed"))
            return
        res = self.v_res.get().strip()
        self._status(t("web.connecting"))
        self.root.update_idletasks()
        try:
            from .demo import parse_resource
            if parse_resource(res):
                from .demo import DemoScope
                self.scope = DemoScope(res)
            elif res.lower().startswith("sim"):
                from .simulate import SimScope
                self.scope = SimScope(res)
            else:
                from .scope import MSO5000
                self.scope = MSO5000(res, timeout=30.0)
            self.v_idn.set(self.scope.idn)
            self.btn_conn.configure(text=t("gui.disconnect"))
            self._status(t("srv.connected"))
        except Exception as exc:
            self.scope = None
            self._status(t("gui.connect_error"))
            messagebox.showerror(t("gui.connect_error"), str(exc))

    # ---- measurement --------------------------------------------------
    def _collect(self) -> dict:
        def fnum(sv):
            text = sv.get().strip().replace(",", ".")
            return float(text) if text else None
        return dict(
            ch=int(self.v_ch.get()),
            auto=bool(self.v_auto.get()),
            f0=fnum(self.v_f0),
            cycles=int(self.v_cycles.get()),
            harmonics=int(self.v_harm.get()),
            window=self.v_window.get(),
            acq=self.acq_map[self.v_acq.get()],
            averages=int(self.v_avg.get()),
            coupling=self.v_coup.get(),
            bwlimit=self.v_bw.get(),
            hp=fnum(self.v_hp), bw=fnum(self.v_bwhi),
            sinefit=bool(self.v_sinefit.get()),
            interval=float(self.v_interval.get()),
        )

    def on_once(self):
        self._start(False)

    def on_cont(self):
        self._start(True)

    def on_stop(self):
        self.stop_flag.set()
        self._status(t("srv.stopping"))

    def _start(self, continuous):
        from tkinter import messagebox
        if self.scope is None:
            messagebox.showwarning(t("gui.no_link_title"),
                                   t("gui.no_link_msg"))
            return
        try:
            cfg = self._collect()
        except ValueError as exc:
            messagebox.showerror(t("gui.bad_value"), str(exc))
            return
        self.stop_flag.clear()
        self._set_busy(True, continuous)
        self.worker = threading.Thread(target=self._run,
                                       args=(cfg, continuous), daemon=True)
        self.worker.start()

    def _run(self, cfg, continuous):
        try:
            sc = self.scope
            if cfg["auto"]:
                self.q.put(("status", t("srv.auto_setup")))
                sc.auto_setup(
                    cfg["ch"], f0=cfg["f0"], cycles=cfg["cycles"],
                    max_harmonic=cfg["harmonics"], acq=cfg["acq"],
                    averages=(cfg["averages"]
                              if cfg["acq"].startswith("AVER") else None),
                    coupling=cfg["coupling"], bwlimit=cfg["bwlimit"],
                    max_mem=self.profile["max_mem"])
            else:
                sc.configure_channel(cfg["ch"], coupling=cfg["coupling"],
                                     bwlimit=None if cfg["bwlimit"] == "auto"
                                     else cfg["bwlimit"])
                sc.configure_acquire(
                    cfg["acq"], averages=(cfg["averages"]
                                          if cfg["acq"].startswith("AVER")
                                          else None))
            while True:
                if self.stop_flag.is_set():
                    break
                if continuous and cfg["acq"].startswith("AVER"):
                    sc.average_settle(cfg["averages"])
                elif continuous:
                    sc.run()
                    time.sleep(min(0.8, cfg["interval"] * 0.3))
                    sc.stop()
                self.q.put(("status", t("srv.reading")))
                fs, v, meta = sc.read_waveform(
                    cfg["ch"], max_points=self.profile["max_mem"],
                    progress=lambda a, b: self.q.put(("prog", (a, b))))
                self.q.put(("status", t("srv.analyzing")))
                r = analyze(v, fs, f0=cfg["f0"], max_harmonic=cfg["harmonics"],
                            window=cfg["window"], hp=cfg["hp"], bw=cfg["bw"],
                            sinefit=cfg["sinefit"],
                            sinefit_max=self.profile["sinefit_max"],
                            meta=meta)
                self.q.put(("result", (r, v, meta)))
                if not continuous or self.stop_flag.is_set():
                    break
                t_end = time.time() + cfg["interval"]
                while time.time() < t_end:
                    if self.stop_flag.is_set():
                        break
                    time.sleep(0.05)
        except Exception as exc:
            self.q.put(("error", f"{exc}\n\n{traceback.format_exc()}"))
        finally:
            self.q.put(("done", None))

    # ---- queue --------------------------------------------------------
    def _poll(self):
        from tkinter import messagebox
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "status":
                    self._status(payload)
                elif kind == "prog":
                    a, b = payload
                    self.prog.configure(maximum=b, value=a)
                elif kind == "result":
                    self.last = payload
                    self._show(*payload)
                elif kind == "error":
                    self._status(t("srv.error"))
                    messagebox.showerror(t("gui.measure_error"),
                                         payload.split("\n\n")[0])
                    print(payload)
                elif kind == "done":
                    self._set_busy(False)
                    self.prog.configure(value=0)
                    if self.v_status.get() != t("srv.error"):
                        self._status(t("srv.ready"))
        except queue.Empty:
            pass
        self.root.after(120, self._poll)

    # ---- display ------------------------------------------------------
    def _show(self, r, v, meta):
        k = self.kpi
        k["f0"].set(eng(r.f0, "Hz", 8))
        k["V1"].set(eng(r.v1_rms, "Vrms"))
        k["THD"].set(f"{r.thd_f_pct:.5f} %  ({r.thd_f_db:.1f} dB)")
        k["THDN"].set(f"{r.thdn_f_pct:.5f} %")
        k["SINAD"].set(f"{r.sinad_db:.2f} dB")
        k["SNR"].set(f"{r.snr_db:.2f} dB")
        k["ENOB"].set(f"{r.enob:.2f} bit")
        k["SFDR"].set(f"{r.sfdr_db:.1f} dBc")
        k["DC"].set(eng(r.dc, "V"))
        k["CREST"].set(f"{r.crest:.3f}")
        k["FITTHD"].set(f"{r.fit['thd_f_pct']:.5f} %" if r.fit else "-")

        self.tree.delete(*self.tree.get_children())
        self.tree.insert("", "end", values=(
            1, eng(r.f0, "Hz"), eng(r.v1_rms, "V"), "0.00", "100.000",
            "0.0", t("report.fundamental_short")))
        for h in r.harmonics:
            note = (t("note.folded") if h.folded
                    else (t("note.excluded") if h.excluded else ""))
            self.tree.insert("", "end", values=(
                h.order, eng(h.freq, "Hz"), eng(h.vrms, "V"),
                f"{h.dbc:.2f}", f"{h.percent:.4f}", f"{h.phase_deg:.1f}",
                note))

        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", format_text(r, meta))
        self.text.configure(state="disabled")

        self._redraw()
        warn = t("gui.warn_count", n=len(r.warnings)) if r.warnings else ""
        self._status(t("gui.measure_done", thd=f"{r.thd_f_pct:.5f}",
                       warn=warn))

    def _redraw(self):
        if not self.last:
            return
        from .plotting import make_figure
        r, v, meta = self.last
        self.fig.clear()
        tmp = make_figure(r, v, dark=self.v_dark.get(),
                          title=f"{meta.get('model','')} "
                                f"CH{meta.get('channel','')}")
        # swap the canvas's figure rather than moving the new axes over
        self.fig = tmp
        self.canvas.figure = tmp
        tmp.set_canvas(self.canvas)
        self.canvas.draw_idle()

    # ---- export --------------------------------------------------------
    def on_export(self):
        from tkinter import filedialog, messagebox
        if not self.last:
            messagebox.showinfo(t("gui.no_data"), t("gui.no_data_msg"))
            return
        path = filedialog.asksaveasfilename(
            title=t("gui.save_report"), defaultextension=".pdf",
            initialfile=time.strftime("thd_%Y%m%d_%H%M%S"),
            filetypes=[(t("gui.ft_pdf"), "*.pdf"),
                       (t("gui.ft_html"), "*.html"), ("CSV", "*.csv"),
                       ("JSON", "*.json"), (t("gui.ft_text"), "*.txt"),
                       ("PNG", "*.png")])
        if not path:
            return
        r, v, meta = self.last
        base, ext = os.path.splitext(path)
        ext = ext.lower()
        try:
            if ext == ".pdf":
                write_pdf(r, path, meta, v)
            elif ext in (".html", ".png"):
                png = base + ".png"
                from .plotting import plot_to_png
                plot_to_png(r, png, v, dark=self.v_dark.get())
                if ext == ".html":
                    write_html(r, path, meta, png)
            elif ext == ".csv":
                write_csv(r, path, meta)
            elif ext == ".json":
                write_json(r, path, meta)
            elif ext == ".txt":
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(format_text(r, meta))
            self._status(t("gui.saved", name=os.path.basename(path)))
        except Exception as exc:
            messagebox.showerror(t("gui.save_error"), str(exc))

    def on_export_wave(self):
        from tkinter import filedialog, messagebox
        if not self.last:
            messagebox.showinfo(t("gui.no_data"), t("gui.no_data_msg"))
            return
        path = filedialog.asksaveasfilename(
            title=t("gui.save_wave"), defaultextension=".csv",
            initialfile=time.strftime("waveform_%Y%m%d_%H%M%S.csv"),
            filetypes=[("CSV", "*.csv")])
        if not path:
            return
        r, v, meta = self.last
        try:
            dec = max(1, v.size // 500_000)
            write_waveform_csv(path, r.fs, v, dec)
            self._status(t("gui.saved_rows", name=os.path.basename(path),
                           rows=f"{v.size // dec:,}"))
        except Exception as exc:
            messagebox.showerror(t("gui.save_error"), str(exc))


def run_gui(args=None) -> int:
    # Before the first window exists: without this the window is drawn at
    # 96 dpi and then stretched by Windows, which looks blurred.
    enable_dpi_awareness()
    _require_tk()
    import tkinter as tk
    from tkinter import ttk

    from .i18n import init_from_settings
    from .settings import Settings
    lang = getattr(args, "lang", None) if args is not None else None
    try:
        init_from_settings(Settings(getattr(args, "state_file", None)), lang)
    except Exception:
        init_from_settings(None, lang)

    root = tk.Tk()
    # Tk 8.6 lays everything out at 96 dpi; on a scaled Windows display the
    # text would come out a third too small without this.
    scale = screen_scaling()
    if scale > 1.05:
        try:
            root.tk.call("tk", "scaling", scale * 96.0 / 72.0)
        except Exception:
            pass
    try:
        ttk.Style().theme_use("clam")
    except Exception:
        pass
    defaults = vars(args) if args is not None else {}
    ThdApp(root, defaults)
    root.mainloop()
    return 0
