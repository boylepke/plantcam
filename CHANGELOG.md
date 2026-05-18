# Changelog

All notable changes to PlantCam are documented here.

---

## [1.0.0] — 2025

### Initial release

**Camera**
- Auto-scan for UVC cameras via OpenCV (MSMF → DSHOW, no FOURCC override)
- FFmpeg DirectShow fallback — connect by device friendly-name
- Manual camera index override with backend selector
- Live preview in both OpenCV and FFmpeg modes
- 250 ms warmup delay + 6-frame read retry for UVC compatibility

**Capture**
- Configurable interval (0.5 s – 3600 s) with quick-set buttons (5 s / 10 s / 30 s / 1 m / 5 m / 15 m)
- Frame limit modes: unlimited, frame count, fixed duration, daily schedule window
- Dark frame skip with adjustable brightness threshold

**Output**
- MP4 output via OpenCV VideoWriter (mp4v codec)
- `{date}` / `{time}` tokens in filename template
- Optional per-frame JPEG/PNG saving to subfolder
- Real-time file size display
- Duration estimator (real-world time → output video length)

**Image adjustments**
- Auto / manual exposure
- Auto / manual brightness and contrast
- Flip horizontal / vertical
- Rotate 0° / 90° / 180° / 270°
- Sharpen filter

**Build Video**
- Compile a folder of frames into MP4/AVI
- Sort by name or date, restrict to frame range, reverse, repeat ×N
- Scale modes: Original, Fit (letterbox), Fill (crop), Stretch, Custom W×H
- Codecs: MP4V, AVC1, XVID, MJPG
- Crossfade transition with configurable blend frame count
- Timestamp overlay (reads file modification time)
- Live progress bar and log

**Presets**
- Save / load / delete named setting profiles (JSON)
- Reset to defaults

**UX**
- Dark purple/cyan Kenguru theme
- Session stats bar (frames, skipped, elapsed, next-in, file size, state)
- Auto-switches to Build Video tab after a frame-saving session completes
