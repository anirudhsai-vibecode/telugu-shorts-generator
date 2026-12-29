import os
import shutil
import sys
from pathlib import Path

from dotenv import load_dotenv

import api_pool

load_dotenv()

OK = "[OK]"
FAIL = "[MISSING]"

def check_cmd(name: str, fix: str) -> bool:
    path = shutil.which(name)
    if path:
        print(f"{OK} {name} -> {path}")
        return True
    print(f"{FAIL} {name} not found in PATH. Fix: {fix}")
    return False

def check_pkg(import_name: str, pip_name: str) -> bool:
    try:
        __import__(import_name)
        print(f"{OK} Python package: {pip_name}")
        return True
    except ImportError:
        print(f"{FAIL} Python package: {pip_name}. Fix: pip install {pip_name}")
        return False

def main() -> int:
    print("=== Telugu Voiceover Shorts: Environment Check ===\n")
    all_ok = True

    print(f"{OK} Python {sys.version.split()[0]}")
    all_ok &= check_cmd("ffmpeg", "Install via 'winget install Gyan.FFmpeg' and restart terminal")
    all_ok &= check_cmd("ffprobe", "Included with ffmpeg (Gyan.FFmpeg)")
    all_ok &= check_cmd("node", "Install Node.js LTS via 'winget install OpenJS.NodeJS.LTS'")
    all_ok &= check_cmd("npm", "Included with Node.js LTS")

    all_ok &= check_pkg("google.genai", "google-genai")
    all_ok &= check_pkg("dotenv", "python-dotenv")

    try:
        __import__("playwright")
        print(f"{OK} Python package: playwright (MP4 export enabled)")
    except ImportError:
        print("[INFO] playwright not installed (optional, only needed for auto MP4 export)")

    keys = api_pool.load_api_keys()
    if keys:
        print(f"{OK} Loaded {len(keys)} Gemini API key(s) for rotation/failover")
    else:
        print(f"{FAIL} No Gemini API keys found. Set GEMINI_API_KEYS=k1,k2,... or GEMINI_API_KEY=... in .env")
        all_ok = False

    tpl = Path("assets/template.html")
    if tpl.is_file():
        print(f"{OK} Found {tpl}")
    else:
        print(f"{FAIL} Missing {tpl}")
        all_ok = False

    auto_mode = os.environ.get("AUTO_RUN", "false").strip().lower() in ("true", "1", "yes")
    print(f"[INFO] AUTO_RUN mode: {'TRUE (1 topic, fully automatic)' if auto_mode else 'FALSE (20 topics, interactive)'}")

    print("\n" + ("All required checks passed!" if all_ok else "Please fix the [MISSING] items above."))
    return 0 if all_ok else 1

if __name__ == "__main__":
    sys.exit(main())
