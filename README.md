# 🌱 PlantCam

**SQ11 / General UVC Timelapse Recorder**

A lightweight Windows desktop app for capturing long-running timelapse video from any UVC USB camera — including the SQ11 mini camera. Built with Python, OpenCV, and Tkinter.

---

## Features

- **Auto-detects UVC cameras** via OpenCV (MSMF and DirectShow backends)
- **FFmpeg fallback** — connects by device friendly-name when OpenCV can't open the camera
- **Manual index override** for edge cases
- **Live preview** in both OpenCV and FFmpeg modes
- **Configurable capture interval** — from 0.5 s to 1 hour, with quick-set buttons
- **Frame limit modes** — unlimited, frame count, duration, or daily schedule window
- **Dark frame skip** — discards frames below a brightness threshold (night / lens cap)
- **Per-frame image saving** — JPEG or PNG alongside the video file
- **Image adjustments** — exposure, brightness, contrast, flip, rotate, sharpen
- **Build Video tab** — compile a folder of saved frames into video with crossfade transitions, timestamp overlay, scale modes, and codec choice
- **Presets** — save/load named setting profiles to JSON
- **Duration estimator** — shows real-world recording time vs. output video length
- Kenguru dark purple/cyan theme

---

## Requirements

- Windows 10 / 11
- Python 3.11+
- A UVC USB camera (SQ11, or any camera that appears in Device Manager as "USB Video Device" / "General UVC")

### Python packages

```
pip install opencv-python pillow numpy
```

### Optional — FFmpeg fallback

If OpenCV cannot open your camera, PlantCam can fall back to **ffmpeg** via DirectShow.  
Download a static Windows build from https://ffmpeg.org/download.html and either:

- Add `ffmpeg.exe` to your system `PATH`, or
- Place `ffmpeg.exe` in the same folder as `plantcam.py`

---

## Installation

```bash
git clone https://github.com/YOUR_USERNAME/plantcam.git
cd plantcam
pip install -r requirements.txt
python plantcam.py
```

---

## Usage

### Camera connection

| Method | When to use |
|--------|-------------|
| **OpenCV (MSMF / DSHOW)** | Default. Works for most UVC cameras. Click **⟳ Scan USB** to auto-detect. |
| **Manual index override** | If scan misses your camera, tick the checkbox and enter the index (0, 1, 2…) manually. |
| **FFmpeg (DirectShow)** | Last resort. Click **⟳** to list devices by name and select the SQ11. Requires `ffmpeg.exe`. |

### Workflow

1. Click **⟳ Scan USB** → camera appears in the dropdown
2. Set capture **interval** (Capture tab)
3. Set output **folder and filename** (Output tab)
4. Optionally enable **Save individual frames** to keep each JPEG for later re-editing
5. Press **▶ Start**
6. When done, press **■ Stop** — if frames were saved, the app switches to the **🎬 Build Video** tab automatically

### Build Video

The Build Video tab compiles a folder of JPEG/PNG frames into an MP4 or AVI:

- Sort by name or date, restrict to a frame range
- Choose FPS, codec, scale mode (original / letterbox / crop / stretch / custom)
- Optional crossfade transition between frames
- Optional timestamp overlay (reads file modification time)

---

## Packaging (standalone .exe)

```bash
pip install pyinstaller
pyinstaller --onefile --windowed --name PlantCam ^
  --collect-all cv2 ^
  --collect-all PIL ^
  --collect-all numpy ^
  --hidden-import tkinter ^
  --hidden-import tkinter.ttk ^
  --hidden-import PIL._imaging ^
  --hidden-import PIL.ImageTk ^
  plantcam.py
```

To bundle ffmpeg into the exe:

```bash
pyinstaller ... --add-binary ffmpeg.exe;. plantcam.py
```

Output: `dist\PlantCam.exe` (~80–120 MB due to OpenCV DLLs).

---

## Camera notes

### SQ11 / General UVC

The SQ11 appears in Device Manager as **"General UVC"** or **"USB2.0 PC CAMERA"**.  
Key rules that make it work:

- **Do not set FOURCC** — UVC cameras negotiate the stream format automatically. Forcing MJPG breaks them.
- **MSMF first** — Windows Media Foundation is what the Windows Camera app uses, so UVC devices are guaranteed to respond there.
- **Warmup delay** — UVC devices need ~250 ms after `cap.open()` before frames arrive. PlantCam adds this automatically.

If the camera still isn't detected, try:

1. Unplug and replug the USB cable
2. Use **Manual index override** (try indices 0, 1, 2)
3. Switch to **FFmpeg mode** and click ⟳ to list devices

### Other UVC cameras

Any camera that registers as a UVC device in Windows Device Manager should work. Tested device classes: SQ11, ELP BL-170, generic webcams.

---

## File structure

```
plantcam/
├── plantcam.py          # Main application (single-file)
├── requirements.txt
├── README.md
├── LICENSE
├── CHANGELOG.md
└── .gitignore
```

Presets are saved to `plantcam_presets.json` in the same folder as the script.

---

## License

MIT — see [LICENSE](LICENSE)
