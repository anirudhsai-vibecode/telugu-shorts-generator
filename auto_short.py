
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import importlib.util
from pathlib import Path

from dotenv import load_dotenv

import api_pool

load_dotenv()


REQUIRED_PLACEHOLDERS = (
    "__BASE__",
    "__AUDIO__",
    "__FTE__",
    "__FLA__",
)

REQUIRED_JS_MARKERS = ("CUES", "SCENES", "SHAKE", "HOT")


# Disallowed Indic scripts.
# Only Telugu U+0C00-U+0C7F and Latin/ASCII are allowed.

DISALLOWED_SCRIPTS = [
    ("Hindi / Devanagari", re.compile(r"[\u0900-\u097F]")),
    ("Bengali", re.compile(r"[\u0980-\u09FF]")),
    ("Gurmukhi (Punjabi)", re.compile(r"[\u0A00-\u0A7F]")),
    ("Gujarati", re.compile(r"[\u0A80-\u0AFF]")),
    ("Odia", re.compile(r"[\u0B00-\u0B7F]")),
    ("Tamil", re.compile(r"[\u0B80-\u0BFF]")),
    ("Kannada", re.compile(r"[\u0C80-\u0CFF]")),
    ("Malayalam", re.compile(r"[\u0D00-\u0D7F]")),
]


def find_disallowed_scripts(text: str) -> list[str]:
    """Return any non-Telugu Indic script characters found."""

    found = []

    for name, rx in DISALLOWED_SCRIPTS:
        matches = rx.findall(text)

        if matches:
            sample = "".join(dict.fromkeys(matches))[:12]

            found.append(
                f"Found {name} characters ('{sample}'). "
                "Only Telugu script or English/Tenglish (ASCII) is allowed."
            )

    return found


def check_js_syntax_with_node(html: str) -> list[str]:
    """Extract inline script blocks and validate with node --check."""

    node_cmd = shutil.which("node")

    if not node_cmd:
        return []

    scripts = re.findall(
        r"<script(?:\s[^>]*)?>(.*?)</script>",
        html,
        flags=re.DOTALL | re.IGNORECASE,
    )

    if not scripts:
        return ["No <script> block found in generated HTML."]

    errors = []

    for idx, code in enumerate(scripts, 1):

        with tempfile.NamedTemporaryFile(
            "w",
            suffix=".js",
            encoding="utf-8",
            delete=False,
        ) as tf:

            tf.write(code)
            tmp_path = Path(tf.name)

        try:
            proc = subprocess.run(
                [node_cmd, "--check", str(tmp_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )

            if proc.returncode != 0:

                err_msg = (proc.stderr or proc.stdout).strip()
                short_err = "\n".join(err_msg.splitlines()[:5])

                errors.append(
                    f"JavaScript syntax error in <script #{idx}>:\n"
                    f"{short_err}"
                )

        finally:
            if tmp_path.exists():
                tmp_path.unlink()

    return errors


def detect_speech_segments(
    audio_path: Path,
) -> tuple[float, list[tuple[float, float]]]:
    """Return total duration and non-silent speech segments via ffmpeg."""

    dur = float(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                str(audio_path),
            ],
            text=True,
        ).strip()
    )

    proc = subprocess.run(
        [
            "ffmpeg",
            "-i",
            str(audio_path),
            "-af",
            "silencedetect=noise=-35dB:d=0.18",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    starts = [
        float(x)
        for x in re.findall(
            r"silence_start:\s*([0-9.]+)",
            proc.stderr,
        )
    ]

    ends = [
        float(x)
        for x in re.findall(
            r"silence_end:\s*([0-9.]+)",
            proc.stderr,
        )
    ]

    segments: list[tuple[float, float]] = []

    cur = 0.0

    for s, e in zip(starts, ends):

        if s - cur > 0.15:
            segments.append(
                (round(cur, 2), round(s, 2))
            )

        cur = e

    if dur - cur > 0.15:
        segments.append(
            (round(cur, 2), round(dur, 2))
        )

    if not segments:
        segments = [(0.0, round(dur, 2))]

    return dur, segments


def split_script_to_phrases(
    script_text: str,
    max_words: int = 5,
) -> list[str]:
    """Split Telugu script into short caption phrases."""

    raw_lines = [
        ln.strip()
        for ln in re.split(
            r"[\r\n।.!?,;]+",
            script_text,
        )
        if ln.strip()
    ]

    phrases: list[str] = []

    for line in raw_lines:

        words = line.split()

        if len(words) <= 6:
            phrases.append(" ".join(words))

        else:
            for i in range(0, len(words), max_words):

                chunk = words[i:i + max_words]

                if chunk:
                    phrases.append(" ".join(chunk))

    return phrases


def count_telugu_units(text: str) -> int:
    """Rough syllable/character weight for Telugu and Latin text."""

    cleaned = re.sub(
        r"""[\s.,!?;:"'()\-—]""",
        "",
        text,
    )

    return max(
        1,
        len(
            re.findall(
                r"[\u0C05-\u0C39\u0C58-\u0C5A]|[A-Za-z0-9]",
                cleaned,
            )
        ),
    )


def align_phrases_to_segments(
    phrases: list[str],
    segments: list[tuple[float, float]],
) -> list[list]:
    """Map script phrases proportionally across speech segments."""

    if not phrases or not segments:
        return []

    total_speech = sum(
        e - s for s, e in segments
    )

    weights = [
        count_telugu_units(p)
        for p in phrases
    ]

    total_w = sum(weights)

    if total_w <= 0 or total_speech <= 0:
        return []

    def to_real_time(pos: float) -> float:

        rem = pos

        for s, e in segments:

            seg_len = e - s

            if rem <= seg_len:
                return round(s + rem, 2)

            rem -= seg_len

        return round(segments[-1][1], 2)

    cues: list[list] = []

    acc_w = 0

    for phrase, w in zip(phrases, weights):

        start_pos = (
            acc_w / total_w
        ) * total_speech

        end_pos = (
            (acc_w + w) / total_w
        ) * total_speech

        acc_w += w

        cues.append(
            [
                to_real_time(start_pos),
                to_real_time(end_pos),
                phrase,
            ]
        )

    return cues


def validate_generated_html(html: str) -> list[str]:
    """Run all HTML, placeholder, JS and script purity checks."""

    errors = []

    if (
        "<!DOCTYPE html>" not in html
        and "<html" not in html.lower()
    ):
        errors.append(
            "Missing <!DOCTYPE html> / <html> tag."
        )

    if "</html>" not in html.lower():
        errors.append(
            "Missing closing </html> tag (output may be truncated)."
        )

    for p in REQUIRED_PLACEHOLDERS:

        if p not in html:
            errors.append(
                f"Missing placeholder: {p}"
            )

    for m in REQUIRED_JS_MARKERS:

        if not re.search(
            rf"\b(let|const|var)\s+{m}\s*=",
            html,
        ):
            errors.append(
                f"Missing JS declaration: {m}"
            )

    # 1. Block other Indic scripts.
    errors.extend(
        find_disallowed_scripts(html)
    )

    # 2. Validate JavaScript syntax with Node.js.
    errors.extend(
        check_js_syntax_with_node(html)
    )

    return errors


def inject_exact_cues(
    html: str,
    cues: list[list],
) -> str:
    """Force the exact syllable-aligned CUES array into generated HTML."""

    cues_js = (
        "let CUES="
        + json.dumps(
            cues,
            ensure_ascii=False,
            indent=1,
        )
        + ";"
    )

    pattern = re.compile(
        r"\b(?:let|const|var)\s+CUES\s*=\s*\[.*?\];",
        re.DOTALL,
    )

    if pattern.search(html):

        return pattern.sub(
            lambda _: cues_js,
            html,
            count=1,
        )

    return html


def ensure_base_placeholder(html: str) -> str:
    """Restore __BASE__ if the model hardcoded a numeric duration."""

    if "__BASE__" not in html:

        html = re.sub(
            r"(\b(?:let|const|var)\s+BASE\s*=\s*)[0-9.]+(\s*[;,])",
            r"\1__BASE__\2",
            html,
            count=1,
        )

    return html


def _clean_html_response(raw: str) -> str:
    """Remove Markdown fences from model response."""

    html = (raw or "").strip()

    html = re.sub(
        r"^```[a-zA-Z]*\s*",
        "",
        html,
    )

    html = re.sub(
        r"\s*```$",
        "",
        html,
    )

    return html.strip()


def generate_html(
    script_text: str,
    dur: float,
    cues: list[list],
    template_html: str,
    fix_feedback: str = "",
) -> str:

    cues_json = json.dumps(
        cues,
        ensure_ascii=False,
        indent=2,
    )

    extra_fix = (
        f"\nPREVIOUS ATTEMPT FAILED THESE CHECKS — FIX ALL OF THEM:\n"
        f"{fix_feedback}\n"
        if fix_feedback
        else ""
    )

    prompt = f"""You are building a single-file 9:16 (1080x1920) canvas animation from template.html.
{extra_fix}
Total audio duration: {dur:.2f}s

Pre-aligned CUES (DO NOT change these timestamps or words):
{cues_json}

Full Telugu script:
{script_text}

Strict rules:
1. Keep the exact player UI, controls outside the frame, audio upload, Record view, Tap sync, captions in the lower third, helper functions, and ALL FOUR placeholders EXACTLY as written: __BASE__, __AUDIO__, __FTE__, __FLA__.

2. Keep the variable declarations EXACTLY named:
let CUES=
const HOT=
const SCENES=
const SHAKE=

3. Use the EXACT pre-aligned CUES array above.

4. LANGUAGE PURITY: Every on-screen txt(...) string must be ONLY in Telugu script (U+0C00-U+0C7F) or clean English/Tenglish (A-Z, a-z, 0-9). NEVER use Hindi/Devanagari, Malayalam, Tamil, Kannada, Bengali, or any other script. Double-check English spelling.

5. SAFE LAYOUT (NO OVERLAP): On every scene — especially the final LIKE & FOLLOW outro scene — place headline text in the UPPER half (y between 260 and 720), and keep characters/props BELOW y = 1100 (or scaled smaller at y = 1320–1450) so a character's head NEVER covers or overlaps the text. Keep captions clear in the lower third around y = 1500.

6. VALID JS SYNTAX: Every scene entry in const SCENES=[ ... ]; MUST be properly opened with [startTime, (l,p,t)=>{{ and closed with }}], (and the very last scene MUST close with }}] followed by ];).

7. Lock every SCENES start timestamp directly to the start time of the corresponding cue in CUES.

8. Replace <title>, meta description, canvas aria-label, HOT regex (matching key Telugu/English words), and SHAKE impact moments.

9. Output ONLY the complete raw HTML file starting with <!DOCTYPE html> and ending with </html>. No markdown fences and no extra commentary.

Template:
{template_html}
"""

    model = os.environ.get(
        "GEMINI_MODEL",
        "gemini-2.5-flash",
    )

    resp = api_pool.pool.call(
        lambda client: client.models.generate_content(
            model=model,
            contents=prompt,
        ),
        label=f"Generate HTML scenes ({model})",
    )

    return _clean_html_response(
        resp.text if resp else ""
    )


def build_final_html(
    script_file: Path,
    audio_file: Path,
    out_html: Path,
    max_attempts: int = 3,
) -> bool:

    template_path = Path(
        "assets/template.html"
    )

    # Check required input files.
    for path, label in [
        (script_file, "Script"),
        (audio_file, "Audio"),
        (template_path, "Template"),
    ]:

        if not path.is_file():

            print(
                f"[ERROR] {label} file not found: {path}"
            )

            return False

    script_text = script_file.read_text(
        encoding="utf-8"
    ).strip()

    if not script_text:

        print(
            f"[ERROR] Script file is empty: {script_file}"
        )

        return False

    template_html = template_path.read_text(
        encoding="utf-8"
    )

    # Analyze audio.
    dur, segments = detect_speech_segments(
        audio_file
    )

    phrases = split_script_to_phrases(
        script_text
    )

    if not phrases:

        print(
            "[ERROR] No caption phrases generated from script."
        )

        return False

    cues = align_phrases_to_segments(
        phrases,
        segments,
    )

    print(
        f"[OK] Audio duration: {dur:.2f}s | "
        f"Speech segments: {len(segments)} | "
        f"Aligned cues: {len(cues)}"
    )

    # Generate HTML with automatic retries.
    feedback = ""
    gen_html = ""

    for attempt in range(
        1,
        max_attempts + 1,
    ):

        gen_html = generate_html(
            script_text,
            dur,
            cues,
            template_html,
            fix_feedback=feedback,
        )

        gen_html = inject_exact_cues(
            gen_html,
            cues,
        )

        gen_html = ensure_base_placeholder(
            gen_html
        )

        errors = validate_generated_html(
            gen_html
        )

        if not errors:

            print(
                "[OK] All pre-checks passed "
                "(HTML, placeholders, JS syntax via node --check, script purity)."
            )

            break

        feedback = "\n".join(
            f"- {e}" for e in errors
        )

        print(
            f"[WARN] HTML pre-checks failed "
            f"(attempt {attempt}/{max_attempts}):"
        )

        for error in errors:
            print(f"  - {error}")

        if attempt < max_attempts:

            print(
                "[INFO] Retrying HTML generation "
                "with exact error feedback..."
            )

    else:

        debug_path = Path(
            "output/_failed_template.html"
        )

        debug_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        debug_path.write_text(
            gen_html,
            encoding="utf-8",
        )

        print(
            f"[ERROR] HTML generation failed "
            f"pre-checks after {max_attempts} attempts."
        )

        print(
            f"Saved raw output to {debug_path} for inspection."
        )

        return False

    # Save generated template.
    gen_tpl = Path(
        "output/_generated_template.html"
    )

    gen_tpl.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    gen_tpl.write_text(
        gen_html,
        encoding="utf-8",
    )

    # Load build.py.
    build_script = Path(
        "scripts/build.py"
    ).resolve()

    if not build_script.is_file():

        raise FileNotFoundError(
            f"Build script not found: {build_script}"
        )

    spec = importlib.util.spec_from_file_location(
        "shorts_build",
        build_script,
    )

    if spec is None or spec.loader is None:

        raise ImportError(
            f"Could not load build script from {build_script}"
        )

    builder = importlib.util.module_from_spec(
        spec
    )

    spec.loader.exec_module(
        builder
    )

    # Build final HTML.
    builder.build(
        str(gen_tpl),
        str(audio_file),
        str(out_html),
    )

    print(
        f"[DONE] Built final HTML: {out_html}"
    )

    return True


def main() -> int:

    script_file = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else Path("input/script.txt")
    )

    audio_file = (
        Path(sys.argv[2])
        if len(sys.argv) > 2
        else Path("input/voiceover.wav")
    )

    out_html = (
        Path(sys.argv[3])
        if len(sys.argv) > 3
        else Path("output/short.html")
    )

    return (
        0
        if build_final_html(
            script_file,
            audio_file,
            out_html,
        )
        else 1
    )


if __name__ == "__main__":
    sys.exit(main())
