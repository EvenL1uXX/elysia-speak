# -*- coding: utf-8 -*-
"""爱莉希雅 · 试音台（长文本版）

贴 md / txt → 自动切段 → 逐段合成 → 分段试听 → 挑满意的保存。
不联网、不调用云端接口，音色来自你本地部署的 GPT-SoVITS v2Pro（路径在 config.json 里配）。
"""
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
import wave
from tkinter import ttk, messagebox, filedialog

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import engine
import textproc as tp
import tones

try:
    import winsound
except Exception:  # pragma: no cover
    winsound = None

# ---------------------------------------------------------------- 爱莉希雅主题色板
# 粉晶玫瑰 + 琉璃浅紫 + 香槟微光 + 珍珠白底
BG = "#FDF5F9"
CARD = "#FFFFFF"
CARD_SOFT = "#FFF8FC"
INK = "#3D2636"
MUTED = "#927A8A"
ACCENT = "#E85C90"
ACCENT_DK = "#C73E73"
ACCENT_SOFT = "#FCE8F1"
LAVENDER = "#9B7EDE"
LAVENDER_SOFT = "#F3EEFF"
GOLD = "#D4A359"
BORDER = "#F1D4E3"
BORDER_STRONG = "#E4B8D0"
OK_GREEN = "#2E9E63"
ERR_RED = "#D94B64"

# 16 组与粉晶/琉璃紫和谐统一的马卡龙色调：(背景, 文字, 边框)
BLOCK_COLORS = {
    "gentle":    ("#FDE6F0", "#B02A63", "#F6BDD6"),
    "whisper":   ("#EFE9FC", "#5C3FA3", "#D5C6F6"),
    "happy":     ("#FFF4DC", "#A66300", "#F5DBA3"),
    "playful":   ("#FFEBE2", "#C44B27", "#F8CBB6"),
    "serious":   ("#ECEEF4", "#3E4A5E", "#CFD5E2"),
    "calm":      ("#E5F5F4", "#176B65", "#BCE2DF"),
    "sad":       ("#E8F1FD", "#255FA6", "#C3D9F9"),
    "shy":       ("#FFE8ED", "#BE2E50", "#F7BFC9"),
    "surprised": ("#FFF0E1", "#C65A0B", "#F6D3B0"),
    "annoyed":   ("#FCE7E4", "#A43326", "#F3C0B8"),
    "sleepy":    ("#F4EAFA", "#74369E", "#DFC6F0"),
    "wistful":   ("#F4EDF0", "#6B4A58", "#DFCED6"),
    "firm":      ("#E7F5EC", "#246B43", "#BEE3CB"),
    "flirty":    ("#FBDCEB", "#9A1D5A", "#F2B2D1"),
    "urgent":    ("#FFF1D6", "#B35A00", "#F5D49B"),
    "loud":      ("#FFE2E6", "#B3243B", "#F5B5BF"),
}
CHIP_NONE = ("#F5EFF3", "#826F7B", "#E4D7DF")

FONT = "Microsoft YaHei UI"
FORCES = [("轻", 0.65), ("标准", 1.0), ("强", 1.4)]

DOC_DIR = os.path.join(engine.ROOT, "参考说明")
ICON_PATH = os.path.join(engine.ROOT, "icon.ico")
SAMPLE_MD = """# 第一段 · 等

（温柔）来了来了。今天的光很好呢，我一直在等你。
你迟到了哦，这可要记一笔。

# 第二段 · 让

（俏皮）不过呢，最好的位置我替你留着。
（小声）……其实，我也没别的地方可去。
"""


def btn(parent, text, cmd, accent=False, soft=False):
    if accent:
        st = "Accent.TButton"
    elif soft:
        st = "Soft.TButton"
    else:
        st = "Ghost.TButton"
    return ttk.Button(parent, text=text, command=cmd, style=st, cursor="hand2")


def _hex_to_rgb(h):
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _lerp_color(c1, c2, t):
    r1, g1, b1 = _hex_to_rgb(c1)
    r2, g2, b2 = _hex_to_rgb(c2)
    r = int(r1 + (r2 - r1) * t)
    g = int(g1 + (g2 - g1) * t)
    b = int(b1 + (b2 - b1) * t)
    return "#%02X%02X%02X" % (r, g, b)


class App:
    def __init__(self, root):
        self.root = root
        self.cfg = engine.load_config()
        self.cfg_error = engine.get_config_error()
        self.q = queue.Queue()
        self.plan = None
        self.overrides = {}
        self.sent_tones = {}
        self.para_rows = {}
        self.result = None
        self.selected_para = None
        self.playing = None
        self.play_start = 0.0
        self.play_dur = 0.0
        self._tick_job = None
        self.job_thread = None
        self.stop_flag = threading.Event()
        self.pause_flag = threading.Event()
        self.busy = False
        self.armed = None
        self.force = 1.0
        self._drag = None
        self._hover_row = None
        self._rebuild_job = None
        self._watch = False
        self.autoplay = tk.BooleanVar(value=False)
        self.default_tone = tk.StringVar(value="中性")
        self.stop_on_exit = tk.BooleanVar(value=bool(self.cfg.get("stop_server_on_exit", True)))
        self._active_tab = "make"
        self._nav_btns = {}
        self._pages = {}
        self._slider_labels = {}

        root.title("✦ 爱莉希雅 · 试音台")
        root.geometry("1520x960+60+28")
        root.minsize(1240, 820)
        root.configure(bg=BG)
        self._load_icon()
        self._style()
        self._build()
        self._pump()

        stale = engine.clear_takes()
        if stale:
            self.log("上次未清理的临时文件已移除 %d 个" % stale)

        self.txt.insert("1.0", SAMPLE_MD)
        self.root.after(400, lambda: (setattr(self, "_watch", True), self.rebuild()))
        self.log("♪ 准备好了哦，贴入 md / txt，点「解析」再合成吧。")

        if self.cfg_error:
            self.log("配置读取异常：" + self.cfg_error.replace("\n", " "))
            self.set_status("配置格式有误", False)
            self.root.after(250, lambda: messagebox.showwarning("配置读取失败", self.cfg_error))

    def _load_icon(self):
        if os.path.exists(ICON_PATH):
            try:
                self.root.iconbitmap(ICON_PATH)
            except Exception:
                pass

    # ------------------------------------------------------------ style
    def _style(self):
        s = ttk.Style()
        try:
            s.theme_use("clam")
        except Exception:
            pass
        s.configure(".", background=BG, foreground=INK, font=(FONT, 10))
        s.configure("TFrame", background=BG)
        s.configure("TLabel", background=BG, foreground=INK, font=(FONT, 10))
        s.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=(FONT, 9))
        s.configure("Card.TLabel", background=CARD, foreground=INK, font=(FONT, 10))

        s.configure("Accent.TButton", background=ACCENT, foreground="#FFFFFF",
                    borderwidth=0, focusthickness=0, padding=(16, 7),
                    font=(FONT, 10, "bold"))
        s.map("Accent.TButton",
              background=[("active", ACCENT_DK), ("disabled", "#F2BCD0")],
              foreground=[("disabled", "#FFF4F8")])

        s.configure("Soft.TButton", background=ACCENT_SOFT, foreground=ACCENT_DK,
                    borderwidth=1, bordercolor=BORDER_STRONG, relief="solid",
                    focusthickness=0, padding=(12, 5), font=(FONT, 9, "bold"))
        s.map("Soft.TButton",
              background=[("active", "#FAD6E7"), ("disabled", "#F8EDF2")],
              foreground=[("disabled", "#C4A8B6")])

        s.configure("Ghost.TButton", background="#FFFFFF", foreground=INK,
                    borderwidth=1, bordercolor=BORDER, relief="solid",
                    focusthickness=0, padding=(11, 5), font=(FONT, 9))
        s.map("Ghost.TButton",
              background=[("active", "#FEF0F6"), ("disabled", "#FAF5F8")],
              foreground=[("disabled", "#BFAAB6")])

        s.configure("TEntry", fieldbackground=CARD_SOFT, foreground=INK,
                    bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                    padding=(8, 5), insertcolor=ACCENT)
        s.map("TEntry", bordercolor=[("focus", ACCENT)])

        s.configure("TCombobox", fieldbackground=CARD_SOFT, background=ACCENT_SOFT,
                    foreground=INK, bordercolor=BORDER, arrowcolor=ACCENT_DK,
                    padding=(6, 4))
        s.map("TCombobox", fieldbackground=[("readonly", CARD_SOFT)],
              bordercolor=[("focus", ACCENT)])

        s.configure("TScale", background=CARD, troughcolor="#F5DCE8",
                    borderwidth=0, sliderthickness=14)
        s.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=INK,
                    rowheight=34, borderwidth=0, font=(FONT, 9))
        s.configure("Treeview.Heading", background="#FBEAF3", foreground=INK,
                    font=(FONT, 9, "bold"), relief="flat", padding=(6, 7))
        s.map("Treeview",
              background=[("selected", "#FBD6E8")],
              foreground=[("selected", INK)])

        s.configure("Pink.Horizontal.TProgressbar", background=ACCENT,
                    troughcolor="#F6DFEA", bordercolor="#F6DFEA",
                    lightcolor=ACCENT, darkcolor=ACCENT, borderwidth=0, thickness=8)
        s.configure("Play.Horizontal.TProgressbar", background=LAVENDER,
                    troughcolor="#EFE6FA", bordercolor="#EFE6FA",
                    lightcolor=LAVENDER, darkcolor=LAVENDER, borderwidth=0, thickness=6)

        s.configure("Vertical.TScrollbar", background="#F6DCE8", troughcolor=CARD_SOFT,
                    bordercolor=CARD_SOFT, arrowcolor=ACCENT_DK, relief="flat")

    def _card(self, parent, accent_top=False, **kw):
        outer = tk.Frame(parent, bg=CARD, highlightthickness=1,
                         highlightbackground=BORDER, **kw)
        if accent_top:
            tk.Frame(outer, bg=ACCENT, height=2).pack(fill="x", side="top")
        return outer

    # ------------------------------------------------------------ layout
    def _build(self):
        self._build_header()

        self.page_host = tk.Frame(self.root, bg=BG)
        self.page_host.pack(fill="both", expand=True, padx=20, pady=(4, 14))
        self.page_host.rowconfigure(0, weight=1)
        self.page_host.columnconfigure(0, weight=1)

        self.tab_make = tk.Frame(self.page_host, bg=BG)
        self.tab_keep = tk.Frame(self.page_host, bg=BG)
        self.tab_set = tk.Frame(self.page_host, bg=BG)
        self._pages = {"make": self.tab_make, "keep": self.tab_keep, "set": self.tab_set}
        for frm in self._pages.values():
            frm.grid(row=0, column=0, sticky="nsew")

        self._build_make()
        self._build_keep()
        self._build_set()
        self.select_tab("make")
        self.refresh_kept()

    def _build_header(self):
        wrap = tk.Frame(self.root, bg=BG)
        wrap.pack(fill="x", padx=20, pady=(12, 4))

        banner = tk.Frame(wrap, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
        banner.pack(fill="x")

        self.header_canvas = tk.Canvas(banner, height=74, bg="#FCE6F2", highlightthickness=0)
        self.header_canvas.pack(fill="x", expand=True)
        self.header_canvas.bind("<Configure>", self._draw_header_bg)

        # 顶栏前景内容叠加在 Canvas 上（用透明感同色容器）
        left = tk.Frame(self.header_canvas, bg="#FCE7F2")
        self._hdr_left = self.header_canvas.create_window(18, 36, window=left, anchor="w")

        badge = tk.Label(left, text="✦", bg=ACCENT, fg="#FFFFFF",
                         font=(FONT, 13, "bold"), width=2, pady=2)
        badge.pack(side="left", padx=(0, 10))

        title_col = tk.Frame(left, bg="#FCE7F2")
        title_col.pack(side="left")
        tk.Label(title_col, text="爱莉希雅 · 试音台", bg="#FCE7F2", fg=INK,
                 font=(FONT, 16, "bold")).pack(anchor="w")
        tk.Label(title_col, text="往世乐土 · 本地 GPT-SoVITS 语音工作台 · 不联网 · 支持长文本",
                 bg="#FCE7F2", fg=MUTED, font=(FONT, 8)).pack(anchor="w")

        # 居中/偏左导航胶囊
        nav = tk.Frame(self.header_canvas, bg="#F8E9F7")
        self._hdr_nav = self.header_canvas.create_window(490, 37, window=nav, anchor="w")
        for key, text in (("make", "✦ 合成台"), ("keep", "♪ 保留库"), ("set", "⚙ 设定")):
            lb = tk.Label(nav, text=text, font=(FONT, 10, "bold"),
                          padx=18, pady=7, cursor="hand2")
            lb.pack(side="left", padx=4)
            lb.bind("<Button-1>", lambda e, k=key: self.select_tab(k))
            self._nav_btns[key] = lb

        # 右侧状态胶囊
        status_pill = tk.Frame(self.header_canvas, bg="#FFFFFF",
                               highlightthickness=1, highlightbackground=BORDER_STRONG)
        self._hdr_status = self.header_canvas.create_window(1440, 37, window=status_pill, anchor="e")
        self.dot = tk.Label(status_pill, text="●", bg="#FFFFFF", fg=MUTED, font=(FONT, 10))
        self.dot.pack(side="left", padx=(10, 4), pady=4)
        self.status = tk.Label(status_pill, text="检测 GSV 中…", bg="#FFFFFF", fg=INK,
                               font=(FONT, 9))
        self.status.pack(side="left", padx=(0, 12), pady=4)

        # 底部 2px 粉紫渐变棱镜线
        self.prism_line = tk.Canvas(banner, height=3, bg=ACCENT, highlightthickness=0)
        self.prism_line.pack(fill="x")
        self.prism_line.bind("<Configure>", self._draw_prism_line)

    def _draw_header_bg(self, event):
        c = self.header_canvas
        w = max(1, event.width)
        h = max(1, event.height)
        c.delete("bg")
        steps = 48
        step_w = w / float(steps)
        for i in range(steps):
            t = i / float(steps - 1)
            col = _lerp_color("#FCE6F2", "#EFE9FF", t)
            x0 = int(i * step_w)
            x1 = int((i + 1) * step_w) + 1
            c.create_rectangle(x0, 0, x1, h, fill=col, outline="", tags="bg")

        # 爱莉希雅水晶菱面与星芒点缀
        for cx, cy, r, col in (
            (w - 220, 18, 12, "#F5D7EE"),
            (w - 170, 56, 16, "#E5DAFD"),
            (w - 40, 20, 18, "#E7DDFD"),
            (430, 14, 9, "#F7D9EB"),
        ):
            pts = [cx, cy - r, cx + r * 0.72, cy, cx, cy + r, cx - r * 0.72, cy]
            c.create_polygon(pts, fill=col, outline="", tags="bg")

        c.create_text(w - 260, 46, text="✦", fill=GOLD, font=(FONT, 10), tags="bg")
        c.create_text(w - 242, 22, text="✧", fill=ACCENT, font=(FONT, 9), tags="bg")
        c.create_text(w - 30, 56, text="✦", fill=LAVENDER, font=(FONT, 11), tags="bg")

        c.coords(self._hdr_status, w - 16, h // 2)
        nav_x = max(430, min(int(w * 0.44), w - 420))
        c.coords(self._hdr_nav, nav_x, h // 2)
        c.tag_lower("bg")

    def _draw_prism_line(self, event):
        c = self.prism_line
        w = max(1, event.width)
        c.delete("all")
        steps = 36
        sw = w / float(steps)
        for i in range(steps):
            t = i / float(steps - 1)
            col = _lerp_color(ACCENT, LAVENDER, t)
            c.create_rectangle(int(i * sw), 0, int((i + 1) * sw) + 1, 3, fill=col, outline="")

    def select_tab(self, key):
        self._active_tab = key
        self._pages[key].tkraise()
        for k, lb in self._nav_btns.items():
            if k == key:
                lb.configure(bg=ACCENT, fg="#FFFFFF", relief="flat", bd=0)
            else:
                lb.configure(bg="#FFFFFF", fg=INK, relief="solid", bd=1,
                             highlightbackground=BORDER)

    def _build_make(self):
        p = self.tab_make
        p.columnconfigure(0, weight=6, uniform="c")
        p.columnconfigure(1, weight=5, uniform="c")
        p.rowconfigure(0, weight=0)
        p.rowconfigure(1, weight=1)

        # ---------- 左上：台词本
        box = self._card(p)
        box.grid(row=0, column=0, sticky="nsew", padx=(0, 12), pady=(6, 0))
        box.columnconfigure(0, weight=1)
        h = tk.Frame(box, bg=CARD)
        h.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 4))
        tk.Label(h, text="✦ 台词本", bg=CARD, fg=INK, font=(FONT, 11, "bold")).pack(side="left")
        self.src_info = tk.Label(h, text="", bg=CARD, fg=MUTED, font=(FONT, 9))
        self.src_info.pack(side="left", padx=10)
        tk.Label(h, text="默认语气", bg=CARD, fg=MUTED, font=(FONT, 9)).pack(side="right", padx=(0, 6))
        names = ["中性"] + [v["label"] for v in tones.PROFILES.values()]
        cb = ttk.Combobox(h, textvariable=self.default_tone, values=names, width=7,
                          state="readonly")
        cb.pack(side="right")
        cb.bind("<<ComboboxSelected>>", lambda e: self.rebuild())

        txt_wrap = tk.Frame(box, bg=CARD_SOFT, highlightthickness=1, highlightbackground="#F3DCE7")
        txt_wrap.grid(row=1, column=0, sticky="nsew", padx=12, pady=(2, 2))
        txt_wrap.rowconfigure(0, weight=1)
        txt_wrap.columnconfigure(0, weight=1)
        self.txt = tk.Text(txt_wrap, wrap="word", height=7, font=(FONT, 10), bg=CARD_SOFT,
                           fg=INK, relief="flat", padx=10, pady=8, insertbackground=ACCENT,
                           selectbackground="#FBD6E8", selectforeground=INK,
                           spacing1=2, spacing3=2, undo=True)
        self.txt.grid(row=0, column=0, sticky="nsew")
        self.txt.bind("<<Modified>>", self._on_modified)
        self.txt.bind("<Control-Return>", lambda e: (self.synth_all(), "break")[1])
        box.rowconfigure(1, weight=1)

        bar = tk.Frame(box, bg=CARD)
        bar.grid(row=2, column=0, sticky="ew", padx=12, pady=(8, 10))
        btn(bar, "载入 md / txt", self.load_file, soft=True).pack(side="left")
        btn(bar, "全屏编辑", self.open_editor).pack(side="left", padx=6)
        btn(bar, "载入示例", lambda: self.set_text(SAMPLE_MD)).pack(side="left")
        btn(bar, "语气怎么写", self.open_docs).pack(side="right")

        # ---------- 左下：段落规划 + 句子拖拽区
        pc = self._card(p)
        pc.grid(row=1, column=0, sticky="nsew", padx=(0, 12), pady=(10, 0))
        pc.rowconfigure(1, weight=3)
        pc.rowconfigure(3, weight=2)
        pc.columnconfigure(0, weight=1)
        ph = tk.Frame(pc, bg=CARD)
        ph.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 4))
        tk.Label(ph, text="✦ 段落规划", bg=CARD, fg=INK, font=(FONT, 11, "bold")).pack(side="left")
        self.plan_info = tk.Label(ph, text="", bg=CARD, fg=MUTED, font=(FONT, 9))
        self.plan_info.pack(side="left", padx=10)
        btn(ph, "重新解析", self.rebuild, soft=True).pack(side="right")

        cols = ("no", "title", "sent", "tones", "dur", "state")
        self.tree = ttk.Treeview(pc, columns=cols, show="headings", selectmode="browse", height=7)
        for c, t, w, a in (("no", "#", 36, "center"), ("title", "标题", 200, "w"),
                           ("sent", "句", 38, "center"), ("tones", "语气", 135, "w"),
                           ("dur", "时长", 64, "e"), ("state", "状态", 84, "center")):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor=a, stretch=(c == "title"))
        self.tree.grid(row=1, column=0, sticky="nsew", padx=(12, 2))
        self.tree.bind("<<TreeviewSelect>>", self._on_pick_para)
        self.tree.bind("<Double-1>", lambda e: self.play_selected())
        sb = ttk.Scrollbar(pc, orient="vertical", command=self.tree.yview)
        sb.grid(row=1, column=1, sticky="ns", padx=(0, 6))
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.tag_configure("odd", background="#FFF9FC")
        self.tree.tag_configure("done", foreground=OK_GREEN)
        self.tree.tag_configure("busy", foreground=ACCENT_DK)

        tk.Frame(pc, bg=BORDER, height=1).grid(row=2, column=0, columnspan=2, sticky="ew",
                                               padx=12, pady=(8, 0))
        sh = tk.Frame(pc, bg=CARD)
        sh.grid(row=3, column=0, columnspan=2, sticky="nsew", padx=0, pady=0)
        sh.rowconfigure(1, weight=1)
        sh.columnconfigure(0, weight=1)
        shh = tk.Frame(sh, bg=CARD)
        shh.grid(row=0, column=0, sticky="ew", padx=14, pady=(8, 4))
        tk.Label(shh, text="句子微调 · 拖入语气积木", bg=CARD, fg=INK,
                 font=(FONT, 10, "bold")).pack(side="left")
        self.sent_info = tk.Label(shh, text="点选上方段落查看句子", bg=CARD, fg=MUTED, font=(FONT, 9))
        self.sent_info.pack(side="right")

        wrap = tk.Frame(sh, bg=CARD)
        wrap.grid(row=1, column=0, sticky="nsew", padx=(12, 6), pady=(0, 10))
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        self.sent_canvas = tk.Canvas(wrap, bg=CARD, highlightthickness=0, height=120)
        self.sent_canvas.grid(row=0, column=0, sticky="nsew")
        self.sent_inner = tk.Frame(self.sent_canvas, bg=CARD)
        self._sent_win = self.sent_canvas.create_window((0, 0), window=self.sent_inner, anchor="nw")
        self.sent_inner.bind("<Configure>", lambda e: self.sent_canvas.configure(
            scrollregion=self.sent_canvas.bbox("all")))
        self.sent_canvas.bind("<Configure>", lambda e: self.sent_canvas.itemconfigure(
            self._sent_win, width=max(300, e.width - 6)))
        self.sent_canvas.bind("<Enter>", self._bind_sent_wheel)
        self.sent_canvas.bind("<Leave>", self._unbind_sent_wheel)
        sb2 = ttk.Scrollbar(wrap, orient="vertical", command=self.sent_canvas.yview)
        sb2.grid(row=0, column=1, sticky="ns")
        self.sent_canvas.configure(yscrollcommand=sb2.set)

        # ---------- 右：积木 + 微调 + 合成 + 试听 + 日志
        right = tk.Frame(p, bg=BG)
        right.grid(row=0, column=1, rowspan=2, sticky="nsew", pady=(6, 0))
        right.columnconfigure(0, weight=1)
        right.rowconfigure(2, weight=1)

        blk = self._card(right)
        blk.pack(fill="x")
        blk.columnconfigure(0, weight=1)
        bh = tk.Frame(blk, bg=CARD)
        bh.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 6))
        tk.Label(bh, text="✦ 语气积木", bg=CARD, fg=INK, font=(FONT, 11, "bold")).pack(side="left")
        tk.Label(bh, text="拖到左侧句子，或点选后轻点句子", bg=CARD, fg=MUTED,
                 font=(FONT, 8)).pack(side="left", padx=8)
        fr = tk.Frame(bh, bg=CARD)
        fr.pack(side="right")
        tk.Label(fr, text="力度", bg=CARD, fg=MUTED, font=(FONT, 9)).pack(side="left", padx=(0, 4))
        self.force_btns = {}
        for name, val in FORCES:
            lb = tk.Label(fr, text=name, bg=ACCENT_SOFT, fg=INK, font=(FONT, 8),
                          padx=8, pady=2, cursor="hand2")
            lb.pack(side="left", padx=2)
            lb.bind("<Button-1>", lambda e, v=val, n=name: self.set_force(v, n))
            self.force_btns[name] = lb
        self.set_force(1.0, "标准")

        grid = tk.Frame(blk, bg=CARD)
        grid.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 8))
        for c in range(8):
            grid.columnconfigure(c, weight=1, uniform="b")
        self.blocks = {}
        for i, (pid, prof) in enumerate(tones.PROFILES.items()):
            bg, fg, bdr = BLOCK_COLORS.get(pid, CHIP_NONE)
            b = tk.Label(grid, text=prof["label"], bg=bg, fg=fg, font=(FONT, 9, "bold"),
                         padx=4, pady=7, cursor="hand2",
                         highlightthickness=1, highlightbackground=bdr)
            b.grid(row=i // 8, column=i % 8, sticky="ew", padx=3, pady=3)
            b.bind("<ButtonPress-1>", lambda e, p_=pid, w=b, t=prof["label"]: self._drag_begin(e, p_, t))
            b.bind("<Enter>", lambda e, p_=pid, w=b: self._block_hover(w, p_, True))
            b.bind("<Leave>", lambda e, p_=pid, w=b: self._block_hover(w, p_, False))
            self.blocks[pid] = b

        tk.Frame(blk, bg="#F6E6EE", height=1).grid(row=2, column=0, sticky="ew", padx=14, pady=(2, 6))

        sl_head = tk.Frame(blk, bg=CARD)
        sl_head.grid(row=3, column=0, sticky="ew", padx=14, pady=(0, 2))
        tk.Label(sl_head, text="全局微调", bg=CARD, fg=MUTED, font=(FONT, 8, "bold")).pack(side="left")
        reset_lb = tk.Label(sl_head, text="↺ 重置默认", bg=CARD, fg=ACCENT_DK,
                            font=(FONT, 8), cursor="hand2")
        reset_lb.pack(side="right")
        reset_lb.bind("<Button-1>", lambda e: self.reset_sliders())

        self.sliders = {}
        self._slider_fmts = {}
        sl = tk.Frame(blk, bg=CARD)
        sl.grid(row=4, column=0, sticky="ew", padx=14, pady=(0, 10))
        for c in range(4):
            sl.columnconfigure(c, weight=1, uniform="s")
        for i, (key, label, lo, hi, default_val, fmt) in enumerate((
                ("speed", "语速", 0.70, 1.40, 1.0, lambda v: "×%.2f" % v),
                ("pause_scale", "停顿", 0.30, 2.00, 1.0, lambda v: "×%.2f" % v),
                ("gain_db", "音量(dB)", -15.0, 8.0, 0.0, lambda v: "%+.0f" % v),
                ("temp_bias", "起伏", -0.30, 0.30, 0.0, lambda v: "%+.2f" % v))):
            cell = tk.Frame(sl, bg=CARD)
            cell.grid(row=0, column=i, sticky="ew", padx=(0, 10 if i < 3 else 0))
            head2 = tk.Frame(cell, bg=CARD)
            head2.pack(fill="x")
            tk.Label(head2, text=label, bg=CARD, fg=MUTED, font=(FONT, 8)).pack(side="left")
            val = tk.Label(head2, text="", bg=CARD, fg=ACCENT_DK, font=(FONT, 8, "bold"))
            val.pack(side="right")
            s2 = ttk.Scale(cell, from_=lo, to=hi, value=default_val,
                           command=lambda v, f=fmt, lb=val: lb.configure(text=f(float(v))))
            s2.pack(fill="x")
            self.sliders[key] = s2
            self._slider_labels[key] = val
            self._slider_fmts[key] = (default_val, fmt)
            val.configure(text=fmt(s2.get()))

        # ---------- 右中：合成与试听
        run = self._card(right)
        run.pack(fill="x", pady=10)
        run.columnconfigure(0, weight=1)
        rh = tk.Frame(run, bg=CARD)
        rh.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 4))
        tk.Label(rh, text="✦ 合成与试听", bg=CARD, fg=INK, font=(FONT, 11, "bold")).pack(side="left")
        tk.Label(rh, text="Ctrl + Enter 快捷开始", bg=CARD, fg=MUTED, font=(FONT, 8)).pack(side="right")

        self.prog = ttk.Progressbar(run, style="Pink.Horizontal.TProgressbar",
                                    mode="determinate", maximum=100)
        self.prog.grid(row=1, column=0, sticky="ew", padx=14, pady=(2, 0))
        self.prog_text = tk.Label(run, text="♪ 等待开始合成…", bg=CARD, fg=MUTED, font=(FONT, 9),
                                  anchor="w")
        self.prog_text.grid(row=2, column=0, sticky="ew", padx=14, pady=(4, 6))

        act = tk.Frame(run, bg=CARD)
        act.grid(row=3, column=0, sticky="ew", padx=14, pady=(0, 8))
        self.btn_synth = btn(act, "✦ 合成全部", self.synth_all, accent=True)
        self.btn_synth.pack(side="left")
        self.btn_pause = btn(act, "暂停", self.toggle_pause)
        self.btn_pause.pack(side="left", padx=6)
        self.btn_stop = btn(act, "取消", self.cancel_job)
        self.btn_stop.pack(side="left")
        self.btn_pause.state(["disabled"])
        self.btn_stop.state(["disabled"])

        # 专属试听胶囊条
        pl = tk.Frame(run, bg=CARD_SOFT, highlightthickness=1, highlightbackground=BORDER)
        pl.grid(row=4, column=0, sticky="ew", padx=14, pady=(2, 8))
        self.play_btn = tk.Button(pl, text="▶", command=self.toggle_play,
                                  font=("Segoe UI Symbol", 13), bg=ACCENT, fg="white",
                                  activebackground=ACCENT_DK, activeforeground="white",
                                  disabledforeground="#FFF4F8",
                                  relief="flat", bd=0, width=3, height=1,
                                  cursor="hand2", state="disabled")
        self.play_btn.pack(side="left", padx=(10, 10), pady=8)

        info = tk.Frame(pl, bg=CARD_SOFT)
        info.pack(side="left", fill="x", expand=True, padx=(0, 12), pady=6)
        top_row = tk.Frame(info, bg=CARD_SOFT)
        top_row.pack(fill="x")
        self.play_name = tk.Label(top_row, text="还没有音频，先合成一段试试吧 ♪",
                                  bg=CARD_SOFT, fg=INK, font=(FONT, 9, "bold"), anchor="w")
        self.play_name.pack(side="left", fill="x", expand=True)
        self.play_time = tk.Label(top_row, text="00:00 / 00:00", bg=CARD_SOFT,
                                  fg=ACCENT_DK, font=("Consolas", 9))
        self.play_time.pack(side="right")
        self.play_prog = ttk.Progressbar(info, style="Play.Horizontal.TProgressbar",
                                         mode="determinate", maximum=100)
        self.play_prog.pack(fill="x", pady=(4, 0))

        ap = tk.Frame(run, bg=CARD)
        ap.grid(row=5, column=0, sticky="ew", padx=14, pady=(0, 10))
        tk.Checkbutton(ap, text="连播下一段", variable=self.autoplay, bg=CARD, fg=INK,
                       activebackground=CARD, font=(FONT, 9), selectcolor=CARD).pack(side="left")
        btn(ap, "保存全部", self.save_all, soft=True).pack(side="right")
        btn(ap, "保存这段", self.save_selected).pack(side="right", padx=6)

        # ---------- 右下：运行手记
        lg = self._card(right)
        lg.pack(fill="both", expand=True)
        lgh = tk.Frame(lg, bg=CARD)
        lgh.pack(fill="x", padx=14, pady=(10, 4))
        tk.Label(lgh, text="✦ 运行手记", bg=CARD, fg=INK, font=(FONT, 11, "bold")).pack(side="left")
        clr_lb = tk.Label(lgh, text="清空", bg=CARD, fg=MUTED, font=(FONT, 8), cursor="hand2")
        clr_lb.pack(side="right")
        clr_lb.bind("<Button-1>", lambda e: self._clear_log())
        self.log_box = tk.Text(lg, height=6, bg=CARD_SOFT, fg="#6F5B68", relief="flat",
                               font=("Consolas", 9), padx=10, pady=8, wrap="word")
        self.log_box.pack(fill="both", expand=True, padx=12, pady=(0, 10))
        self.log_box.configure(state="disabled")

    def _build_keep(self):
        p = self.tab_keep
        p.rowconfigure(1, weight=1)
        p.columnconfigure(0, weight=1)
        card = self._card(p)
        card.grid(row=0, column=0, rowspan=2, sticky="nsew", pady=(6, 0))
        card.rowconfigure(1, weight=1)
        card.columnconfigure(0, weight=1)

        bar = tk.Frame(card, bg=CARD)
        bar.grid(row=0, column=0, columnspan=2, sticky="ew", padx=14, pady=(12, 8))
        tk.Label(bar, text="♪ 已保留的语音", bg=CARD, fg=INK,
                 font=(FONT, 11, "bold")).pack(side="left", padx=(0, 16))
        btn(bar, "刷新", self.refresh_kept).pack(side="left")
        btn(bar, "试听选中", self.play_kept, accent=True).pack(side="left", padx=8)
        btn(bar, "删除选中", self.delete_kept).pack(side="left")
        btn(bar, "打开保留文件夹", self.open_kept, soft=True).pack(side="right")

        cols = ("no", "title", "dur", "tones", "text")
        self.ktree = ttk.Treeview(card, columns=cols, show="headings", selectmode="browse")
        for c, t, w, a in (("no", "序", 50, "center"), ("title", "文件", 280, "w"),
                           ("dur", "时长", 72, "e"), ("tones", "语气", 150, "w"),
                           ("text", "台词", 620, "w")):
            self.ktree.heading(c, text=t)
            self.ktree.column(c, width=w, anchor=a, stretch=(c == "text"))
        self.ktree.grid(row=1, column=0, sticky="nsew", padx=(14, 2), pady=(0, 12))
        self.ktree.bind("<Double-1>", lambda e: self.play_kept())
        self.ktree.tag_configure("odd", background="#FFF9FC")
        sb = ttk.Scrollbar(card, orient="vertical", command=self.ktree.yview)
        sb.grid(row=1, column=1, sticky="ns", padx=(0, 10), pady=(0, 12))
        self.ktree.configure(yscrollcommand=sb.set)

    def _build_set(self):
        p = self.tab_set
        card = self._card(p)
        card.pack(fill="x", pady=(6, 0))
        self._entries = {}

        if self.cfg_error:
            err_box = tk.Frame(card, bg="#FFF0F3", highlightthickness=1, highlightbackground="#F3B2C0")
            err_box.pack(fill="x", padx=16, pady=(12, 0))
            tk.Label(err_box, text="⚠ " + self.cfg_error, bg="#FFF0F3", fg=ERR_RED,
                     font=(FONT, 9), justify="left", anchor="w").pack(fill="x", padx=12, pady=8)

        def field(label, key, browse=None):
            row = tk.Frame(card, bg=CARD)
            row.pack(fill="x", padx=16, pady=5)
            tk.Label(row, text=label, bg=CARD, fg=INK, width=12, anchor="w",
                     font=(FONT, 9)).pack(side="left")
            v = tk.StringVar(value=str(self.cfg.get(key, "")))
            ttk.Entry(row, textvariable=v, width=76).pack(side="left", fill="x", expand=True)
            if browse:
                btn(row, "浏览…", lambda k=key, mode=browse: self._browse_path(k, mode)).pack(
                    side="left", padx=(6, 0))
            self._entries[key] = v

        tk.Label(card, text="✦ 模型与路径设定", bg=CARD, fg=INK, font=(FONT, 11, "bold")).pack(
            anchor="w", padx=16, pady=(14, 6))
        epo = tk.Frame(card, bg=CARD)
        epo.pack(fill="x", padx=16, pady=(0, 8))
        tk.Label(epo, text="模型轮次", bg=CARD, fg=INK, width=12, anchor="w",
                 font=(FONT, 9)).pack(side="left")
        self.epoch = tk.StringVar(value=self._epoch_of(self.cfg["sovits_weights"]))
        ttk.Combobox(epo, textvariable=self.epoch, width=7, state="readonly",
                     values=["e1", "e2", "e3", "e4", "e5", "e6", "e7", "e8"]).pack(side="left")
        tk.Label(epo, text="切换轮次并保存后，将按命名约定更新权重路径", bg=CARD, fg=MUTED,
                 font=(FONT, 8)).pack(side="left", padx=10)

        field("GSV 目录", "gsv_dir", browse="dir")
        field("GPT 权重", "gpt_weights", browse="ckpt")
        field("SoVITS 权重", "sovits_weights", browse="pth")
        field("参考音频", "ref_audio", browse="audio")
        field("参考文本", "prompt_text")

        opt_row = tk.Frame(card, bg=CARD)
        opt_row.pack(fill="x", padx=16, pady=(6, 2))
        tk.Checkbutton(
            opt_row,
            text="退出试音台时自动关闭由本程序拉起的 GSV 后端服务（释放显存）",
            variable=self.stop_on_exit, bg=CARD, fg=INK,
            activebackground=CARD, font=(FONT, 9), selectcolor=CARD,
        ).pack(side="left")

        r2 = tk.Frame(card, bg=CARD)
        r2.pack(fill="x", padx=16, pady=(10, 14))
        btn(r2, "✦ 保存设置", self.save_settings, accent=True).pack(side="left")
        btn(r2, "重载模型", self.reload_model, soft=True).pack(side="left", padx=8)
        btn(r2, "重新拉起 GSV", self.restart_server).pack(side="left")
        btn(r2, "清空临时缓存", self.clear_cache).pack(side="left", padx=8)
        btn(r2, "打开参考说明", self.open_docs).pack(side="right")

        legend = self._card(p)
        legend.pack(fill="both", expand=True, pady=(10, 0))
        tk.Label(legend, text="✦ 可用语气词表", bg=CARD, fg=INK, font=(FONT, 11, "bold")).pack(
            anchor="w", padx=16, pady=(12, 4))
        txt = tk.Text(legend, bg=CARD_SOFT, fg=INK, relief="flat", font=(FONT, 9),
                      padx=14, pady=10, wrap="word", height=10)
        txt.pack(fill="both", expand=True, padx=14, pady=(0, 12))
        for pid, g in tones.legend().items():
            txt.insert("end", "【%s】 " % g["label"], ("h",))
            txt.insert("end", "、".join(sorted(g["words"])) + "\n\n")
        txt.tag_configure("h", foreground=ACCENT_DK, font=(FONT, 9, "bold"))
        txt.configure(state="disabled")

    def _browse_path(self, key, mode):
        cur = self._entries[key].get().strip()
        initdir = os.path.dirname(cur) if cur and os.path.exists(os.path.dirname(cur)) else None
        if mode == "dir":
            chosen = filedialog.askdirectory(title="选择 GPT-SoVITS 根目录", initialdir=initdir)
        elif mode == "ckpt":
            chosen = filedialog.askopenfilename(
                title="选择 GPT 权重 (.ckpt)", initialdir=initdir,
                filetypes=[("GPT 权重", "*.ckpt"), ("全部文件", "*.*")])
        elif mode == "pth":
            chosen = filedialog.askopenfilename(
                title="选择 SoVITS 权重 (.pth)", initialdir=initdir,
                filetypes=[("SoVITS 权重", "*.pth"), ("全部文件", "*.*")])
        else:
            chosen = filedialog.askopenfilename(
                title="选择参考音频", initialdir=initdir,
                filetypes=[("音频文件", "*.wav *.mp3 *.flac *.ogg"), ("全部文件", "*.*")])
        if chosen:
            self._entries[key].set(os.path.normpath(chosen))

    # ------------------------------------------------------------ utils
    def _bind_sent_wheel(self, event=None):
        self.sent_canvas.bind_all("<MouseWheel>", self._on_sent_wheel)

    def _unbind_sent_wheel(self, event=None):
        self.sent_canvas.unbind_all("<MouseWheel>")

    def _on_sent_wheel(self, event):
        if event.delta:
            self.sent_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _clear_log(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def reset_sliders(self):
        for key, (default_val, fmt) in self._slider_fmts.items():
            self.sliders[key].set(default_val)
            self._slider_labels[key].configure(text=fmt(default_val))
        self.log("全局微调参数已重置为默认值")

    def log(self, msg):
        line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
        self.log_box.configure(state="normal")
        self.log_box.insert("end", line + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")
        try:
            with open(os.path.join(engine.ROOT, "app.log"), "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

    def opts(self):
        return {
            "speed": float(self.sliders["speed"].get()),
            "pause_scale": float(self.sliders["pause_scale"].get()),
            "gain_db": float(self.sliders["gain_db"].get()),
            "temp_bias": float(self.sliders["temp_bias"].get()),
        }

    def set_status(self, text, ok=None):
        self.status.configure(text=text)
        self.dot.configure(fg=OK_GREEN if ok is True else (ERR_RED if ok is False else GOLD))

    def fmt(self, s):
        s = max(0, int(round(s)))
        return "%02d:%02d" % (s // 60, s % 60)

    def _epoch_of(self, path):
        m = re.search(r"_e(\d)", os.path.basename(path) or "")
        return "e%s" % m.group(1) if m else "e6"

    # ------------------------------------------------------------ 文本与计划
    def set_text(self, t):
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", t)
        self.rebuild()

    def _on_modified(self, event=None):
        if not self._watch:
            self.txt.edit_modified(False)
            return
        if self.txt.edit_modified():
            self.txt.edit_modified(False)
            if self._rebuild_job:
                self.root.after_cancel(self._rebuild_job)
            self._rebuild_job = self.root.after(1200, self.rebuild)

    def load_file(self):
        path = filedialog.askopenfilename(
            title="载入台词", filetypes=[("文本", "*.md *.markdown *.txt"),
                                     ("全部", "*.*")])
        if not path:
            return
        raw = None
        for enc in ("utf-8-sig", "utf-8", "gbk", "utf-16"):
            try:
                with open(path, "r", encoding=enc) as f:
                    raw = f.read()
                break
            except Exception:
                continue
        if raw is None:
            messagebox.showerror("读不了", "这个文件的编码认不出来。")
            return
        self.set_text(raw)
        self.log("载入 %s（%d 字）" % (os.path.basename(path), len(raw)))
        self.set_status("已载入 %s" % os.path.basename(path), True)

    def open_editor(self):
        win = tk.Toplevel(self.root)
        win.title("✦ 全屏编辑 · 台词本")
        win.geometry("1100x800")
        win.configure(bg=BG)
        if os.path.exists(ICON_PATH):
            try:
                win.iconbitmap(ICON_PATH)
            except Exception:
                pass
        t = tk.Text(win, wrap="word", font=(FONT, 12), bg=CARD_SOFT, fg=INK,
                    padx=18, pady=16, insertbackground=ACCENT,
                    selectbackground="#FBD6E8", relief="flat", undo=True)
        t.pack(fill="both", expand=True, padx=16, pady=(14, 10))
        t.insert("1.0", self.txt.get("1.0", "end").rstrip("\n"))

        def done():
            self.txt.delete("1.0", "end")
            self.txt.insert("1.0", t.get("1.0", "end").rstrip("\n"))
            win.destroy()
            self.rebuild()

        bar = tk.Frame(win, bg=BG)
        bar.pack(fill="x", padx=16, pady=(0, 14))
        btn(bar, "✦ 写回并解析", done, accent=True).pack(side="right")
        btn(bar, "取消", win.destroy).pack(side="right", padx=8)
        t.focus_set()

    def open_docs(self):
        os.makedirs(DOC_DIR, exist_ok=True)
        subprocess.Popen(["explorer", DOC_DIR])

    def rebuild(self):
        if self.busy:
            return
        source = self.txt.get("1.0", "end").strip()
        tone = None if self.default_tone.get() in ("", "中性") else self.default_tone.get()
        plan = tp.build_plan(source, self.opts(), tone, self.overrides)
        self.plan = plan
        est = tp.estimate_plan(plan)
        self.plan_info.configure(
            text="%d 段 · %d 句 · %d 片 · 预计 %s 音频" % (
                len(plan["paragraphs"]), plan["sentences"], plan["chunks"],
                self.fmt(est["audio_seconds"])))
        self.src_info.configure(text="%d 字" % len(source))
        self._fill_tree()
        if plan["paragraphs"]:
            first = self.tree.get_children()
            if first and not self.tree.selection():
                self.tree.selection_set(first[0])
            if self.tree.selection():
                self._on_pick_para()

    def _fill_tree(self):
        sel = self.selected_para
        for i in self.tree.get_children():
            self.tree.delete(i)
        self.para_rows = {}
        if not self.plan:
            return
        for n, para in enumerate(self.plan["paragraphs"]):
            tags = ("odd",) if n % 2 else ()
            iid = self.tree.insert("", "end", values=(
                n + 1, para["title"], len(para["sentences"]),
                "、".join(sorted({(c["spec"] or {}).get("label") or "中性"
                                  for c in para["chunks"]})),
                "", "待合成"), tags=tags)
            self.para_rows[iid] = n
        if sel is not None:
            for iid, n in self.para_rows.items():
                if n == sel:
                    self.tree.selection_set(iid)
                    break

    def _on_pick_para(self, event=None):
        sel = self.tree.selection()
        if not sel or not self.plan:
            return
        n = self.para_rows.get(sel[0])
        if n is None:
            return
        self.selected_para = n
        self._render_sentences(n)

    def _render_sentences(self, n):
        para = self.plan["paragraphs"][n]
        for w in self.sent_inner.winfo_children():
            w.destroy()
        self.sent_rows = []
        for i, s in enumerate(para["sentences"]):
            row_bg = CARD if i % 2 == 0 else "#FFFBFD"
            frame = tk.Frame(self.sent_inner, bg=row_bg, pady=3)
            frame.pack(fill="x", pady=1)
            spec = s["spec"]
            hold = tk.Frame(frame, bg=row_bg)
            hold.pack(side="right", padx=(6, 8))
            if spec:
                bg, fg, bdr = BLOCK_COLORS.get(spec.get("pid"), CHIP_NONE)
                label = spec.get("label") or spec.get("word")
            else:
                bg, fg, bdr = CHIP_NONE
                label = "中性"
            chip = tk.Label(hold, text=label, bg=bg, fg=fg, font=(FONT, 8, "bold"),
                            padx=9, pady=2, cursor="hand2",
                            highlightthickness=1, highlightbackground=bdr)
            chip.pack(side="left")
            chip.bind("<Button-1>", lambda e, g=s["index"]: self.clear_override(g))
            x_lb = tk.Label(hold, text="×", bg=row_bg, fg=MUTED, font=(FONT, 9),
                            cursor="hand2")
            x_lb.pack(side="left", padx=(4, 0))
            x_lb.bind("<Button-1>", lambda e, g=s["index"]: self.clear_override(g))

            idx = tk.Label(frame, text="%02d" % (i + 1), bg=row_bg, fg=MUTED,
                           font=("Consolas", 8), width=3, anchor="n")
            idx.pack(side="left", padx=(4, 2))
            t = s["text"]
            txt = tk.Label(frame, text=t if len(t) <= 42 else t[:41] + "…", bg=row_bg,
                           fg=INK, font=(FONT, 9), anchor="w", justify="left")
            txt.pack(side="left", fill="x", expand=True)
            self.sent_rows.append((frame, s["index"], row_bg))
            for w in (frame, idx, txt):
                w.bind("<Button-1>", lambda e, g=s["index"]: self._arm_apply(g))
        self.sent_info.configure(text="第 %d 段 · %d 句" % (n + 1, len(para["sentences"])))

    def clear_override(self, sidx):
        if sidx in self.overrides:
            self.overrides.pop(sidx)
            self.rebuild()
            self.log("清掉第 %d 句的语气覆盖" % (sidx + 1))

    def _arm_apply(self, sidx):
        if self.armed:
            self.apply_tone(sidx)

    def apply_tone(self, sidx):
        spec = dict(self.armed)
        spec["k"] = self.force
        self.overrides[sidx] = spec
        self.rebuild()
        self.log("第 %d 句 → %s（力度 %s）" % (sidx + 1, spec["word"], self.force))

    # ------------------------------------------------------------ 拖拽
    def set_force(self, val, name):
        self.force = val
        for n, b in self.force_btns.items():
            on = (n == name)
            b.configure(bg=ACCENT if on else ACCENT_SOFT, fg="white" if on else INK,
                        font=(FONT, 8, "bold" if on else "normal"))

    def _shade(self, hexcolor, delta):
        r, g, b = _hex_to_rgb(hexcolor)
        f = lambda v: max(0, min(255, v + delta))
        return "#%02X%02X%02X" % (f(r), f(g), f(b))

    def _block_hover(self, widget, pid, on):
        if self._drag:
            return
        bg, fg, bdr = BLOCK_COLORS.get(pid, CHIP_NONE)
        armed = self.armed and self.armed.get("pid") == pid
        widget.configure(
            bg=self._shade(bg, -8) if on else bg,
            highlightbackground=ACCENT if armed else (fg if on else bdr),
            highlightthickness=2 if armed else 1,
        )

    def _arm_visual(self, pid):
        for p_, w in self.blocks.items():
            bg, fg, bdr = BLOCK_COLORS.get(p_, CHIP_NONE)
            on = (self.armed and self.armed.get("pid") == p_)
            w.configure(bg=bg, highlightbackground=ACCENT if on else bdr,
                        highlightthickness=2 if on else 1)

    def disarm(self, event=None):
        self.armed = None
        self._arm_visual(None)

    def _drag_begin(self, event, pid, label):
        self.armed = {"word": label, "k": self.force, "pid": pid}
        self._arm_visual(pid)
        self._drag = {"pid": pid, "label": label, "x0": event.x_root, "y0": event.y_root,
                      "ghost": None, "moved": False}

    def _drag_motion(self, event):
        d = self._drag
        if not d:
            return
        if not d["moved"]:
            if abs(event.x_root - d["x0"]) < 5 and abs(event.y_root - d["y0"]) < 5:
                return
            d["moved"] = True
            bg, fg, bdr = BLOCK_COLORS.get(d["pid"], CHIP_NONE)
            g = tk.Toplevel(self.root)
            g.overrideredirect(True)
            g.attributes("-topmost", True)
            tk.Label(g, text="✦ " + d["label"], bg=bg, fg=fg, font=(FONT, 10, "bold"),
                     padx=14, pady=6, highlightthickness=2, highlightbackground=ACCENT).pack()
            d["ghost"] = g
        d["ghost"].geometry("+%d+%d" % (event.x_root - 42, event.y_root - 18))
        self._highlight_row(self._row_at(event.x_root, event.y_root))

    def _drag_end(self, event):
        d = self._drag
        if not d:
            return
        if d["ghost"]:
            d["ghost"].destroy()
        row = self._row_at(event.x_root, event.y_root)
        self._highlight_row(None)
        self._drag = None
        if row is not None and d["moved"]:
            self.apply_tone(row)

    def _row_at(self, x, y):
        for frame, sidx, _ in getattr(self, "sent_rows", []):
            if not frame.winfo_exists():
                continue
            rx, ry = frame.winfo_rootx(), frame.winfo_rooty()
            if rx <= x <= rx + frame.winfo_width() and ry <= y <= ry + frame.winfo_height():
                return sidx
        return None

    def _highlight_row(self, sidx):
        if sidx == self._hover_row:
            return
        for target, use_hi in ((self._hover_row, False), (sidx, True)):
            if target is None:
                continue
            for frame, s, orig_bg in getattr(self, "sent_rows", []):
                if s == target and frame.winfo_exists():
                    color = ACCENT_SOFT if use_hi else orig_bg
                    frame.configure(bg=color)
                    for w in frame.winfo_children():
                        if isinstance(w, tk.Frame):
                            w.configure(bg=color)
                            for sub in w.winfo_children():
                                if sub.cget("text") == "×":
                                    sub.configure(bg=color)
                        else:
                            try:
                                w.configure(bg=color)
                            except Exception:
                                pass
        self._hover_row = sidx

    # ------------------------------------------------------------ 合成
    def synth_all(self):
        if self.busy or not self.plan:
            return
        if not self.plan["paragraphs"]:
            messagebox.showinfo("等一下", "还没有能念的内容呀。")
            return
        self.busy = True
        self.stop_flag.clear()
        self.pause_flag.clear()
        self.prog["value"] = 0
        self.prog_text.configure(text="✦ 准备就绪，正在呼叫爱莉希雅…")
        self.btn_synth.state(["disabled"])
        self.btn_pause.state(["!disabled"])
        self.btn_stop.state(["!disabled"])
        self.btn_pause.configure(text="暂停")
        self.set_status("合成中…", None)
        self.select_tab("make")
        plan = self.plan
        opts = self.opts()
        # 仅清段落成品，保留分片缓存以支持断点续跑与局部调参复用
        engine.clear_para_outputs()
        self.result = None

        def work():
            try:
                res = engine.run_plan(
                    plan, opts,
                    lambda m: self.q.put(("log", m)),
                    lambda d: self.q.put(("prog", d)),
                    should_stop=self.stop_flag.is_set,
                    should_pause=self.pause_flag.is_set,
                )
                self.q.put(("done", res))
            except engine.Stopped:
                self.q.put(("stopped", None))
            except Exception:
                self.q.put(("fail", traceback.format_exc()))

        self.job_thread = threading.Thread(target=work, daemon=True)
        self.job_thread.start()

    def toggle_pause(self):
        if not self.busy:
            return
        if self.pause_flag.is_set():
            self.pause_flag.clear()
            self.btn_pause.configure(text="暂停")
            self.set_status("合成中…", None)
            self.log("继续合成")
        else:
            self.pause_flag.set()
            self.btn_pause.configure(text="继续")
            self.set_status("已暂停", None)
            self.prog_text.configure(text="已暂停（当前片完成后挂起，点「继续」接着来）")
            self.log("已暂停（当前片完成后暂停）")

    def cancel_job(self):
        if not self.busy:
            return
        self.pause_flag.clear()
        self.stop_flag.set()
        self.log("已请求取消")
        self.prog_text.configure(text="正在停止…")

    def _pump(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self.log(payload)
                elif kind == "prog":
                    self._on_prog(payload)
                elif kind == "done":
                    self._on_done(payload)
                elif kind == "stopped":
                    self._on_stopped()
                elif kind == "fail":
                    self._on_fail(payload)
                elif kind == "status":
                    self.set_status(*payload)
        except queue.Empty:
            pass
        self.root.after(120, self._pump)

    def _on_prog(self, d):
        if d.get("para_done"):
            self._mark_para_done(d["para_index"], d["duration"])
            return
        pct = 100.0 * d["done"] / max(1, d["total"])
        self.prog["value"] = pct
        self._mark_para_state(d["para_no"] - 1, "合成中…", "busy")
        self.prog_text.configure(
            text="%d/%d 片 · 第 %d 段「%s」· %s · 已用 %s · 剩余约 %s" % (
                d["done"], d["total"], d["para_no"], d["para"][:10], d["label"],
                self.fmt(d["elapsed"]), self.fmt(d["eta"])))

    def _mark_para_done(self, para_index, duration):
        for iid, idx in self.para_rows.items():
            if idx == para_index:
                vals = list(self.tree.item(iid, "values"))
                vals[4] = "%.1fs" % duration
                vals[5] = "完成 ✓"
                self.tree.item(iid, values=vals, tags=("done",))
                break

    def _mark_para_state(self, para_index, text, tag=""):
        for iid, idx in self.para_rows.items():
            if idx == para_index and self.tree.item(iid, "values")[5] != text:
                vals = list(self.tree.item(iid, "values"))
                vals[5] = text
                self.tree.item(iid, values=vals, tags=(tag,) if tag else ())
                break

    def _on_done(self, res):
        self.busy = False
        self.pause_flag.clear()
        self.result = res
        self.btn_synth.state(["!disabled"])
        self.btn_pause.state(["disabled"])
        self.btn_stop.state(["disabled"])
        self.btn_pause.configure(text="暂停")
        self.prog["value"] = 100
        reused = res.get("reused_chunks", 0)
        extra = "（复用 %d 片）" % reused if reused else ""
        self.prog_text.configure(text="♪ 完成啦：%d 段 · %s · 用时 %.0f 秒%s" % (
            len(res["paragraphs"]), self.fmt(res["total_seconds"]), res["wall_seconds"], extra))
        self.set_status("合成完成 ♪", True)
        self._refresh_tree_from_result(res)
        if res["paragraphs"]:
            self._play_para(0)

    def _refresh_tree_from_result(self, res):
        for para in res["paragraphs"]:
            for iid, idx in self.para_rows.items():
                if idx == para["index"]:
                    vals = list(self.tree.item(iid, "values"))
                    vals[4] = "%ss" % para["duration"]
                    vals[5] = "完成 ✓"
                    self.tree.item(iid, values=vals, tags=("done",))
                    break
        self.plan_status = res

    def _on_stopped(self):
        self.busy = False
        self.pause_flag.clear()
        self.btn_synth.state(["!disabled"])
        self.btn_pause.state(["disabled"])
        self.btn_stop.state(["disabled"])
        self.btn_pause.configure(text="暂停")
        self.prog_text.configure(text="已取消，已完成的片会保留在临时缓存，再点合成可接着做")
        self.set_status("已取消", None)

    def _on_fail(self, tb):
        self.busy = False
        self.pause_flag.clear()
        self.btn_synth.state(["!disabled"])
        self.btn_pause.state(["disabled"])
        self.btn_stop.state(["disabled"])
        self.btn_pause.configure(text="暂停")
        self.set_status("合成失败", False)
        self.prog_text.configure(text="出错了，请查看下方运行手记")
        last_line = tb.strip().splitlines()[-1] if tb.strip() else "未知错误"
        self.log("出错：" + last_line)
        messagebox.showerror("合成失败", tb[-1500:])

    # ------------------------------------------------------------ 播放
    def _path_of(self, n):
        if not self.result:
            return None
        for p in self.result["paragraphs"]:
            if p["index"] == n:
                return p["path"]
        return None

    def play_selected(self):
        sel = self.tree.selection()
        if not sel:
            return
        n = self.para_rows.get(sel[0])
        if n is not None:
            self._play_para(n)

    def _play_para(self, n):
        path = self._path_of(n)
        if not path or not os.path.exists(path):
            messagebox.showinfo("还没有", "这一段还没合成呢。")
            return
        self.selected_para = n
        self.play_path(path)
        for p in self.result["paragraphs"]:
            if p["index"] == n:
                self.play_name.configure(text="♪ 第 %d 段 · %s（%.1f 秒）" % (
                    n + 1, p["title"], p["duration"]))
                break

    def play_path(self, path):
        if not winsound:
            return
        self.stop_play()
        self.playing = path
        try:
            with wave.open(path, "rb") as w:
                self.play_dur = w.getnframes() / float(w.getframerate())
        except Exception:
            self.play_dur = 0
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
        self.play_start = time.time()
        self.play_prog["value"] = 0
        self.play_btn.configure(text="■", state="normal", command=self.stop_play)
        self._tick()

    def stop_play(self):
        if winsound:
            try:
                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:
                pass
        self.play_btn.configure(text="▶", command=self.toggle_play)
        if self._tick_job:
            self.root.after_cancel(self._tick_job)
            self._tick_job = None
        self.play_prog["value"] = 0
        self.play_time.configure(text="00:00 / %s" % self.fmt(self.play_dur))

    def _tick(self):
        el = time.time() - self.play_start
        if self.play_dur and el >= self.play_dur:
            self.play_time.configure(text="%s / %s" % (self.fmt(self.play_dur), self.fmt(self.play_dur)))
            self.play_prog["value"] = 100
            self.stop_play()
            if self.autoplay.get() and self.selected_para is not None:
                nxt = self.selected_para + 1
                if self._path_of(nxt):
                    self._play_para(nxt)
            return
        self.play_time.configure(text="%s / %s" % (self.fmt(el), self.fmt(self.play_dur)))
        if self.play_dur > 0:
            self.play_prog["value"] = min(100.0, 100.0 * el / self.play_dur)
        self._tick_job = self.root.after(120, self._tick)

    def toggle_play(self):
        if self.playing and os.path.exists(self.playing):
            self.play_path(self.playing)

    # ------------------------------------------------------------ 保存
    def _kept_dir(self, title=None):
        day = time.strftime("%Y-%m-%d")
        d = os.path.join(engine.KEPT, day)
        if title:
            d = os.path.join(d, re.sub(r"[\\/:*?\"<>|]", "_", title)[:40])
        os.makedirs(d, exist_ok=True)
        return d

    def _write_sidecar(self, dst, title, text, duration, tones_, sentences=0, chunks=0):
        side = {
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "title": title, "text": text, "duration": duration,
            "tones": tones_, "sentences": sentences, "chunks": chunks,
        }
        try:
            with open(os.path.splitext(dst)[0] + ".json", "w", encoding="utf-8") as f:
                json.dump(side, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def save_all(self):
        if not self.result:
            messagebox.showinfo("还没有", "先合成一遍呀。")
            return
        title = None
        if self.plan and self.plan["paragraphs"]:
            title = self.plan["paragraphs"][0]["title"]
        out = self._kept_dir(title)
        n = 0
        for p in self.result["paragraphs"]:
            dst = os.path.join(out, p["name"])
            shutil.copyfile(p["path"], dst)
            self._write_sidecar(dst, p["title"], p["text"], p["duration"],
                                p["tones"], p["sentences"], p["chunks"])
            n += 1
        full = os.path.join(out, "全文.wav")
        try:
            engine.merge_paragraphs(self.result["paragraphs"], full)
            self._write_sidecar(full, "%s（全文）" % (title or "全文"),
                                "".join(p["text"] for p in self.result["paragraphs"]),
                                self.result["total_seconds"],
                                sorted({t for p in self.result["paragraphs"] for t in p["tones"]}),
                                self.result["sentences"], 0)
        except Exception as e:
            self.log("全文拼接失败：%s" % e)
        self.log("保存了 %d 段到 %s" % (n, out))
        self.set_status("已保存 %d 段 ♪" % n, True)
        self.refresh_kept()

    def save_selected(self):
        if not self.result:
            return
        sel = self.tree.selection()
        if not sel:
            return
        n = self.para_rows.get(sel[0])
        path = self._path_of(n)
        if not path:
            return
        para = None
        for p in self.result["paragraphs"]:
            if p["index"] == n:
                para = p
                break
        title = para["title"] if para else None
        out = self._kept_dir(title)
        dst = os.path.join(out, os.path.basename(path))
        shutil.copyfile(path, dst)
        if para:
            self._write_sidecar(dst, para["title"], para["text"], para["duration"],
                                para["tones"], para["sentences"], para["chunks"])
        self.log("保存第 %d 段 → %s" % (n + 1, out))
        self.refresh_kept()

    def refresh_kept(self):
        for i in self.ktree.get_children():
            self.ktree.delete(i)
        self._kept = engine.list_saved()
        for n, it in enumerate(self._kept):
            tags = ("odd",) if n % 2 else ()
            self.ktree.insert("", "end", values=(
                n + 1, it["name"], "%ss" % it.get("duration", 0),
                "、".join(it.get("tones", []) or []),
                (it.get("text", "") or "")[:70]), tags=tags)

    def play_kept(self):
        sel = self.ktree.selection()
        if not sel:
            return
        it = self._kept[self.ktree.index(sel[0])]
        self.play_path(os.path.join(engine.ROOT, it["rel"]))
        self.play_name.configure(text="♪ " + it["name"])

    def delete_kept(self):
        sel = self.ktree.selection()
        if not sel:
            return
        it = self._kept[self.ktree.index(sel[0])]
        if not messagebox.askyesno("删除", "删掉 %s？" % it["name"]):
            return
        p = os.path.join(engine.ROOT, it["rel"])
        for f in (p, os.path.splitext(p)[0] + ".json"):
            try:
                os.remove(f)
            except Exception:
                pass
        self.refresh_kept()

    def open_kept(self):
        os.makedirs(engine.KEPT, exist_ok=True)
        subprocess.Popen(["explorer", engine.KEPT])

    # ------------------------------------------------------------ 设置
    def save_settings(self):
        old = engine.load_config()
        cfg = dict(old)
        cfg.update({k: v.get().strip() for k, v in self._entries.items()})
        cfg["stop_server_on_exit"] = bool(self.stop_on_exit.get())
        ep = self.epoch.get()
        n = int(ep[1:])
        if ep != self._epoch_of(old.get("sovits_weights", "")):
            base = engine.gsv_dir(cfg)
            if base:
                cfg["gpt_weights"] = os.path.join(base, "GPT_weights_v2Pro", "elysia-%s.ckpt" % ep)
                cfg["sovits_weights"] = os.path.join(
                    base, "SoVITS_weights_v2Pro", "elysia_e%d_s%d.pth" % (n, n * 50))
                self._entries["gpt_weights"].set(cfg["gpt_weights"])
                self._entries["sovits_weights"].set(cfg["sovits_weights"])
                self.log("轮次切到 %s，路径按命名约定重写" % ep)
            else:
                self.log("没填 gsv_dir，轮次只改选项不改路径")
        engine.save_config(cfg)
        self.cfg = cfg
        engine._loaded["gpt"] = engine._loaded["sovits"] = None
        self.log("设置已保存")
        self.set_status("设置已保存 ✓", True)

    def clear_cache(self):
        if self.busy:
            messagebox.showinfo("合成中", "正在合成，稍后再清缓存吧。")
            return
        n = engine.clear_takes()
        self.log("已手动清空临时缓存（移除 %d 个文件）" % n)
        self.set_status("临时缓存已清空", True)

    def reload_model(self):
        engine._loaded["gpt"] = engine._loaded["sovits"] = None
        self.set_status("重载模型…", None)

        def work():
            try:
                engine.ensure_ready(engine.load_config(), lambda m: self.q.put(("log", m)))
                self.q.put(("status", ("模型已重载 ✓", True)))
            except Exception as ex:
                self.q.put(("log", "重载失败：%s" % ex))
                self.q.put(("status", ("重载失败", False)))
        threading.Thread(target=work, daemon=True).start()

    def restart_server(self):
        if not messagebox.askyesno("重启 GSV", "会结束 9880 上的进程再重新拉起，继续？"):
            return
        self.set_status("重启 GSV 中…", None)

        def work():
            try:
                log_fn = lambda m: self.q.put(("log", m))
                engine.stop_server(log=log_fn, only_owned=False)
                time.sleep(1.5)
                engine.ensure_server(log_fn)
                engine._loaded["gpt"] = engine._loaded["sovits"] = None
                engine.ensure_ready(engine.load_config(), log_fn)
                self.q.put(("status", ("GSV 就绪 · 9880", True)))
            except Exception as ex:
                self.q.put(("log", "重启失败：%s" % ex))
                self.q.put(("status", ("重启失败", False)))
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ 关闭
    def on_close(self):
        if self.busy:
            ans = messagebox.askyesnocancel(
                "还在合成",
                "合成还没结束。\n\n「是」= 最小化到任务栏继续做\n「否」= 停下并退出\n「取消」= 什么都不做")
            if ans is None:
                return
            if ans:
                self.root.iconify()
                self.log("最小化继续合成；合完记得回来看")
                return
            self.pause_flag.clear()
            self.stop_flag.set()
            time.sleep(0.5)
        try:
            self.stop_play()
        except Exception:
            pass
        try:
            if self.stop_on_exit.get() and engine.server_owned():
                engine.stop_server(log=self.log, only_owned=True)
        except Exception:
            pass
        try:
            n = engine.clear_takes()
            if n:
                self.log("关窗，清掉临时文件 %d 个" % n)
        except Exception:
            pass
        self.root.destroy()


def main():
    root = tk.Tk()
    app = App(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.bind_all("<B1-Motion>", app._drag_motion)
    root.bind_all("<ButtonRelease-1>", app._drag_end)
    root.bind("<Escape>", app.disarm)

    def ping():
        def work():
            ok = engine.port_open()
            if not app.busy:
                app.q.put(("status", ("GSV 就绪 · 9880" if ok else "GSV 未启动", ok)))
        threading.Thread(target=work, daemon=True).start()
        root.after(5000, ping)

    ping()
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        crash = os.path.join(engine.ROOT, "app-crash.log")
        with open(crash, "a", encoding="utf-8") as f:
            f.write("\n===== %s =====\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
            f.write(traceback.format_exc())
        raise
