"""Fast headless HTML-canvas-to-MP4 renderer.
Usage: python render_mp4.py output/short.html input/voiceover.wav output/short.mp4 [fps]
"""
import base64
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright


def get_duration(audio_path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "csv=p=0", str(audio_path),
        ],
        text=True,
    )
    return float(out.strip())


def render(html_path: str, audio_path: str, mp4_path: str, fps: int = 24) -> None:
    """Render 9:16 canvas HTML + audio directly to MP4 using fast JPEG frame piping."""
    html = Path(html_path).resolve()
    audio = Path(audio_path).resolve()
    mp4 = Path(mp4_path).resolve()

    if not html.is_file():
        raise FileNotFoundError(f"HTML not found: {html}")
    if not audio.is_file():
        raise FileNotFoundError(f"Audio not found: {audio}")

    dur = get_duration(audio)
    total_frames = int(dur * fps)
    mp4.parent.mkdir(parents=True, exist_ok=True)

    print(f"[INFO] Fast rendering {total_frames} frames ({dur:.2f}s @ {fps} fps) -> {mp4}")

    ff_cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "image2pipe", "-vcodec", "mjpeg", "-r", str(fps), "-i", "-",
        "-i", str(audio),
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-preset", "veryfast", "-crf", "22",
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart",
        "-shortest",
        str(mp4),
    ]
    ff = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE)

    js_errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1080, "height": 1920})
        page.on("pageerror", lambda err: js_errors.append(str(err)))
        page.goto(html.as_uri(), wait_until="load")
        page.evaluate("() => document.fonts.ready")
        page.evaluate("() => { document.body.classList.add('rec'); }")

        if js_errors:
            browser.close()
            ff.stdin.close()
            ff.terminate()
            raise RuntimeError(f"JavaScript error in {html.name}: {js_errors[0]}")

        assert ff.stdin is not None
        for i in range(total_frames):
            t = i / fps
            data_url = page.evaluate(
                f"""async () => {{
                    const auEl = document.getElementById('au');
                    if (auEl) {{
                        auEl.pause();
                        auEl.currentTime = {t:.4f};
                    }}
                    if (typeof render === 'function') render();
                    else if (typeof draw === 'function') draw({t:.4f});
                    return document.getElementById('c').toDataURL('image/jpeg', 0.90);
                }}"""
            )
            jpg_bytes = base64.b64decode(data_url.split(",", 1)[1])
            ff.stdin.write(jpg_bytes)

            if (i + 1) % fps == 0 or i + 1 == total_frames:
                print(f"  Progress: {i + 1}/{total_frames} frames ({(i + 1) / total_frames * 100:.0f}%)")

        browser.close()

    ff.stdin.close()
    rc = ff.wait()
    if rc != 0:
        raise RuntimeError(f"ffmpeg exited with code {rc}")

    print(f"[DONE] Saved MP4 directly to {mp4}")


if __name__ == "__main__":
    if len(sys.argv) < 4:
        print("Usage: python render_mp4.py output/short.html input/voiceover.wav output/short.mp4 [fps]")
        sys.exit(1)
    fps_arg = int(sys.argv[4]) if len(sys.argv) > 4 else 24
    render(sys.argv[1], sys.argv[2], sys.argv[3], fps_arg)
