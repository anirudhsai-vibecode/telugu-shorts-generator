"""Usage: python scripts/build.py template.html voiceover_audio out.html"""
import base64
import os
import shutil
import subprocess
import sys
from pathlib import Path

REQUIRED_PLACEHOLDERS = ("__BASE__", "__AUDIO__", "__FTE__", "__FLA__")

def run(cmd: list[str], use_shell: bool = False) -> str:
    res = subprocess.run(cmd, check=True, capture_output=True, text=True, shell=use_shell)
    return res.stdout

def b64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")

def build(tpl_path: str, audio_path: str, out_path: str) -> float:
    tpl = Path(tpl_path)
    audio = Path(audio_path)
    out = Path(out_path)

    if not tpl.is_file():
        raise FileNotFoundError(f"Template not found: {tpl}")
    if not audio.is_file():
        raise FileNotFoundError(f"Audio file not found: {audio}")

    s = tpl.read_text(encoding="utf-8")
    missing = [p for p in REQUIRED_PLACEHOLDERS if p not in s]
    if missing:
        raise ValueError(f"Template is missing required placeholders: {missing}")

    font_dir = Path("node_modules/@fontsource/ramabhadra/files")
    if not font_dir.is_dir():
        print("[INFO] Installing @fontsource/ramabhadra...")
        npm_cmd = shutil.which("npm")
        if not npm_cmd:
            raise RuntimeError("npm not found in PATH.")
        run([npm_cmd, "install", "--no-audit", "--no-fund", "@fontsource/ramabhadra"], use_shell=(os.name == "nt"))

    dur = float(run([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "csv=p=0", str(audio)
    ]).strip())

    temp_mp3 = out.parent / "_temp_voice.mp3"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        run([
            "ffmpeg", "-y", "-loglevel", "error", "-i", str(audio),
            "-b:a", "80k", str(temp_mp3)
        ])
        f_telugu = font_dir / "ramabhadra-telugu-400-normal.woff2"
        f_latin = font_dir / "ramabhadra-latin-400-normal.woff2"

        replacements = {
            "__BASE__": f"{dur:.2f}",
            "__AUDIO__": b64(temp_mp3),
            "__FTE__": b64(f_telugu),
            "__FLA__": b64(f_latin),
        }
        for key, val in replacements.items():
            s = s.replace(key, val)

        out.write_text(s, encoding="utf-8")
    finally:
        if temp_mp3.exists():
            temp_mp3.unlink()

    print(f"[OK] Built {out} ({dur:.2f}s)")
    return dur

if __name__ == "__main__":
    if len(sys.argv) < 4:
        print("Usage: python scripts/build.py template.html voiceover_audio out.html")
        sys.exit(1)
    build(sys.argv[1], sys.argv[2], sys.argv[3])
