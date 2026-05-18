"""
PlantCam  —  SQ11 / General UVC Timelapse Recorder
====================================================
Captures timelapse video from any UVC USB camera (SQ11, etc.)
Includes a Build Video module to compile saved frames into video.

Dependencies:
    pip install opencv-python pillow numpy

Optional (FFmpeg fallback):
    ffmpeg.exe on PATH or in the same folder as this script.

Usage:
    python plantcam.py
"""

import os, sys, time, json, queue, threading, datetime, shutil, subprocess, re
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import cv2
import numpy as np
from PIL import Image, ImageTk

# Silence OpenCV's verbose plugin log (ObSensor, etc.)
os.environ.setdefault("OPENCV_LOG_LEVEL", "SILENT")
try:
    cv2.setLogLevel(0)
except Exception:
    pass

# ═════════════════════════════════════════════════════════════════════════════
# THEME
# ═════════════════════════════════════════════════════════════════════════════
BG   = "#1a1025"; BG2 = "#221535"; BG3 = "#2d1e45"
BORDER = "#3a2558"; CYAN = "#00e5ff"; CDIM = "#0097a7"
PURPLE = "#9c27b0"; GREEN = "#00e676"; RED = "#ff1744"
YELLOW = "#ffd600"; FG = "#e0d0ff"; FGD = "#9e8fb0"; FGX = "#5a4e6e"

FN  = ("Segoe UI", 9)
FNB = ("Segoe UI", 9, "bold")
FNS = ("Segoe UI", 8)
FNM = ("Consolas", 9)


# ═════════════════════════════════════════════════════════════════════════════
# CAMERA PROBING  — UVC-safe, NO FOURCC override
# ═════════════════════════════════════════════════════════════════════════════
MAX_CAM_IDX = 10

# Try MSMF first: Windows Camera app uses Media Foundation, so any UVC device
# that appears in Device Manager as "General UVC" will respond here.
# DSHOW is the fallback.  We do NOT set CAP_PROP_FOURCC — UVC negotiates
# the format automatically and forcing MJPG can break it.
_BACKENDS = [(cv2.CAP_MSMF, "MSMF"), (cv2.CAP_DSHOW, "DSHOW")]


def _open_cap(index: int, backend: int) -> cv2.VideoCapture | None:
    """Open VideoCapture and verify a real frame arrives. Returns cap or None."""
    try:
        cap = cv2.VideoCapture(index, backend)
    except Exception:
        return None
    if not cap.isOpened():
        cap.release(); return None
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    time.sleep(0.25)          # UVC needs ~200 ms to start streaming
    for _ in range(6):
        ok, frame = cap.read()
        if ok and frame is not None and frame.size > 0:
            return cap        # caller owns it
        time.sleep(0.05)
    cap.release()
    return None


def probe_index(index: int) -> dict | None:
    """
    Probe one camera index across all backends.
    Returns dict(index, width, height, backend_id, backend_name) or None.
    """
    for bid, bname in _BACKENDS:
        cap = _open_cap(index, bid)
        if cap is not None:
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            cap.release()
            return dict(index=index, width=w, height=h,
                        backend_id=bid, backend_name=bname)
    return None


def scan_cameras(progress_cb=None) -> list[dict]:
    found = []
    for idx in range(MAX_CAM_IDX):
        if progress_cb:
            progress_cb(idx, MAX_CAM_IDX)
        r = probe_index(idx)
        if r:
            found.append(r)
    return found


def cam_label(c: dict) -> str:
    return f"Camera {c['index']}  [{c['width']}×{c['height']}]  ({c['backend_name']})"


# ═════════════════════════════════════════════════════════════════════════════
# FFMPEG FALLBACK  — DirectShow by friendly device name
# ═════════════════════════════════════════════════════════════════════════════
_FFMPEG = (shutil.which("ffmpeg") or
           os.path.join(os.path.dirname(os.path.abspath(__file__)), "ffmpeg.exe"))


def ffmpeg_ok() -> bool:
    try:
        return subprocess.run([_FFMPEG, "-version"],
                              capture_output=True, timeout=3).returncode == 0
    except Exception:
        return False


def list_dshow_devices() -> list[str]:
    try:
        r = subprocess.run(
            [_FFMPEG, "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
            capture_output=True, text=True, timeout=8)
        text = r.stdout + r.stderr
    except Exception:
        return []
    names, in_video = [], False
    for line in text.splitlines():
        if "DirectShow video devices" in line:
            in_video = True; continue
        if "DirectShow audio devices" in line:
            break
        if in_video:
            m = re.search(r'"([^"]+)"', line)
            if m and "@device" not in line:
                names.append(m.group(1))
    return names


class FFmpegCapture:
    """Pipe-based capture via  ffmpeg -f dshow  → raw BGR24."""

    def __init__(self, device: str, width: int, height: int, fps: int = 15):
        self.width, self.height = width, height
        self._nb = width * height * 3
        self._proc = None
        cmd = [_FFMPEG, "-loglevel", "quiet",
               "-f", "dshow",
               "-video_size", f"{width}x{height}",
               "-framerate", str(fps),
               "-i", f"video={device}",
               "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
        try:
            self._proc = subprocess.Popen(cmd,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                bufsize=self._nb * 4)
        except Exception:
            pass

    def isOpened(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def read(self):
        if not self.isOpened():
            return False, None
        try:
            raw = self._proc.stdout.read(self._nb)
            if len(raw) < self._nb:
                return False, None
            return True, np.frombuffer(raw, np.uint8).reshape(
                self.height, self.width, 3).copy()
        except Exception:
            return False, None

    def grab(self):
        if self.isOpened():
            try: self._proc.stdout.read(self._nb)
            except Exception: pass

    def release(self):
        if self._proc:
            try: self._proc.terminate(); self._proc.wait(timeout=2)
            except Exception:
                try: self._proc.kill()
                except Exception: pass
            self._proc = None

    def set(self, *_): return False

    def get(self, p):
        if p == cv2.CAP_PROP_FRAME_WIDTH:  return float(self.width)
        if p == cv2.CAP_PROP_FRAME_HEIGHT: return float(self.height)
        return 0.0


# ═════════════════════════════════════════════════════════════════════════════
# TIMELAPSE ENGINE
# ═════════════════════════════════════════════════════════════════════════════
class TimelapseEngine:
    """
    Background capture thread.

    Required settings keys:
        use_ffmpeg      bool
        ffmpeg_device   str          (ffmpeg mode)
        cam_index       int          (opencv mode)
        cam_backend     int          (opencv mode)
        cam_backend_name str
        cap_width       int
        cap_height      int
        interval_sec    float
        frame_limit     int          0 = unlimited
        output_path     str
        output_fps      float
        auto_exposure   bool
        exposure        int
        auto_bc         bool
        brightness      int
        contrast        int
        rotate          int          0/90/180/270
        flip_h          bool
        flip_v          bool
        sharpen         bool
        warmup          int
        skip_dark       bool
        dark_thr        int
        save_frames     bool
        frames_dir      str
        frame_fmt       str          "jpg" | "png"
    """

    def __init__(self, settings: dict, preview_q: queue.Queue, status_cb):
        self.s          = settings
        self.preview_q  = preview_q
        self.status_cb  = status_cb
        self._stop      = threading.Event()
        self._pause     = threading.Event()
        self._pause.set()
        self.thread     = None

    def start(self):
        self._stop.clear(); self._pause.set()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self):   self._stop.set();  self._pause.set()
    def pause(self):  self._pause.clear()
    def resume(self): self._pause.set()

    def _emit(self, **kw):
        try: self.status_cb(kw)
        except Exception: pass

    def _push(self, frame):
        try: self.preview_q.put_nowait(frame.copy())
        except queue.Full: pass

    def _transform(self, frame, rotate, flip_h, flip_v, sharp_k, sharpen):
        if flip_h:         frame = cv2.flip(frame, 1)
        if flip_v:         frame = cv2.flip(frame, 0)
        if rotate == 90:   frame = cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
        elif rotate == 180: frame = cv2.rotate(frame, cv2.ROTATE_180)
        elif rotate == 270: frame = cv2.rotate(frame, cv2.ROTATE_90_COUNTERCLOCKWISE)
        if sharpen:        frame = cv2.filter2D(frame, -1, sharp_k)
        return frame

    def _run(self):
        s = self.s

        # ── open camera ───────────────────────────────────────────────────────
        if s["use_ffmpeg"]:
            self._emit(state="opening", msg=f"FFmpeg → {s['ffmpeg_device']}…")
            cap = FFmpegCapture(s["ffmpeg_device"], s["cap_width"], s["cap_height"])
            time.sleep(0.8)
            if not cap.isOpened():
                self._emit(state="error",
                           msg=f"FFmpeg cannot open: {s['ffmpeg_device']}")
                return
        else:
            self._emit(state="opening",
                       msg=f"Opening camera {s['cam_index']} "
                           f"({s['cam_backend_name']})…")
            cap = _open_cap(s["cam_index"], s["cam_backend"])
            if cap is None:
                self._emit(state="error",
                           msg=f"Cannot open camera {s['cam_index']}.\n"
                               "Try a different backend or use the FFmpeg method.")
                return
            # request resolution (driver may ignore for UVC)
            cap.set(cv2.CAP_PROP_FRAME_WIDTH,  s["cap_width"])
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, s["cap_height"])
            # exposure
            if s.get("auto_exposure", True):
                cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 3)
            else:
                cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 1)
                cap.set(cv2.CAP_PROP_EXPOSURE, s.get("exposure", -5))
            if not s.get("auto_bc", True):
                cap.set(cv2.CAP_PROP_BRIGHTNESS, s.get("brightness", 128))
                cap.set(cv2.CAP_PROP_CONTRAST,   s.get("contrast",   128))

        # warmup
        for _ in range(max(1, s.get("warmup", 4))):
            cap.read()

        real_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))  or s["cap_width"]
        real_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or s["cap_height"]

        # ── video writer ──────────────────────────────────────────────────────
        out = s["output_path"]
        writer = cv2.VideoWriter(out, cv2.VideoWriter_fourcc(*"mp4v"),
                                 float(s["output_fps"]), (real_w, real_h))
        if not writer.isOpened():
            cap.release()
            self._emit(state="error", msg=f"Cannot create video: {out}")
            return

        # frames dir
        save_f  = s.get("save_frames", False)
        fdir    = s.get("frames_dir", "")
        ffmt    = s.get("frame_fmt", "jpg")
        if save_f and fdir:
            os.makedirs(fdir, exist_ok=True)

        # transform params
        rotate  = s.get("rotate", 0)
        flip_h  = s.get("flip_h", False)
        flip_v  = s.get("flip_v", False)
        sharpen = s.get("sharpen", False)
        sharp_k = np.array([[0,-1,0],[-1,5,-1],[0,-1,0]], dtype=np.float32)
        skip_dk = s.get("skip_dark", False)
        dark_thr= s.get("dark_thr", 20)
        limit   = s.get("frame_limit", 0)
        iv      = s.get("interval_sec", 10.0)

        n_cap = 0; n_skip = 0; t0 = time.time(); t_next = time.time()
        self._emit(state="running", msg="Capturing…", frames=0, skipped=0, elapsed=0)

        # ── capture loop ──────────────────────────────────────────────────────
        while not self._stop.is_set():
            self._pause.wait()
            if self._stop.is_set():
                break

            now = time.time()
            if now < t_next:
                while time.time() < t_next and not self._stop.is_set():
                    self._pause.wait()
                    rem = t_next - time.time()
                    self._emit(
                        state="running" if self._pause.is_set() else "paused",
                        msg=f"Next frame in {max(0,rem):.1f}s",
                        frames=n_cap, skipped=n_skip,
                        elapsed=time.time()-t0,
                        countdown=max(0.0, rem))
                    time.sleep(min(0.1, max(0.01, rem)))
                continue

            cap.grab()
            ok, frame = cap.read()
            if not ok or frame is None:
                self._emit(state="warning", msg="Frame read failed, retrying…",
                           frames=n_cap, skipped=n_skip, elapsed=time.time()-t0)
                t_next = time.time() + iv
                continue

            if skip_dk and cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).mean() < dark_thr:
                n_skip += 1
                t_next  = time.time() + iv
                self._emit(state="running", msg="Dark frame skipped",
                           frames=n_cap, skipped=n_skip, elapsed=time.time()-t0)
                continue

            frame  = self._transform(frame, rotate, flip_h, flip_v, sharp_k, sharpen)
            writer.write(frame)
            n_cap += 1

            if save_f and fdir:
                ext  = "png" if ffmt == "png" else "jpg"
                path = os.path.join(fdir, f"frame_{n_cap:06d}.{ext}")
                cv2.imwrite(path, frame,
                            [cv2.IMWRITE_JPEG_QUALITY, 95] if ext == "jpg" else [])

            self._push(frame)
            t_next = time.time() + iv
            self._emit(state="running", msg="Capturing…",
                       frames=n_cap, skipped=n_skip, elapsed=time.time()-t0)

            if limit > 0 and n_cap >= limit:
                self._emit(state="done",
                           msg=f"Done — {n_cap} frames → {os.path.basename(out)}",
                           frames=n_cap, skipped=n_skip, elapsed=time.time()-t0,
                           frames_dir=fdir if save_f else "")
                writer.release(); cap.release()
                return

        writer.release(); cap.release()
        self._emit(state="done",
                   msg=f"Stopped — {n_cap} frames → {os.path.basename(out)}",
                   frames=n_cap, skipped=n_skip, elapsed=time.time()-t0,
                   frames_dir=fdir if save_f else "")


# ═════════════════════════════════════════════════════════════════════════════
# IMAGE JOINER  (Build Video tab)
# ═════════════════════════════════════════════════════════════════════════════
IMAGE_EXTS = {".jpg",".jpeg",".png",".bmp",".tiff",".tif",".webp"}
CODECS = {"MP4V · mp4":("mp4v",".mp4"), "AVC1 · mp4":("avc1",".mp4"),
          "XVID · avi":("XVID",".avi"), "MJPG · avi":("MJPG",".avi")}
SCALE_MODES = ["Original","Fit (letterbox)","Fill (crop)","Stretch","Custom W×H"]


def _list_images(folder, pattern, sort) -> list[str]:
    import fnmatch
    paths = []
    try:
        for f in os.listdir(folder):
            if os.path.splitext(f)[1].lower() not in IMAGE_EXTS:
                continue
            if pattern and not fnmatch.fnmatch(f.lower(), pattern.lower()):
                continue
            paths.append(os.path.join(folder, f))
    except Exception:
        return []
    key = {"name_asc":  lambda p: os.path.basename(p).lower(),
           "name_desc": lambda p: os.path.basename(p).lower(),
           "date_asc":  lambda p: os.path.getmtime(p),
           "date_desc": lambda p: os.path.getmtime(p)}.get(
               sort, lambda p: os.path.basename(p).lower())
    paths.sort(key=key, reverse="desc" in sort)
    return paths


def _scale(frame, tw, th, mode):
    fh, fw = frame.shape[:2]
    if mode == "Original" or tw == 0 or th == 0:
        return frame
    if mode == "Stretch":
        return cv2.resize(frame, (tw, th))
    if mode == "Fit (letterbox)":
        s = min(tw/fw, th/fh)
        nw, nh = int(fw*s), int(fh*s)
        out = np.zeros((th, tw, 3), np.uint8)
        out[(th-nh)//2:(th-nh)//2+nh, (tw-nw)//2:(tw-nw)//2+nw] = \
            cv2.resize(frame, (nw, nh))
        return out
    s = max(tw/fw, th/fh)
    nw, nh = max(tw, int(fw*s)), max(th, int(fh*s))
    big = cv2.resize(frame, (nw, nh))
    y0, x0 = (nh-th)//2, (nw-tw)//2
    return big[y0:y0+th, x0:x0+tw]


class ImageJoiner:
    def __init__(self, settings, progress_cb, log_cb, done_cb):
        self.s = settings
        self.progress_cb, self.log_cb, self.done_cb = progress_cb, log_cb, done_cb
        self._stop  = threading.Event()
        self.thread = None

    def start(self):
        self._stop.clear()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self): self._stop.set()

    def _run(self):
        s = self.s
        self.log_cb("Scanning images…")
        paths = _list_images(s["folder"], s["filter"], s["sort"])
        if not paths:
            self.done_cb(False, "No images found."); return

        self.log_cb(f"Found {len(paths)} image(s).")
        i0 = max(0, s["frame_start"])
        i1 = min(len(paths)-1, s["frame_end"]) if s["frame_end"] >= 0 else len(paths)-1
        paths = paths[i0:i1+1]
        self.log_cb(f"Using {len(paths)} (index {i0}–{i1}).")

        if s.get("reverse"): paths.reverse()
        dup = max(1, s.get("duplicate", 1))
        if dup > 1:
            paths = [p for p in paths for _ in range(dup)]
            self.log_cb(f"Each frame ×{dup} → {len(paths)} total.")

        first = None
        for p in paths:
            img = cv2.imread(p)
            if img is not None:
                first = img
                break
        if first is None:
            self.done_cb(False, "Cannot read any image."); return

        fh, fw = first.shape[:2]
        mode = s.get("scale_mode","Original")
        tw, th = s.get("tw", fw), s.get("th", fh)
        ow = fw if mode == "Original" else tw
        oh = fh if mode == "Original" else th
        self.log_cb(f"Output: {ow}×{oh}")

        fourcc_str, ext = CODECS.get(s.get("codec","MP4V · mp4"), ("mp4v",".mp4"))
        out_path = os.path.splitext(s["output_path"])[0] + ext
        writer   = cv2.VideoWriter(out_path,
                                   cv2.VideoWriter_fourcc(*fourcc_str),
                                   float(s.get("fps", 24)), (ow, oh))
        if not writer.isOpened():
            self.done_cb(False, f"Cannot create: {out_path}"); return
        self.log_cb(f"Writing → {os.path.basename(out_path)}")

        ts_colors = {"white":(255,255,255),"cyan":(255,230,0),"yellow":(0,220,255)}
        ts_col   = ts_colors.get(s.get("ts_color","white"), (255,255,255))
        do_xfade = s.get("transition") == "crossfade"
        xfade_n  = max(1, s.get("crossfade_n", 5))
        do_ts    = s.get("timestamp", False)

        prev = None; written = 0; n = len(paths)
        for i, path in enumerate(paths):
            if self._stop.is_set(): break
            frame = cv2.imread(path)
            if frame is None:
                self.log_cb(f"  skip: {os.path.basename(path)}"); continue
            frame = _scale(frame, ow, oh, mode)
            if do_ts:
                lbl = os.path.basename(path)
                try:
                    ts = datetime.datetime.fromtimestamp(
                        os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M:%S")
                    lbl = f"{ts}  {lbl}"
                except Exception: pass
                cv2.putText(frame, lbl, (10,oh-12),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0,0,0), 2, cv2.LINE_AA)
                cv2.putText(frame, lbl, (10,oh-12),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.45, ts_col, 1, cv2.LINE_AA)
            if do_xfade and prev is not None:
                for k in range(1, xfade_n+1):
                    if self._stop.is_set(): break
                    a = k/(xfade_n+1)
                    writer.write(cv2.addWeighted(prev, 1-a, frame, a, 0))
                    written += 1
            writer.write(frame); written += 1; prev = frame.copy()
            self.progress_cb(i+1, n)
            if (i+1) % 25 == 0 or i == n-1:
                self.log_cb(f"  {i+1}/{n} → {written} frames written")

        writer.release()
        if self._stop.is_set():
            self.done_cb(False, f"Cancelled. {written} frames written.")
        else:
            sz = os.path.getsize(out_path)/1024/1024
            self.done_cb(True, f"Done! {written} frames → "
                               f"{os.path.basename(out_path)}  ({sz:.1f} MB)")


# ═════════════════════════════════════════════════════════════════════════════
# GUI
# ═════════════════════════════════════════════════════════════════════════════
class PlantCam(tk.Tk):
    PRESET_FILE = "plantcam_presets.json"

    def __init__(self):
        super().__init__()
        self.title("PlantCam  —  SQ11 / UVC Timelapse")
        self.configure(bg=BG)
        self.minsize(940, 660)

        self._cameras: list[dict]             = []
        self._engine:  TimelapseEngine | None = None
        self._joiner:  ImageJoiner | None     = None
        self._prev_cap                        = None
        self._prev_running = False
        self._prev_after   = None
        self._running      = False
        self._paused       = False
        self._pq: queue.Queue = queue.Queue(maxsize=4)

        self._build_style()
        self._build_ui()
        self._set_defaults()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(300, self._start_scan)

    # ── style ─────────────────────────────────────────────────────────────────
    def _build_style(self):
        s = ttk.Style(self); s.theme_use("clam")
        s.configure(".", background=BG, foreground=FG, font=FN,
                    troughcolor=BG3, bordercolor=BORDER, relief="flat",
                    selectbackground=PURPLE, selectforeground=FG)
        s.configure("TFrame",      background=BG)
        s.configure("TLabel",      background=BG, foreground=FG)
        s.configure("TLabelframe", background=BG2, foreground=CYAN,
                    bordercolor=BORDER, relief="solid", padding=5)
        s.configure("TLabelframe.Label", background=BG2, foreground=CYAN, font=FNB)
        s.configure("TCombobox",   fieldbackground=BG3, background=BG3,
                    foreground=FG, arrowcolor=CYAN)
        s.map("TCombobox", fieldbackground=[("readonly",BG3)],
                           selectbackground=[("readonly",BG3)])
        s.configure("TCheckbutton", background=BG2, foreground=FG,
                    indicatorcolor=BG3, indicatorrelief="flat")
        s.map("TCheckbutton", indicatorcolor=[("selected",CYAN),("!selected",BG3)])
        s.configure("TSpinbox", fieldbackground=BG3, foreground=FG,
                    insertcolor=CYAN, background=BG3)
        s.configure("TEntry",   fieldbackground=BG3, foreground=FG, insertcolor=CYAN)
        s.configure("TScale",   background=BG2, troughcolor=BG3,
                    sliderrelief="flat", sliderlength=13)
        s.configure("Horizontal.TProgressbar",
                    background=CYAN, troughcolor=BG3, bordercolor=BG3)
        s.configure("TNotebook",     background=BG,  bordercolor=BORDER)
        s.configure("TNotebook.Tab", background=BG3, foreground=FGD, padding=[10,3])
        s.map("TNotebook.Tab", background=[("selected",BG2)],
                               foreground=[("selected",CYAN)])

    # ── layout ────────────────────────────────────────────────────────────────
    def _build_ui(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self._build_header()
        self._build_body()
        self._build_statusbar()

    # ── header ────────────────────────────────────────────────────────────────
    def _build_header(self):
        h = tk.Frame(self, bg=BG2)
        h.grid(row=0, column=0, sticky="ew")
        h.columnconfigure(2, weight=1)
        tk.Label(h, text="🌱", bg=BG2,
                 font=("Segoe UI Emoji",22)).grid(row=0,column=0,padx=(12,4),pady=6)
        tk.Label(h, text="PlantCam", bg=BG2, fg=CYAN,
                 font=("Segoe UI",15,"bold")).grid(row=0,column=1,sticky="w")
        tk.Label(h, text="SQ11 / UVC Timelapse Recorder", bg=BG2, fg=FGD,
                 font=FNS).grid(row=0,column=2,sticky="w",padx=10)
        bf = tk.Frame(h, bg=BG2)
        bf.grid(row=0, column=3, padx=10)
        self._btn_scan  = self._hbtn(bf,"⟳  Scan USB", CDIM,  self._start_scan, 0)
        self._btn_start = self._hbtn(bf,"▶  Start",    GREEN, self._on_start,   1,"disabled")
        self._btn_pause = self._hbtn(bf,"⏸  Pause",    YELLOW,self._on_pause,   2,"disabled")
        self._btn_stop  = self._hbtn(bf,"■  Stop",     RED,   self._on_stop,    3,"disabled")

    def _hbtn(self, p, text, color, cmd, col, state="normal"):
        b = tk.Button(p, text=text, bg=BG3, fg=color, font=FNB,
                      activebackground=color, activeforeground=BG,
                      relief="flat", padx=10, pady=4, cursor="hand2",
                      command=cmd, state=state, bd=1,
                      highlightbackground=BORDER)
        b.grid(row=0, column=col, padx=3)
        return b

    # ── body ──────────────────────────────────────────────────────────────────
    def _build_body(self):
        body = ttk.Frame(self)
        body.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0,6))
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        lf = ttk.Frame(body)
        lf.grid(row=0, column=0, sticky="nsew", padx=(0,6))
        lf.columnconfigure(0, weight=1)
        lf.rowconfigure(0, weight=1)

        self._nb = ttk.Notebook(lf)
        self._nb.grid(row=0, column=0, sticky="nsew")

        tabs = {}
        for name in ("Camera","Capture","Output","Image","🎬 Build Video"):
            t = ttk.Frame(self._nb)
            self._nb.add(t, text=f"  {name}  ")
            tabs[name] = t

        self._build_tab_camera(tabs["Camera"])
        self._build_tab_capture(tabs["Capture"])
        self._build_tab_output(tabs["Output"])
        self._build_tab_image(tabs["Image"])
        self._build_tab_build(tabs["🎬 Build Video"])

        # preset bar
        pf = ttk.LabelFrame(lf, text="Presets")
        pf.grid(row=1, column=0, sticky="ew", pady=(6,0))
        pf.columnconfigure(1, weight=1)
        self._preset_var = tk.StringVar()
        self._L(pf,"Name:",0,0)
        self._preset_cb = ttk.Combobox(pf, textvariable=self._preset_var, width=14)
        self._preset_cb.grid(row=0,column=1,sticky="ew",padx=4,pady=3)
        br = tk.Frame(pf, bg=BG2)
        br.grid(row=1,column=0,columnspan=2,sticky="ew",padx=4,pady=(0,4))
        for txt,col,cmd in [("Save",GREEN,self._preset_save),("Load",CYAN,self._preset_load),
                             ("Delete",RED,self._preset_del),("Reset",FGD,self._set_defaults)]:
            self._sbtn(br,txt,col,cmd).pack(side="left",padx=2)
        self._preset_refresh()

        self._build_right(body)

    # ── TAB Camera ────────────────────────────────────────────────────────────
    def _build_tab_camera(self, tab):
        tab.columnconfigure(1, weight=1)
        r = 0

        # Connection method
        self._conn = tk.StringVar(value="opencv")
        self._sep(tab, r, "Connection Method"); r += 1
        mf = tk.Frame(tab, bg=BG2)
        mf.grid(row=r, column=0, columnspan=2, sticky="ew", padx=6); r += 1
        for val, lbl, col in [("opencv","OpenCV  (UVC / MSMF / DSHOW)",FG),
                               ("ffmpeg","FFmpeg  (DirectShow by name)",CYAN)]:
            tk.Radiobutton(mf, text=lbl, variable=self._conn, value=val,
                           bg=BG2, fg=col, selectcolor=BG3, activebackground=BG2,
                           command=self._conn_changed).pack(side="left", padx=6)

        # OpenCV panel
        self._cv_panel = ttk.LabelFrame(tab, text="OpenCV")
        self._cv_panel.grid(row=r, column=0, columnspan=2,
                            sticky="ew", padx=4, pady=4); r += 1
        self._cv_panel.columnconfigure(1, weight=1)

        self._scan_status = tk.StringVar(value="Not scanned.")
        tk.Label(self._cv_panel, textvariable=self._scan_status,
                 bg=BG2, fg=YELLOW, font=FNS, wraplength=260,
                 justify="left").grid(row=0,column=0,columnspan=2,sticky="w",padx=6)

        self._scan_pb = ttk.Progressbar(self._cv_panel, mode="determinate")
        self._scan_pb.grid(row=1, column=0, columnspan=2,
                           sticky="ew", padx=6, pady=2)

        self._L(self._cv_panel,"Camera:",2,0)
        self._cam_var = tk.StringVar()
        self._cam_cb  = ttk.Combobox(self._cv_panel, textvariable=self._cam_var,
                                      state="readonly", font=FN)
        self._cam_cb.grid(row=2, column=1, sticky="ew", padx=4, pady=2)

        self._L(self._cv_panel,"Resolution:",3,0)
        self._res_var = tk.StringVar(value="640×480")
        ttk.Combobox(self._cv_panel, textvariable=self._res_var,
                     values=["1920×1080","1280×720","800×600","640×480","320×240"],
                     state="readonly", width=12
                     ).grid(row=3, column=1, sticky="w", padx=4, pady=2)

        self._L(self._cv_panel,"Warmup frames:",4,0)
        self._warmup_var = tk.IntVar(value=4)
        ttk.Spinbox(self._cv_panel, from_=0, to=30,
                    textvariable=self._warmup_var, width=5
                    ).grid(row=4, column=1, sticky="w", padx=4, pady=2)

        # Manual override
        self._manual_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(self._cv_panel, text="Manual index override",
                        variable=self._manual_var,
                        command=self._manual_changed
                        ).grid(row=5,column=0,columnspan=2,sticky="w",padx=6,pady=(4,0))
        mr = tk.Frame(self._cv_panel, bg=BG2)
        mr.grid(row=6,column=0,columnspan=2,sticky="ew",padx=6,pady=2)
        self._manual_idx = tk.IntVar(value=0)
        self._manual_be  = tk.StringVar(value="MSMF")
        tk.Label(mr,text="Index:",bg=BG2,fg=FGD,font=FN).pack(side="left")
        self._manual_idx_sp = ttk.Spinbox(mr,from_=0,to=20,
                                           textvariable=self._manual_idx,
                                           width=4,state="disabled")
        self._manual_idx_sp.pack(side="left",padx=4)
        tk.Label(mr,text="Backend:",bg=BG2,fg=FGD,font=FN).pack(side="left")
        self._manual_be_cb = ttk.Combobox(mr,textvariable=self._manual_be,
                                           values=["MSMF","DSHOW"],
                                           state="disabled",width=7)
        self._manual_be_cb.pack(side="left",padx=4)

        # FFmpeg panel
        self._ff_panel = ttk.LabelFrame(tab, text="FFmpeg  (DirectShow)")
        self._ff_panel.grid(row=r, column=0, columnspan=2,
                            sticky="ew", padx=4, pady=4); r += 1
        self._ff_panel.columnconfigure(1, weight=1)

        self._ff_status = tk.StringVar(value="")
        tk.Label(self._ff_panel, textvariable=self._ff_status,
                 bg=BG2, fg=YELLOW, font=FNS, wraplength=260,
                 justify="left").grid(row=0,column=0,columnspan=2,sticky="w",padx=6)

        self._L(self._ff_panel,"Device:",1,0)
        dr = tk.Frame(self._ff_panel, bg=BG2)
        dr.grid(row=1,column=1,sticky="ew",padx=4)
        self._ff_dev = tk.StringVar()
        self._ff_dev_cb = ttk.Combobox(dr, textvariable=self._ff_dev, font=FN)
        self._ff_dev_cb.pack(side="left", fill="x", expand=True)
        self._tbtn(dr,"⟳",self._ff_list_devices).pack(side="left",padx=2)

        self._L(self._ff_panel,"Size:",2,0)
        sr = tk.Frame(self._ff_panel, bg=BG2)
        sr.grid(row=2,column=1,sticky="ew",padx=4,pady=2)
        self._ff_w = tk.IntVar(value=640)
        self._ff_h = tk.IntVar(value=480)
        ttk.Spinbox(sr,from_=64,to=1920,textvariable=self._ff_w,width=6).pack(side="left")
        tk.Label(sr,text="×",bg=BG2,fg=FGD,font=FN).pack(side="left",padx=2)
        ttk.Spinbox(sr,from_=64,to=1080,textvariable=self._ff_h,width=6).pack(side="left")
        for lbl,w,h in [("480p",640,480),("720p",1280,720),("1080p",1920,1080)]:
            self._tbtn(sr, lbl,
                       lambda ww=w,hh=h:(self._ff_w.set(ww),self._ff_h.set(hh))
                       ).pack(side="left",padx=2)

        # Preview
        self._sep(tab, r, "Live Preview"); r += 1
        self._prev_btn = self._sbtn(tab,"▶  Live Preview",CYAN,self._toggle_preview)
        self._prev_btn.grid(row=r,column=0,columnspan=2,pady=6); r += 1

        self._conn_changed()

    # ── TAB Capture ───────────────────────────────────────────────────────────
    def _build_tab_capture(self, tab):
        tab.columnconfigure(1, weight=1); r = 0

        self._sep(tab, r, "Interval"); r += 1
        self._L(tab,"Seconds:",r,0)
        if_r = tk.Frame(tab, bg=BG2)
        if_r.grid(row=r,column=1,sticky="ew",padx=4); r += 1
        self._interval = tk.DoubleVar(value=10.0)
        ttk.Spinbox(if_r,from_=0.5,to=3600,increment=1,
                    textvariable=self._interval,width=8,format="%.1f").pack(side="left")
        tk.Label(if_r,text="sec",bg=BG2,fg=FGX,font=FN).pack(side="left",padx=4)
        self._L(tab,"Quick:",r,0)
        qr = tk.Frame(tab, bg=BG2)
        qr.grid(row=r,column=1,sticky="ew",padx=4,pady=2); r += 1
        for lbl,v in [("5s",5),("10s",10),("30s",30),("1m",60),("5m",300),("15m",900)]:
            self._tbtn(qr,lbl,lambda v=v:self._interval.set(v)).pack(side="left",padx=1)

        self._sep(tab, r, "Frame Limit"); r += 1
        self._limit_mode = tk.StringVar(value="unlimited")
        for val,lbl in [("unlimited","Unlimited"),("frames","# Frames"),
                        ("duration","Duration"),("schedule","Schedule (daily)")]:
            tk.Radiobutton(tab,text=lbl,variable=self._limit_mode,value=val,
                           bg=BG2,fg=FG,selectcolor=BG3,activebackground=BG2,
                           command=self._limit_changed
                           ).grid(row=r,column=0,columnspan=2,sticky="w",padx=8); r += 1
        self._limit_sub = tk.Frame(tab, bg=BG2)
        self._limit_sub.grid(row=r,column=0,columnspan=2,sticky="ew"); r += 1
        self._frames_n = tk.IntVar(value=100)
        self._dur_h    = tk.IntVar(value=1)
        self._dur_m    = tk.IntVar(value=0)
        self._sched_start = tk.StringVar(value="06:00")
        self._sched_stop  = tk.StringVar(value="20:00")
        self._build_limit_sub()

        self._sep(tab, r, "Dark Frame Skip"); r += 1
        self._skip_dark = tk.BooleanVar(value=False)
        ttk.Checkbutton(tab,text="Skip frames below brightness threshold",
                        variable=self._skip_dark
                        ).grid(row=r,column=0,columnspan=2,sticky="w",padx=8); r += 1
        self._L(tab,"Threshold:",r,0)
        self._dark_thr = tk.IntVar(value=20)
        ttk.Scale(tab,from_=0,to=100,variable=self._dark_thr,orient="horizontal"
                  ).grid(row=r,column=1,sticky="ew",padx=4); r += 1
        tk.Label(tab,textvariable=self._dark_thr,bg=BG2,fg=CYAN,font=FNM
                 ).grid(row=r,column=1,sticky="w",padx=4); r += 1

    def _build_limit_sub(self):
        f = self._limit_sub
        self._ls_frames = tk.Frame(f, bg=BG2)
        tk.Label(self._ls_frames,text="Frames:",bg=BG2,fg=FGD,font=FN
                 ).pack(side="left",padx=6)
        ttk.Spinbox(self._ls_frames,from_=1,to=999999,
                    textvariable=self._frames_n,width=8).pack(side="left")

        self._ls_dur = tk.Frame(f, bg=BG2)
        tk.Label(self._ls_dur,text="Hours:",bg=BG2,fg=FGD,font=FN
                 ).pack(side="left",padx=6)
        ttk.Spinbox(self._ls_dur,from_=0,to=720,
                    textvariable=self._dur_h,width=5).pack(side="left")
        tk.Label(self._ls_dur,text="Min:",bg=BG2,fg=FGD,font=FN
                 ).pack(side="left",padx=4)
        ttk.Spinbox(self._ls_dur,from_=0,to=59,
                    textvariable=self._dur_m,width=5).pack(side="left")

        self._ls_sched = tk.Frame(f, bg=BG2)
        self._ls_sched.columnconfigure(1, weight=1)
        for row_,lbl,var in [(0,"Start HH:MM",self._sched_start),
                             (1,"Stop  HH:MM",self._sched_stop)]:
            tk.Label(self._ls_sched,text=lbl+":",bg=BG2,fg=FGD,font=FN
                     ).grid(row=row_,column=0,padx=6,pady=1,sticky="w")
            ttk.Entry(self._ls_sched,textvariable=var,width=8
                      ).grid(row=row_,column=1,pady=1)
        self._limit_changed()

    def _limit_changed(self):
        for w in (self._ls_frames, self._ls_dur, self._ls_sched):
            w.pack_forget()
        m = self._limit_mode.get()
        if m == "frames":   self._ls_frames.pack(fill="x",pady=3)
        elif m == "duration": self._ls_dur.pack(fill="x",pady=3)
        elif m == "schedule": self._ls_sched.pack(fill="x",pady=3)
        self._update_estimate()

    # ── TAB Output ────────────────────────────────────────────────────────────
    def _build_tab_output(self, tab):
        tab.columnconfigure(1, weight=1); r = 0

        self._sep(tab,r,"Video File"); r += 1
        self._L(tab,"Folder:",r,0)
        ff = tk.Frame(tab, bg=BG2)
        ff.grid(row=r,column=1,sticky="ew",padx=4); r += 1
        self._out_dir = tk.StringVar(value=os.path.expanduser("~\\Videos"))
        ttk.Entry(ff,textvariable=self._out_dir).pack(side="left",fill="x",expand=True)
        self._tbtn(ff,"…",lambda: self._out_dir.set(
            filedialog.askdirectory(initialdir=self._out_dir.get()) or self._out_dir.get())
                   ).pack(side="left",padx=2)

        self._L(tab,"Filename:",r,0)
        nf = tk.Frame(tab, bg=BG2)
        nf.grid(row=r,column=1,sticky="ew",padx=4,pady=2); r += 1
        self._out_name = tk.StringVar(value="plantcam_{date}_{time}")
        ttk.Entry(nf,textvariable=self._out_name,width=22).pack(side="left")
        tk.Label(nf,text=".mp4",bg=BG2,fg=FGX,font=FN).pack(side="left",padx=2)
        tk.Label(tab,text="  {date}=YYYYMMDD   {time}=HHMMSS",
                 bg=BG2,fg=FGX,font=FNS).grid(row=r,column=0,columnspan=2,sticky="w",padx=8); r+=1

        self._sep(tab,r,"Encoding"); r += 1
        self._L(tab,"Output FPS:",r,0)
        self._out_fps = tk.IntVar(value=24)
        ttk.Combobox(tab,textvariable=self._out_fps,
                     values=[6,12,15,24,25,30,60],width=6
                     ).grid(row=r,column=1,sticky="w",padx=4); r += 1

        self._sep(tab,r,"Duration Estimate"); r += 1
        self._est_lbl = tk.Label(tab,text="—",bg=BG2,fg=CYAN,font=FNM,
                                  wraplength=270,justify="left")
        self._est_lbl.grid(row=r,column=0,columnspan=2,sticky="w",padx=8,pady=4); r += 1

        self._sep(tab,r,"Save Individual Frames"); r += 1
        self._save_frames = tk.BooleanVar(value=False)
        ttk.Checkbutton(tab,text="Also save each frame as image file",
                        variable=self._save_frames,
                        command=self._save_frames_changed
                        ).grid(row=r,column=0,columnspan=2,sticky="w",padx=8); r += 1
        self._L(tab,"Subfolder:",r,0)
        sf = tk.Frame(tab, bg=BG2)
        sf.grid(row=r,column=1,sticky="ew",padx=4); r += 1
        self._frames_subdir = tk.StringVar(value="frames")
        self._frames_subdir_e = ttk.Entry(sf,textvariable=self._frames_subdir)
        self._frames_subdir_e.pack(side="left",fill="x",expand=True)
        self._L(tab,"Format:",r,0)
        self._frame_fmt = tk.StringVar(value="jpg")
        self._frame_fmt_cb = ttk.Combobox(tab,textvariable=self._frame_fmt,
                                           values=["jpg","png"],state="readonly",width=6)
        self._frame_fmt_cb.grid(row=r,column=1,sticky="w",padx=4); r += 1
        self._save_frames_changed()

        for v in (self._interval,self._out_fps,self._frames_n,self._dur_h,self._dur_m):
            v.trace_add("write", lambda *_: self._update_estimate())
        self._limit_mode.trace_add("write", lambda *_: self._update_estimate())

    def _save_frames_changed(self):
        st = "normal" if self._save_frames.get() else "disabled"
        self._frames_subdir_e.config(state=st)
        self._frame_fmt_cb.config(state="readonly" if self._save_frames.get() else "disabled")

    # ── TAB Image ─────────────────────────────────────────────────────────────
    def _build_tab_image(self, tab):
        tab.columnconfigure(1, weight=1); r = 0

        self._sep(tab,r,"Exposure"); r += 1
        self._auto_exp = tk.BooleanVar(value=True)
        ttk.Checkbutton(tab,text="Auto exposure",variable=self._auto_exp,
                        command=self._exp_changed
                        ).grid(row=r,column=0,columnspan=2,sticky="w",padx=8); r += 1
        self._L(tab,"Exposure:",r,0)
        self._exposure = tk.IntVar(value=-5)
        self._exp_scale = ttk.Scale(tab,from_=-13,to=0,
                                     variable=self._exposure,orient="horizontal")
        self._exp_scale.grid(row=r,column=1,sticky="ew",padx=4); r += 1
        tk.Label(tab,textvariable=self._exposure,bg=BG2,fg=CYAN,font=FNM
                 ).grid(row=r,column=1,sticky="w",padx=4); r += 1

        self._sep(tab,r,"Brightness & Contrast"); r += 1
        self._auto_bc = tk.BooleanVar(value=True)
        ttk.Checkbutton(tab,text="Camera defaults",variable=self._auto_bc,
                        command=self._exp_changed
                        ).grid(row=r,column=0,columnspan=2,sticky="w",padx=8); r += 1
        self._L(tab,"Brightness:",r,0)
        self._brightness = tk.IntVar(value=128)
        self._br_scale = ttk.Scale(tab,from_=0,to=255,variable=self._brightness,
                                    orient="horizontal")
        self._br_scale.grid(row=r,column=1,sticky="ew",padx=4); r += 1
        self._L(tab,"Contrast:",r,0)
        self._contrast = tk.IntVar(value=128)
        self._ct_scale = ttk.Scale(tab,from_=0,to=255,variable=self._contrast,
                                    orient="horizontal")
        self._ct_scale.grid(row=r,column=1,sticky="ew",padx=4); r += 1

        self._sep(tab,r,"Transforms"); r += 1
        self._flip_h  = tk.BooleanVar(value=False)
        self._flip_v  = tk.BooleanVar(value=False)
        self._sharpen = tk.BooleanVar(value=False)
        for text,var in [("Flip horizontal",self._flip_h),
                          ("Flip vertical",self._flip_v),
                          ("Sharpen",self._sharpen)]:
            ttk.Checkbutton(tab,text=text,variable=var
                            ).grid(row=r,column=0,columnspan=2,sticky="w",padx=8); r += 1
        self._L(tab,"Rotate:",r,0)
        self._rotate = tk.IntVar(value=0)
        ttk.Combobox(tab,textvariable=self._rotate,values=[0,90,180,270],
                     state="readonly",width=6
                     ).grid(row=r,column=1,sticky="w",padx=4); r += 1
        self._exp_changed()

    def _exp_changed(self):
        self._exp_scale.config(state="disabled" if self._auto_exp.get() else "normal")
        st = "disabled" if self._auto_bc.get() else "normal"
        self._br_scale.config(state=st)
        self._ct_scale.config(state=st)

    # ── TAB Build Video ───────────────────────────────────────────────────────
    def _build_tab_build(self, tab):
        tab.columnconfigure(1, weight=1); r = 0

        self._sep(tab,r,"Source"); r += 1
        self._L(tab,"Folder:",r,0)
        sf = tk.Frame(tab, bg=BG2)
        sf.grid(row=r,column=1,sticky="ew",padx=4); r += 1
        self._bv_src = tk.StringVar()
        ttk.Entry(sf,textvariable=self._bv_src).pack(side="left",fill="x",expand=True)
        self._tbtn(sf,"…",lambda:self._bv_src.set(
            filedialog.askdirectory() or self._bv_src.get())
                   ).pack(side="left",padx=2)
        self._L(tab,"Filter:",r,0)
        self._bv_filter = tk.StringVar(value="*.jpg")
        ttk.Combobox(tab,textvariable=self._bv_filter,
                     values=["*.jpg","*.jpeg","*.png","*.bmp","*.*"],width=10
                     ).grid(row=r,column=1,sticky="w",padx=4); r += 1
        self._L(tab,"Sort:",r,0)
        self._bv_sort = tk.StringVar(value="name_asc")
        ttk.Combobox(tab,textvariable=self._bv_sort,
                     values=["name_asc","name_desc","date_asc","date_desc"],
                     state="readonly",width=12
                     ).grid(row=r,column=1,sticky="w",padx=4); r += 1
        scan_r = tk.Frame(tab, bg=BG2)
        scan_r.grid(row=r,column=0,columnspan=2,sticky="ew",padx=6,pady=2); r += 1
        self._sbtn(scan_r,"⟳ Scan Folder",CYAN,self._bv_scan).pack(side="left",padx=2)
        self._bv_count = tk.StringVar(value="—")
        tk.Label(scan_r,textvariable=self._bv_count,bg=BG2,fg=GREEN,font=FNM
                 ).pack(side="left",padx=10)

        self._sep(tab,r,"Frame Range"); r += 1
        self._bv_all = tk.BooleanVar(value=True)
        ttk.Checkbutton(tab,text="All frames",variable=self._bv_all,
                        command=self._bv_range_changed
                        ).grid(row=r,column=0,columnspan=2,sticky="w",padx=8); r += 1
        rr = tk.Frame(tab, bg=BG2)
        rr.grid(row=r,column=0,columnspan=2,sticky="ew",padx=6,pady=2); r += 1
        self._bv_start = tk.IntVar(value=0)
        self._bv_end   = tk.IntVar(value=-1)
        tk.Label(rr,text="From:",bg=BG2,fg=FGD,font=FN).pack(side="left")
        self._bv_start_sp = ttk.Spinbox(rr,from_=0,to=99999,
                                         textvariable=self._bv_start,width=7)
        self._bv_start_sp.pack(side="left",padx=4)
        tk.Label(rr,text="To:",bg=BG2,fg=FGD,font=FN).pack(side="left")
        self._bv_end_sp = ttk.Spinbox(rr,from_=-1,to=99999,
                                       textvariable=self._bv_end,width=7)
        self._bv_end_sp.pack(side="left",padx=4)
        tk.Label(rr,text="(−1=last)",bg=BG2,fg=FGX,font=FNS).pack(side="left")
        self._bv_range_changed()

        self._bv_reverse = tk.BooleanVar(value=False)
        ttk.Checkbutton(tab,text="Reverse order",variable=self._bv_reverse
                        ).grid(row=r,column=0,columnspan=2,sticky="w",padx=8); r += 1
        self._L(tab,"Repeat ×:",r,0)
        self._bv_dup = tk.IntVar(value=1)
        ttk.Spinbox(tab,from_=1,to=60,textvariable=self._bv_dup,width=5
                    ).grid(row=r,column=1,sticky="w",padx=4); r += 1

        self._sep(tab,r,"Video"); r += 1
        self._L(tab,"FPS:",r,0)
        self._bv_fps = tk.DoubleVar(value=24)
        ttk.Combobox(tab,textvariable=self._bv_fps,
                     values=[1,2,5,6,10,12,15,24,25,30,60],width=6
                     ).grid(row=r,column=1,sticky="w",padx=4); r += 1
        self._L(tab,"Codec:",r,0)
        self._bv_codec = tk.StringVar(value="MP4V · mp4")
        ttk.Combobox(tab,textvariable=self._bv_codec,
                     values=list(CODECS.keys()),state="readonly",width=14
                     ).grid(row=r,column=1,sticky="w",padx=4); r += 1
        self._L(tab,"Scale:",r,0)
        self._bv_scale = tk.StringVar(value="Original")
        ttk.Combobox(tab,textvariable=self._bv_scale,
                     values=SCALE_MODES,state="readonly",width=16
                     ).grid(row=r,column=1,sticky="w",padx=4); r += 1
        whr = tk.Frame(tab, bg=BG2)
        whr.grid(row=r,column=0,columnspan=2,sticky="ew",padx=6); r += 1
        self._bv_tw = tk.IntVar(value=1280)
        self._bv_th = tk.IntVar(value=720)
        for lbl,var in [("W:",self._bv_tw),("H:",self._bv_th)]:
            tk.Label(whr,text=lbl,bg=BG2,fg=FGD,font=FN).pack(side="left",padx=2)
            ttk.Spinbox(whr,from_=64,to=7680,textvariable=var,
                        width=6).pack(side="left",padx=2)

        self._sep(tab,r,"Transition"); r += 1
        self._bv_trans = tk.StringVar(value="none")
        for val,lbl in [("none","None"),("crossfade","Cross-fade")]:
            tk.Radiobutton(tab,text=lbl,variable=self._bv_trans,value=val,
                           bg=BG2,fg=FG,selectcolor=BG3,activebackground=BG2
                           ).grid(row=r,column=0,columnspan=2,sticky="w",padx=8); r += 1
        self._L(tab,"Blend frames:",r,0)
        self._bv_xfade = tk.IntVar(value=5)
        ttk.Spinbox(tab,from_=1,to=60,textvariable=self._bv_xfade,width=5
                    ).grid(row=r,column=1,sticky="w",padx=4); r += 1
        self._bv_ts = tk.BooleanVar(value=False)
        ttk.Checkbutton(tab,text="Timestamp overlay",variable=self._bv_ts
                        ).grid(row=r,column=0,columnspan=2,sticky="w",padx=8); r += 1
        self._L(tab,"Text color:",r,0)
        self._bv_ts_col = tk.StringVar(value="white")
        ttk.Combobox(tab,textvariable=self._bv_ts_col,
                     values=["white","cyan","yellow"],state="readonly",width=8
                     ).grid(row=r,column=1,sticky="w",padx=4); r += 1

        self._sep(tab,r,"Output"); r += 1
        self._L(tab,"Save to:",r,0)
        op = tk.Frame(tab, bg=BG2)
        op.grid(row=r,column=1,sticky="ew",padx=4); r += 1
        self._bv_out = tk.StringVar(value=os.path.expanduser("~\\Videos\\timelapse.mp4"))
        ttk.Entry(op,textvariable=self._bv_out).pack(side="left",fill="x",expand=True)
        self._tbtn(op,"…",lambda:self._bv_out.set(
            filedialog.asksaveasfilename(defaultextension=".mp4",
                filetypes=[("MP4","*.mp4"),("AVI","*.avi"),("All","*.*")]
            ) or self._bv_out.get())).pack(side="left",padx=2)

        cr = tk.Frame(tab, bg=BG2)
        cr.grid(row=r,column=0,columnspan=2,sticky="ew",padx=6,pady=(8,2)); r += 1
        self._bv_btn_build  = self._sbtn(cr,"▶  Build Video",GREEN,self._bv_start_build)
        self._bv_btn_cancel = self._sbtn(cr,"■  Cancel",     RED,  self._bv_cancel)
        self._bv_btn_build.pack(side="left",padx=4)
        self._bv_btn_cancel.pack(side="left",padx=4)
        self._bv_btn_cancel.config(state="disabled")

        self._bv_pb_var = tk.IntVar(value=0)
        ttk.Progressbar(tab,variable=self._bv_pb_var,maximum=100,
                        style="Horizontal.TProgressbar"
                        ).grid(row=r,column=0,columnspan=2,sticky="ew",padx=6,pady=2); r += 1

        lf = tk.Frame(tab, bg=BG3, bd=1, relief="solid")
        lf.grid(row=r,column=0,columnspan=2,sticky="nsew",padx=6,pady=(2,4))
        tab.rowconfigure(r, weight=1)
        lf.rowconfigure(0,weight=1); lf.columnconfigure(0,weight=1)
        self._bv_log = tk.Text(lf,bg=BG3,fg=CYAN,font=FNM,height=5,
                                state="disabled",wrap="word",
                                bd=0,highlightthickness=0)
        self._bv_log.grid(row=0,column=0,sticky="nsew")
        sb2 = ttk.Scrollbar(lf,command=self._bv_log.yview)
        sb2.grid(row=0,column=1,sticky="ns")
        self._bv_log.config(yscrollcommand=sb2.set)

    def _bv_range_changed(self):
        st = "disabled" if self._bv_all.get() else "normal"
        self._bv_start_sp.config(state=st)
        self._bv_end_sp.config(state=st)

    def _bv_log_add(self, msg):
        self._bv_log.config(state="normal")
        self._bv_log.insert("end", msg+"\n")
        self._bv_log.see("end")
        self._bv_log.config(state="disabled")

    def _bv_log_clear(self):
        self._bv_log.config(state="normal")
        self._bv_log.delete("1.0","end")
        self._bv_log.config(state="disabled")

    # ── Right panel (preview + stats) ─────────────────────────────────────────
    def _build_right(self, parent):
        rf = ttk.Frame(parent)
        rf.grid(row=0,column=1,sticky="nsew")
        rf.columnconfigure(0,weight=1)
        rf.rowconfigure(0,weight=1)

        plf = ttk.LabelFrame(rf, text="Preview")
        plf.grid(row=0,column=0,sticky="nsew",pady=(0,6))
        plf.rowconfigure(0,weight=1); plf.columnconfigure(0,weight=1)
        self._canvas = tk.Canvas(plf,bg="#0a0812",highlightthickness=0)
        self._canvas.grid(row=0,column=0,sticky="nsew",padx=2,pady=2)
        self._draw_idle()

        slf = ttk.LabelFrame(rf, text="Session")
        slf.grid(row=1,column=0,sticky="ew")
        slf.columnconfigure(tuple(range(6)),weight=1)
        self._sv_frames  = tk.StringVar(value="0")
        self._sv_skip    = tk.StringVar(value="0")
        self._sv_elapsed = tk.StringVar(value="00:00:00")
        self._sv_next    = tk.StringVar(value="—")
        self._sv_size    = tk.StringVar(value="—")
        self._sv_state   = tk.StringVar(value="IDLE")
        for col,(lbl,var) in enumerate([("FRAMES",self._sv_frames),
                ("SKIPPED",self._sv_skip),("ELAPSED",self._sv_elapsed),
                ("NEXT IN",self._sv_next),("FILE",self._sv_size),
                ("STATE",self._sv_state)]):
            tk.Label(slf,text=lbl,bg=BG2,fg=FGD,font=FNS
                     ).grid(row=0,column=col,padx=6,pady=(4,0))
            tk.Label(slf,textvariable=var,bg=BG2,fg=CYAN,font=FNM
                     ).grid(row=1,column=col,padx=6,pady=(0,5))

    # ── statusbar ─────────────────────────────────────────────────────────────
    def _build_statusbar(self):
        sb = tk.Frame(self, bg=BG3)
        sb.grid(row=2,column=0,sticky="ew")
        sb.columnconfigure(0,weight=1)
        self._status = tk.StringVar(value="Ready. Click ⟳ Scan USB to detect camera.")
        tk.Label(sb,textvariable=self._status,bg=BG3,fg=FGD,font=FNS,
                 anchor="w").grid(row=0,column=0,sticky="ew",padx=8,pady=2)
        self._pb_var = tk.IntVar(value=0)
        ttk.Progressbar(sb,variable=self._pb_var,maximum=100,length=160,
                        style="Horizontal.TProgressbar"
                        ).grid(row=0,column=1,padx=8,pady=2)

    # ── widget helpers ────────────────────────────────────────────────────────
    def _L(self, p, text, row, col):
        tk.Label(p,text=text,bg=BG2,fg=FGD,font=FN,anchor="e"
                 ).grid(row=row,column=col,sticky="e",padx=(6,2),pady=2)

    def _sep(self, p, row, label=""):
        tk.Label(p,text=f"── {label} ──" if label else "──",
                 bg=BG2,fg=BORDER,font=FNS
                 ).grid(row=row,column=0,columnspan=2,sticky="w",padx=6,pady=(6,2))

    def _sbtn(self, p, text, color, cmd):
        return tk.Button(p,text=text,bg=BG3,fg=color,font=FN,
                         activebackground=BG,activeforeground=color,
                         relief="flat",padx=8,pady=3,cursor="hand2",
                         command=cmd,bd=1,highlightbackground=BORDER)

    def _tbtn(self, p, text, cmd):
        return tk.Button(p,text=text,bg=BG3,fg=CYAN,font=FNS,
                         activebackground=BG,activeforeground=CYAN,
                         relief="flat",padx=5,pady=1,cursor="hand2",
                         command=cmd,bd=0)

    # ── canvas ────────────────────────────────────────────────────────────────
    def _draw_idle(self):
        self._canvas.update_idletasks()
        w = max(self._canvas.winfo_width(),400)
        h = max(self._canvas.winfo_height(),280)
        self._canvas.delete("all")
        self._canvas.create_rectangle(0,0,w,h,fill="#0a0812",outline="")
        self._canvas.create_text(w//2,h//2-16,text="🌱",
                                  font=("Segoe UI Emoji",38),fill="#221535")
        self._canvas.create_text(w//2,h//2+24,text="PlantCam",
                                  font=("Segoe UI",16,"bold"),fill="#2a1a40")
        self._canvas.create_text(w//2,h//2+46,text="Press ▶ Start to begin",
                                  font=FN,fill="#3a2558")

    def _show_frame(self, frame: np.ndarray):
        self._canvas.update_idletasks()
        cw = self._canvas.winfo_width()
        ch = self._canvas.winfo_height()
        if cw < 10 or ch < 10:
            return
        fh, fw = frame.shape[:2]
        s = min(cw/fw, ch/fh)
        nw, nh = int(fw*s), int(fh*s)
        rgb = cv2.cvtColor(cv2.resize(frame,(nw,nh)), cv2.COLOR_BGR2RGB)
        img = ImageTk.PhotoImage(Image.fromarray(rgb))
        x0, y0 = (cw-nw)//2, (ch-nh)//2
        self._canvas.delete("all")
        self._canvas.create_rectangle(0,0,cw,ch,fill="#0a0812",outline="")
        self._canvas.create_image(x0,y0,anchor="nw",image=img)
        self._canvas._img = img
        if self._running:
            self._canvas.create_text(8,8,anchor="nw",
                text=f"● REC  {self._sv_frames.get()} frames",
                font=FNM,fill=RED)

    # ── scanning ──────────────────────────────────────────────────────────────
    def _start_scan(self):
        self._scan_status.set("Scanning…")
        self._btn_scan.config(state="disabled")
        self._pb_var.set(0)
        threading.Thread(target=self._do_scan, daemon=True).start()

    def _do_scan(self):
        def prog(i, n):
            pct = int(i / n * 100)
            self.after(0, lambda p=pct: (
                self._pb_var.set(p),
                self._scan_pb.config(value=p)))
        cams = scan_cameras(prog)
        self.after(0, lambda: self._scan_done(cams))

    def _scan_done(self, cams):
        self._cameras = cams
        self._btn_scan.config(state="normal")
        self._pb_var.set(100)
        if cams:
            self._cam_cb["values"] = [cam_label(c) for c in cams]
            self._cam_cb.current(0)
            self._scan_status.set(f"Found {len(cams)} camera(s).")
            self._btn_start.config(state="normal")
            self._status.set(f"Found {len(cams)} camera(s). Configure and press ▶ Start.")
        else:
            self._cam_cb["values"] = []
            self._cam_var.set("")
            self._scan_status.set(
                "No cameras found via OpenCV.\n"
                "Try FFmpeg method, or enable Manual Index Override.")
            self._btn_start.config(state="normal")
            self._status.set("No camera detected. Try FFmpeg mode or manual index.")

    # ── connection helpers ────────────────────────────────────────────────────
    def _conn_changed(self):
        is_ff = self._conn.get() == "ffmpeg"
        if is_ff:
            self._cv_panel.grid_remove()
            self._ff_panel.grid()
            self._ff_status.set(
                "✔ ffmpeg found. Click ⟳ to list devices." if ffmpeg_ok()
                else "⚠ ffmpeg not found in PATH or script folder.")
        else:
            self._ff_panel.grid_remove()
            self._cv_panel.grid()

    def _manual_changed(self):
        en = self._manual_var.get()
        self._manual_idx_sp.config(state="normal" if en else "disabled")
        self._manual_be_cb.config(state="readonly" if en else "disabled")

    def _ff_list_devices(self):
        self._ff_status.set("Querying DirectShow…")
        self.update_idletasks()
        devs = list_dshow_devices()
        if devs:
            self._ff_dev_cb["values"] = devs
            self._ff_dev_cb.current(0)
            self._ff_status.set(f"Found {len(devs)} device(s). Select your SQ11.")
        else:
            self._ff_status.set("No DirectShow video devices found.")

    def _get_cam_info(self) -> dict | None:
        if self._conn.get() == "ffmpeg":
            dev = self._ff_dev.get().strip()
            return (dict(use_ffmpeg=True, ffmpeg_device=dev,
                         cap_width=self._ff_w.get(), cap_height=self._ff_h.get())
                    if dev else None)
        if self._manual_var.get():
            be  = self._manual_be.get()
            bid = cv2.CAP_MSMF if be == "MSMF" else cv2.CAP_DSHOW
            w,h = self._get_res()
            return dict(use_ffmpeg=False, cam_index=self._manual_idx.get(),
                        cam_backend=bid, cam_backend_name=be,
                        cap_width=w, cap_height=h)
        sel = self._cam_cb.current()
        if sel < 0 or not self._cameras:
            return None
        c   = self._cameras[sel]
        w,h = self._get_res()
        return dict(use_ffmpeg=False, cam_index=c["index"],
                    cam_backend=c["backend_id"], cam_backend_name=c["backend_name"],
                    cap_width=w, cap_height=h)

    def _get_res(self):
        try:
            w,h = self._res_var.get().replace("×","x").split("x")
            return int(w), int(h)
        except Exception:
            return 640, 480

    # ── live preview ──────────────────────────────────────────────────────────
    def _toggle_preview(self):
        if self._prev_running:
            self._prev_running = False
            self._prev_btn.config(text="▶  Live Preview")
            if self._prev_after: self.after_cancel(self._prev_after)
            if self._prev_cap:   self._prev_cap.release(); self._prev_cap = None
            self._draw_idle()
            return

        info = self._get_cam_info()
        if not info:
            messagebox.showwarning("PlantCam",
                "No camera selected.\n\n"
                "• OpenCV: scan first (or enable Manual Index)\n"
                "• FFmpeg: click ⟳ to list devices and select one")
            return

        if info["use_ffmpeg"]:
            if not ffmpeg_ok():
                messagebox.showerror("PlantCam","ffmpeg not found."); return
            cap = FFmpegCapture(info["ffmpeg_device"],
                                info["cap_width"], info["cap_height"], fps=15)
            time.sleep(0.7)
        else:
            cap = _open_cap(info["cam_index"], info["cam_backend"])

        if not cap or not cap.isOpened():
            messagebox.showerror("PlantCam",
                "Could not open camera for preview.\n"
                "Check the connection, or try the FFmpeg method."); return

        self._prev_cap     = cap
        self._prev_running = True
        self._prev_btn.config(text="⏹  Stop Preview")
        self._prev_poll()

    def _prev_poll(self):
        if not self._prev_running: return
        if self._prev_cap:
            ok, f = self._prev_cap.read()
            if ok and f is not None: self._show_frame(f)
        self._prev_after = self.after(66, self._prev_poll)

    # ── Start / Pause / Stop ──────────────────────────────────────────────────
    def _on_start(self):
        info = self._get_cam_info()
        if not info:
            messagebox.showwarning("PlantCam",
                "No camera selected.\n\n"
                "• OpenCV: scan first (or enable Manual Index)\n"
                "• FFmpeg: click ⟳ to list devices and select one")
            return
        if info["use_ffmpeg"] and not ffmpeg_ok():
            messagebox.showerror("PlantCam",
                "ffmpeg not found. Install it or place ffmpeg.exe next to this script.")
            return
        out = self._make_out_path()
        if not out: return
        if self._prev_running: self._toggle_preview()

        settings = {
            **info,
            "interval_sec":  self._interval.get(),
            "frame_limit":   self._calc_limit(),
            "output_fps":    self._out_fps.get(),
            "output_path":   out,
            "auto_exposure": self._auto_exp.get(),
            "exposure":      self._exposure.get(),
            "auto_bc":       self._auto_bc.get(),
            "brightness":    self._brightness.get(),
            "contrast":      self._contrast.get(),
            "rotate":        self._rotate.get(),
            "flip_h":        self._flip_h.get(),
            "flip_v":        self._flip_v.get(),
            "sharpen":       self._sharpen.get(),
            "warmup":        self._warmup_var.get(),
            "skip_dark":     self._skip_dark.get(),
            "dark_thr":      self._dark_thr.get(),
            "save_frames":   self._save_frames.get(),
            "frame_fmt":     self._frame_fmt.get(),
            "frames_dir":    os.path.join(os.path.dirname(out),
                                          self._frames_subdir.get()),
        }

        self._engine  = TimelapseEngine(settings, self._pq, self._on_engine_status)
        self._running = True; self._paused = False
        self._engine.start()
        self._btn_start.config(state="disabled")
        self._btn_pause.config(state="normal",text="⏸  Pause")
        self._btn_stop.config(state="normal")
        self._sv_state.set("REC")
        self._status.set(f"Recording → {os.path.basename(out)}")
        self._preview_pump()
        self._size_poll(out)

    def _on_pause(self):
        if not self._engine: return
        if self._paused:
            self._engine.resume(); self._paused = False
            self._btn_pause.config(text="⏸  Pause")
            self._sv_state.set("REC")
        else:
            self._engine.pause(); self._paused = True
            self._btn_pause.config(text="▶  Resume")
            self._sv_state.set("PAUSED")

    def _on_stop(self):
        if self._engine: self._engine.stop()
        self._running = False; self._paused = False
        self._sv_state.set("STOPPED"); self._sv_next.set("—")
        self._btn_start.config(state="normal")
        self._btn_pause.config(state="disabled")
        self._btn_stop.config(state="disabled")

    # ── engine status ─────────────────────────────────────────────────────────
    def _on_engine_status(self, d: dict):
        self.after(0, lambda: self._apply_status(d))

    def _apply_status(self, d: dict):
        self._status.set(d.get("msg",""))
        if "frames"  in d: self._sv_frames.set(str(d["frames"]))
        if "skipped" in d: self._sv_skip.set(str(d["skipped"]))
        if "elapsed" in d:
            e = int(d["elapsed"])
            self._sv_elapsed.set(f"{e//3600:02d}:{(e%3600)//60:02d}:{e%60:02d}")
        if "countdown" in d: self._sv_next.set(f"{d['countdown']:.0f}s")
        state = d.get("state","")
        if state in ("done","error","stopped"):
            self._running = False
            self._btn_start.config(state="normal")
            self._btn_pause.config(state="disabled")
            self._btn_stop.config(state="disabled")
            self._sv_state.set(state.upper()); self._sv_next.set("—")
            fdir = d.get("frames_dir","")
            if state == "done":
                if fdir and os.path.isdir(fdir):
                    self._bv_src.set(fdir)
                    self._bv_out.set(os.path.join(os.path.dirname(fdir),
                                                   "timelapse_compiled.mp4"))
                    self._nb.select(4)
                    self._bv_log_clear()
                    self._bv_log_add(f"Frames in: {fdir}")
                    self._bv_log_add("Click ⟳ Scan Folder then ▶ Build Video.")
                messagebox.showinfo("PlantCam", d.get("msg","Done."))
            elif state == "error":
                messagebox.showerror("PlantCam — Error", d.get("msg","Unknown error."))

    def _preview_pump(self):
        if not self._running: return
        try:
            f = self._pq.get_nowait()
            self._show_frame(f)
        except queue.Empty: pass
        self.after(80, self._preview_pump)

    def _size_poll(self, path):
        if not self._running: return
        try:
            sz = os.path.getsize(path)
            self._sv_size.set(f"{sz/1024/1024:.1f}MB" if sz>1e6 else f"{sz//1024}KB")
        except Exception: pass
        self.after(2000, lambda: self._size_poll(path))

    # ── output path ───────────────────────────────────────────────────────────
    def _make_out_path(self) -> str | None:
        d = self._out_dir.get()
        try: os.makedirs(d, exist_ok=True)
        except Exception as e:
            messagebox.showerror("PlantCam",f"Cannot create folder:\n{e}"); return None
        now  = datetime.datetime.now()
        name = self._out_name.get()
        name = name.replace("{date}", now.strftime("%Y%m%d"))
        name = name.replace("{time}", now.strftime("%H%M%S"))
        if not name.endswith(".mp4"): name += ".mp4"
        return os.path.join(d, name)

    # ── limit calc ────────────────────────────────────────────────────────────
    def _calc_limit(self) -> int:
        mode = self._limit_mode.get()
        iv   = max(0.5, self._interval.get())
        if mode == "frames":   return self._frames_n.get()
        if mode == "duration":
            return max(1, int((self._dur_h.get()*3600+self._dur_m.get()*60)/iv))
        if mode == "schedule":
            try:
                now = datetime.datetime.now()
                st  = datetime.datetime.strptime(self._sched_stop.get(),"%H:%M")
                stop= now.replace(hour=st.hour,minute=st.minute,second=0,microsecond=0)
                if stop <= now: stop += datetime.timedelta(days=1)
                return max(1, int((stop-now).total_seconds()/iv))
            except Exception: return 0
        return 0

    # ── estimate ──────────────────────────────────────────────────────────────
    def _update_estimate(self):
        # Guard: Output tab may not be built yet during __init__
        if not hasattr(self, "_est_lbl") or not hasattr(self, "_out_fps"):
            return
        try:
            mode = self._limit_mode.get()
            fps  = max(1, int(self._out_fps.get()))
            iv   = max(0.5, float(self._interval.get()))
            if mode == "frames":
                n = self._frames_n.get()
            elif mode == "duration":
                n = max(1, int((self._dur_h.get()*3600+self._dur_m.get()*60)/iv))
            else:
                self._est_lbl.config(text="—"); return
            def fmt(s):
                h,r=divmod(int(s),3600); m,s=divmod(r,60)
                return f"{h:02d}h {m:02d}m {s:02d}s"
            self._est_lbl.config(
                text=f"Real: {fmt(n*iv)}  →  Video: {fmt(n/fps)}  ({n} frames @ {fps}fps)")
        except Exception:
            self._est_lbl.config(text="—")

    # ── Build Video ───────────────────────────────────────────────────────────
    def _bv_scan(self):
        folder = self._bv_src.get().strip()
        if not os.path.isdir(folder):
            messagebox.showwarning("PlantCam","Select a valid source folder."); return
        paths = _list_images(folder,self._bv_filter.get(),self._bv_sort.get())
        n = len(paths)
        self._bv_count.set(f"{n} image(s)")
        if n:
            self._bv_start.set(0); self._bv_end.set(n-1)
            self._bv_log_clear()
            self._bv_log_add(f"Folder: {folder}")
            self._bv_log_add(f"Filter: {self._bv_filter.get()}")
            self._bv_log_add(f"Found : {n} image(s)")
            self._bv_log_add(f"First : {os.path.basename(paths[0])}")
            self._bv_log_add(f"Last  : {os.path.basename(paths[-1])}")

    def _bv_start_build(self):
        folder = self._bv_src.get().strip()
        if not os.path.isdir(folder):
            messagebox.showwarning("PlantCam","Select a valid source folder."); return
        out = self._bv_out.get().strip()
        if not out:
            messagebox.showwarning("PlantCam","Set an output file path."); return
        s = dict(folder=folder, filter=self._bv_filter.get(),
                 sort=self._bv_sort.get(),
                 frame_start=0 if self._bv_all.get() else self._bv_start.get(),
                 frame_end  =-1 if self._bv_all.get() else self._bv_end.get(),
                 reverse    =self._bv_reverse.get(),
                 duplicate  =self._bv_dup.get(),
                 fps        =self._bv_fps.get(),
                 codec      =self._bv_codec.get(),
                 scale_mode =self._bv_scale.get(),
                 tw=self._bv_tw.get(), th=self._bv_th.get(),
                 transition =self._bv_trans.get(),
                 crossfade_n=self._bv_xfade.get(),
                 timestamp  =self._bv_ts.get(),
                 ts_color   =self._bv_ts_col.get(),
                 output_path=out)
        self._bv_log_clear(); self._bv_pb_var.set(0)
        self._bv_btn_build.config(state="disabled")
        self._bv_btn_cancel.config(state="normal")
        def prog(cur,tot):
            self.after(0,lambda:self._bv_pb_var.set(int(cur/tot*100) if tot else 0))
        def log(msg): self.after(0,lambda m=msg:self._bv_log_add(m))
        def done(ok,msg): self.after(0,lambda:self._bv_done(ok,msg))
        self._joiner = ImageJoiner(s,prog,log,done)
        self._joiner.start()

    def _bv_cancel(self):
        if self._joiner: self._joiner.stop()

    def _bv_done(self, ok, msg):
        self._bv_btn_build.config(state="normal")
        self._bv_btn_cancel.config(state="disabled")
        self._bv_pb_var.set(100 if ok else 0)
        self._bv_log_add(("✔ " if ok else "✘ ")+msg)
        (messagebox.showinfo if ok else messagebox.showwarning)("PlantCam – Build Video",msg)

    # ── presets ───────────────────────────────────────────────────────────────
    def _preset_path(self):
        return os.path.join(os.path.dirname(os.path.abspath(__file__)),self.PRESET_FILE)

    def _preset_db(self) -> dict:
        try:
            with open(self._preset_path(),encoding="utf-8") as f: return json.load(f)
        except Exception: return {}

    def _preset_write(self, db):
        try:
            with open(self._preset_path(),"w",encoding="utf-8") as f:
                json.dump(db,f,indent=2)
        except Exception: pass

    def _preset_refresh(self):
        self._preset_cb["values"] = list(self._preset_db().keys())

    def _collect(self) -> dict:
        return dict(interval=self._interval.get(),
                    limit_mode=self._limit_mode.get(),
                    frames_n=self._frames_n.get(),
                    dur_h=self._dur_h.get(), dur_m=self._dur_m.get(),
                    sched_start=self._sched_start.get(),
                    sched_stop=self._sched_stop.get(),
                    skip_dark=self._skip_dark.get(), dark_thr=self._dark_thr.get(),
                    out_fps=self._out_fps.get(), res=self._res_var.get(),
                    warmup=self._warmup_var.get(),
                    auto_exp=self._auto_exp.get(), exposure=self._exposure.get(),
                    auto_bc=self._auto_bc.get(),
                    brightness=self._brightness.get(), contrast=self._contrast.get(),
                    flip_h=self._flip_h.get(), flip_v=self._flip_v.get(),
                    sharpen=self._sharpen.get(), rotate=self._rotate.get(),
                    out_dir=self._out_dir.get(), out_name=self._out_name.get(),
                    save_frames=self._save_frames.get(),
                    frame_fmt=self._frame_fmt.get(),
                    frames_subdir=self._frames_subdir.get())

    def _apply(self, s: dict):
        def sv(var,key,default):
            try: var.set(s.get(key,default))
            except Exception: pass
        sv(self._interval,   "interval",   10.0)
        self._limit_mode.set(s.get("limit_mode","unlimited"))
        sv(self._frames_n,   "frames_n",   100)
        sv(self._dur_h,      "dur_h",        1)
        sv(self._dur_m,      "dur_m",        0)
        sv(self._sched_start,"sched_start","06:00")
        sv(self._sched_stop, "sched_stop", "20:00")
        sv(self._skip_dark,  "skip_dark",  False)
        sv(self._dark_thr,   "dark_thr",    20)
        sv(self._out_fps,    "out_fps",     24)
        sv(self._res_var,    "res",      "640×480")
        sv(self._warmup_var, "warmup",      4)
        sv(self._auto_exp,   "auto_exp",  True)
        sv(self._exposure,   "exposure",   -5)
        sv(self._auto_bc,    "auto_bc",   True)
        sv(self._brightness, "brightness", 128)
        sv(self._contrast,   "contrast",   128)
        sv(self._flip_h,     "flip_h",    False)
        sv(self._flip_v,     "flip_v",    False)
        sv(self._sharpen,    "sharpen",   False)
        sv(self._rotate,     "rotate",      0)
        sv(self._out_dir,    "out_dir",   os.path.expanduser("~\\Videos"))
        sv(self._out_name,   "out_name",  "plantcam_{date}_{time}")
        sv(self._save_frames,"save_frames",False)
        sv(self._frame_fmt,  "frame_fmt", "jpg")
        sv(self._frames_subdir,"frames_subdir","frames")
        self._limit_changed()
        self._exp_changed()
        self._save_frames_changed()
        self._update_estimate()

    def _set_defaults(self): self._apply({})

    def _preset_save(self):
        name = self._preset_var.get().strip()
        if not name: messagebox.showwarning("PlantCam","Enter a preset name."); return
        db = self._preset_db(); db[name] = self._collect()
        self._preset_write(db); self._preset_refresh()
        self._status.set(f"Preset saved: {name}")

    def _preset_load(self):
        name = self._preset_var.get().strip()
        db   = self._preset_db()
        if name not in db: messagebox.showwarning("PlantCam",f"Not found: {name}"); return
        self._apply(db[name]); self._status.set(f"Preset loaded: {name}")

    def _preset_del(self):
        name = self._preset_var.get().strip()
        db   = self._preset_db()
        if name in db:
            del db[name]; self._preset_write(db)
            self._preset_refresh(); self._preset_var.set("")
            self._status.set(f"Preset deleted: {name}")

    # ── close ─────────────────────────────────────────────────────────────────
    def _on_close(self):
        if self._running:
            if not messagebox.askyesno("PlantCam","Recording active. Stop and exit?"):
                return
            self._on_stop(); time.sleep(0.4)
        if self._prev_running:
            self._prev_running = False
            if self._prev_cap: self._prev_cap.release()
        self.destroy()


# ═════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    app = PlantCam()
    app.mainloop()
