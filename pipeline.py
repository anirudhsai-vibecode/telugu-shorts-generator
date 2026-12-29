"""Interactive or Fully Automatic Telugu Voiceover Shorts Pipeline.

Controlled by AUTO_RUN in .env:
- AUTO_RUN=true  -> Zero prompts & saves tokens: generates ONLY 1 fresh topic, writes script
                    (with mandatory reveal & outro line), generates Achird TTS audio, builds HTML
                    (with JS syntax + script purity + layout pre-checks), and renders output/short.mp4.
- AUTO_RUN=false -> Interactive mode: shows 20 topics, asks for approval at each step,
                    lets you regenerate from any step or skip.
"""
import json
import os
import re
import sys
import wave
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from google.genai import types

import api_pool
import auto_short

load_dotenv()

HISTORY_DIR = Path("history")
HISTORY_LOG = HISTORY_DIR / "scripts_history.json"
TOPICS_LOG = HISTORY_DIR / "topics_history.json"
STATE_FILE = HISTORY_DIR / "state.json"

SCRIPT_OUT = Path("input/script.txt")
AUDIO_OUT = Path("input/voiceover.wav")
HTML_OUT = Path("output/short.html")
MP4_OUT = Path("output/short.mp4")

OUTRO_LINE = "మీకు గనక ఈ కంటెంట్ నచ్చితే లైక్ అండ్ ఫాలో చెయ్యండి!"

TOPIC_CATEGORIES = """- Strange and mysterious historical events
- Unusual inventions from around the world
- Everyday objects with surprising origins
- Strange ancient rules and traditions
- Mysterious machines and engineering secrets
- Unusual and dangerous jobs around the world
- Incredible human body and brain facts
- Strange animal abilities and behaviors
- Unusual technologies used in historical wars
- Hidden stories behind everyday objects
- Strange scientific experiments
- Unbelievable real-life incidents
- Mysterious places and unexplained discoveries
- Forgotten inventions and lost technologies
- Unusual things that actually exist in the world"""


def is_auto_run() -> bool:
    return os.environ.get("AUTO_RUN", "false").strip().lower() in ("true", "1", "yes")


def load_json(path: Path, default):
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _clean_json(raw: str) -> str:
    """Strip markdown fences and trailing commas from model JSON output."""
    s = (raw or "").strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*```$", "", s)
    s = re.sub(r",\s*([}\]])", r"\1", s)
    return s.strip()


def _get_used_titles() -> list[str]:
    past_topics = load_json(TOPICS_LOG, [])
    past_scripts = load_json(HISTORY_LOG, [])
    return list(dict.fromkeys(
        [t.get("title", "") for t in past_topics if t.get("title")] +
        [s.get("topic", "") for s in past_scripts if s.get("topic")]
    ))


def generate_single_topic() -> dict:
    """Token-saving auto mode: generate ONLY 1 fresh curiosity-driven Telugu Short topic."""
    used_titles = _get_used_titles()
    avoid_block = ""
    if used_titles:
        avoid_block = "Already suggested/used topics (DO NOT repeat these):\n- " + "\n- ".join(used_titles[-60:])

    prompt = f"""You are a Professional YouTube Shorts Topic Researcher, Viral Storyteller, and Telugu Scriptwriter.
Generate EXACTLY 1 unique, highly engaging, unusual, mysterious, surprising, curiosity-driven YouTube Short topic inspired by the storytelling style of Ricks Clips (@ricksclips3000), adapted for Telugu-speaking audiences.

Pick from these categories:
{TOPIC_CATEGORIES}

Rules:
1. The topic must make viewers ask: "ఎందుకు?", "ఎలా?", or "అసలు ఏం జరిగింది?"
2. Real, verifiable incident, invention, history, or science fact only. Do not invent facts.
3. Write title and hook in natural, conversational Telugu (Telugu script) spoken in Telangana and Andhra Pradesh.
4. Use common English words naturally in Telugu script or Tenglish where appropriate. NEVER use Hindi, Malayalam, Tamil, Kannada, or Bengali characters.
5. Return STRICT JSON object with exactly two keys: {{"title": "...", "hook": "..."}}
{avoid_block}
"""
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
    topic_obj = None
    for attempt in range(1, 4):
        resp = api_pool.pool.call(
            lambda client: client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            ),
            label=f"Generate 1 viral Telugu topic ({model})",
        )
        raw = _clean_json(resp.text or "{}")
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list) and parsed:
                parsed = parsed[0]
            if isinstance(parsed, dict) and parsed.get("title"):
                bad_scripts = auto_short.find_disallowed_scripts(parsed.get("title", "") + " " + parsed.get("hook", ""))
                if bad_scripts:
                    print(f"[WARN] Topic contained non-Telugu script (attempt {attempt}/3). Retrying...")
                    continue
                topic_obj = parsed
                break
        except json.JSONDecodeError as e:
            print(f"[WARN] Invalid JSON on attempt {attempt}/3 ({e}). Retrying...")

    if not topic_obj:
        raise ValueError("Model failed to return a valid Telugu JSON topic after 3 attempts.")

    past_topics = load_json(TOPICS_LOG, [])
    past_topics.append({
        "title": topic_obj.get("title", ""),
        "hook": topic_obj.get("hook", ""),
        "created_at": datetime.now().isoformat(timespec="seconds"),
    })
    save_json(TOPICS_LOG, past_topics)
    return topic_obj


def generate_20_topics() -> list[dict]:
    """Phase 1 (interactive mode): Generate 20 unique curiosity-driven Telugu Shorts topics."""
    used_titles = _get_used_titles()
    avoid_block = ""
    if used_titles:
        avoid_block = "Already suggested/used topics (DO NOT repeat these):\n- " + "\n- ".join(used_titles[-60:])

    prompt = f"""You are a Professional YouTube Shorts Topic Researcher, Viral Storyteller, and Telugu Scriptwriter.
Generate EXACTLY 20 unique, highly engaging, unusual, mysterious, surprising, curiosity-driven YouTube Shorts topics inspired by the storytelling style of Ricks Clips (@ricksclips3000), adapted for Telugu-speaking audiences.

Explore these categories:
{TOPIC_CATEGORIES}

Rules:
1. Every topic must make viewers ask: "ఎందుకు?", "ఎలా?", or "అసలు ఏం జరిగింది?"
2. Real, verifiable incidents, inventions, history, or science facts only. Do not invent facts.
3. All titles and explanations must be in natural, conversational Telugu (Telugu script) spoken in Telangana and Andhra Pradesh.
4. Use common English words naturally in Telugu script or Tenglish where appropriate. NEVER use Hindi, Malayalam, Tamil, Kannada, or Bengali characters.
5. Return STRICT JSON: a list of exactly 20 objects, each with keys "title" and "hook".
{avoid_block}
"""
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
    topics = None
    for attempt in range(1, 4):
        resp = api_pool.pool.call(
            lambda client: client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            ),
            label=f"Generate 20 viral Telugu topics ({model})",
        )
        raw = _clean_json(resp.text or "[]")
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list) and len(parsed) > 0:
                topics = parsed
                break
        except json.JSONDecodeError as e:
            print(f"[WARN] Invalid JSON on attempt {attempt}/3 ({e}). Retrying...")

    if not isinstance(topics, list) or not topics:
        raise ValueError("Model failed to return valid JSON topics after 3 attempts.")

    now = datetime.now().isoformat(timespec="seconds")
    past_topics = load_json(TOPICS_LOG, [])
    for t in topics:
        past_topics.append({"title": t.get("title", ""), "hook": t.get("hook", ""), "created_at": now})
    save_json(TOPICS_LOG, past_topics)
    return topics


def generate_script_from_topic(topic_title: str, topic_hook: str = "") -> tuple[str, str]:
    """Phase 2: Generate a complete, self-contained 20-25s conversational Telugu voiceover script."""
    prompt = f"""You are a Professional YouTube Shorts Topic Researcher, Viral Storyteller, and Telugu Scriptwriter.
Write a COMPLETE, self-contained 20–25 second Telugu YouTube Short voiceover script about this topic:

Topic: {topic_title}
Context: {topic_hook}

STRICT SCRIPT WRITING RULES:
1. Script length: approximately 45–65 Telugu words (fits 20–25 seconds of natural speaking time).
2. Language: Natural, conversational Telugu (Telugu script) spoken in Telangana and Andhra Pradesh.
3. Structure (ALL 4 PARTS ARE MANDATORY):
   - Hook (1 sentence): Grab attention immediately.
   - Setup/Suspense (1 sentence): Briefly describe the problem or mystery.
   - ACTUAL REVEAL / CONCLUSION (2 sentences): CLEARLY name and explain the real invention, event, person, or scientific answer. NEVER end on a cliffhanger or unanswered question!
   - Outro (exact line below on a new line).
4. Use only factual and verifiable information. Never invent facts.
5. Avoid overly formal, literary, or textbook-style Telugu.
6. Use commonly spoken English words naturally in Telugu script or Tenglish. NEVER use Hindi/Devanagari, Malayalam, Tamil, Kannada, or Bengali characters.
7. Output ONLY the clean final Telugu voiceover script. NO headings, NO titles, NO introductions, NO scene descriptions, NO hashtags, NO emojis, NO English translation.
8. End the script with this exact line on a new line: {OUTRO_LINE}
"""
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
    script = ""
    for attempt in range(1, 4):
        resp = api_pool.pool.call(
            lambda client: client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    max_output_tokens=2048,
                    temperature=0.7,
                ),
            ),
            label=f"Generate Telugu script ({model})",
        )
        candidate = (resp.text or "").strip()

        # Check finish reason so mid-sentence cutoffs trigger a retry
        finish_reason = None
        if getattr(resp, "candidates", None):
            finish_reason = str(resp.candidates[0].finish_reason or "")
        if "MAX_TOKENS" in finish_reason:
            print(f"[WARN] Script hit token limit (attempt {attempt}/3). Retrying...")
            continue

        bad_scripts = auto_short.find_disallowed_scripts(candidate)
        if bad_scripts:
            print(f"[WARN] Script contained disallowed characters (attempt {attempt}/3): {bad_scripts[0]}")
            continue

        # Ensure it's not truncated mid-sentence
        word_count = len(candidate.split())
        if word_count < 20:
            print(f"[WARN] Script too short ({word_count} words, attempt {attempt}/3). Retrying...")
            continue

        if OUTRO_LINE not in candidate and not candidate.endswith(("!", ".", "?")):
            print(f"[WARN] Script appears cut off mid-sentence (attempt {attempt}/3). Retrying...")
            continue

        # Reject cliffhanger endings that don't actually reveal the answer
        body = candidate.replace(OUTRO_LINE, "").strip()
        if body.endswith("?"):
            print(f"[WARN] Script ended on a cliffhanger question instead of revealing the answer (attempt {attempt}/3). Retrying...")
            continue

        script = candidate
        break

    if not script:
        raise ValueError("Model failed to generate a complete Telugu/Tenglish script after 3 attempts.")

    if not script.endswith(OUTRO_LINE):
        script = f"{script}\n{OUTRO_LINE}"
    SCRIPT_OUT.parent.mkdir(parents=True, exist_ok=True)
    SCRIPT_OUT.write_text(script, encoding="utf-8")

    past = load_json(HISTORY_LOG, [])
    past.append({
        "topic": topic_title,
        "script": script,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "status": "generated",
    })
    save_json(HISTORY_LOG, past)

    save_json(STATE_FILE, {
        "topic": topic_title,
        "hook": topic_hook,
        "script_path": str(SCRIPT_OUT),
        "audio_path": str(AUDIO_OUT),
        "html_path": str(HTML_OUT),
        "mp4_path": str(MP4_OUT),
        "script_ok": False,
        "audio_ok": False,
        "output_ok": False,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    })
    print(f"[OK] Saved script ({topic_title}) -> {SCRIPT_OUT}")
    return topic_title, script


def choose_topic_interactive() -> tuple[str, str] | None:
    """Phase 1 loop: show 20 topics, pick 1-20, type NEXT for 20 new ones, or skip."""
    while True:
        topics = generate_20_topics()
        print("\n=== PHASE 1: 20 VIRAL TELUGU SHORTS TOPICS ===\n")
        for idx, t in enumerate(topics, 1):
            print(f"{idx}. {t.get('title', '').strip()}")
            hook = t.get("hook", "").strip()
            if hook:
                print(f"   {hook}")
        print()
        while True:
            ans = input("Pick topic number (1-20), type NEXT for 20 new topics, or S to skip: ").strip()
            if ans.lower() == "s":
                return None
            if ans.lower() == "next":
                break
            if ans.isdigit() and 1 <= int(ans) <= len(topics):
                picked = topics[int(ans) - 1]
                return picked.get("title", "").strip(), picked.get("hook", "").strip()
            print("  Please enter a number from 1-20, NEXT, or S.")


def generate_voiceover_tts(script_text: str, out_wav: Path = AUDIO_OUT) -> Path:
    """Generate Telugu voiceover WAV via Google AI Studio (Gemini TTS) with Achird voice."""
    tts_model = os.environ.get("GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts")
    voice_name = os.environ.get("GEMINI_TTS_VOICE", "Achird")
    scene = os.environ.get(
        "GEMINI_TTS_SCENE",
        "A quiet, professional remote workspace.",
    )
    sample_context = os.environ.get(
        "GEMINI_TTS_CONTEXT",
        "Steady, efficient, and unhurried. Tone is empathetic, crisp, and reassuring.",
    )

    tts_prompt = (
        f"Scene: {scene}\n"
        f"Sample Context: {sample_context}\n\n"
        f"Transcript:\n{script_text}"
    )

    def _tts_call(client):
        try:
            return client.models.generate_content(
                model=tts_model,
                contents=tts_prompt,
                config=types.GenerateContentConfig(
                    response_modalities=["AUDIO"],
                    speech_config=types.SpeechConfig(
                        voice_config=types.VoiceConfig(
                            prebuilt_voice_config=types.PrebuiltVoiceConfig(
                                voice_name=voice_name
                            )
                        )
                    ),
                ),
            )
        except Exception as e:
            if "speechConfig" in str(e) or "speech_config" in str(e):
                print("[WARN] Endpoint rejected speechConfig; retrying with default audio config...")
                return client.models.generate_content(
                    model=tts_model,
                    contents=tts_prompt,
                    config=types.GenerateContentConfig(
                        response_modalities=["AUDIO"],
                    ),
                )
            raise

    resp = api_pool.pool.call(
        _tts_call,
        label=f"Generate TTS audio ({tts_model}, voice={voice_name})",
        api_version="v1alpha",
    )

    pcm_data = resp.candidates[0].content.parts[0].inline_data.data
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(pcm_data)

    print(f"[OK] Saved TTS voiceover -> {out_wav}")
    return out_wav


def ask_choice(prompt: str, valid: tuple[str, ...]) -> str:
    while True:
        ans = input(prompt).strip().lower()
        if ans in valid:
            return ans
        print(f"  Please enter one of: {', '.join(valid)}")


def run_auto() -> int:
    """Fully automatic run (AUTO_RUN=true): generates ONLY 1 topic to save tokens."""
    print("[AUTO] AUTO_RUN=true detected. Generating 1 topic (token-saving mode)...\n")
    picked = generate_single_topic()
    topic_title = picked.get("title", "").strip()
    topic_hook = picked.get("hook", "").strip()
    print(f"[AUTO] Topic: {topic_title}")

    _, script_text = generate_script_from_topic(topic_title, topic_hook)
    state = load_json(STATE_FILE, {})
    state["script_ok"] = True
    save_json(STATE_FILE, state)

    generate_voiceover_tts(script_text, AUDIO_OUT)
    state["audio_ok"] = True
    save_json(STATE_FILE, state)

    success = auto_short.build_final_html(SCRIPT_OUT, AUDIO_OUT, HTML_OUT)
    if not success:
        print("[ERROR] Final HTML build failed.")
        return 1

    state["output_ok"] = True
    state["updated_at"] = datetime.now().isoformat(timespec="seconds")
    save_json(STATE_FILE, state)

    export_mp4 = os.environ.get("EXPORT_MP4", "true").strip().lower() in ("true", "1", "yes")
    if export_mp4:
        fps = int(os.environ.get("MP4_FPS", "24"))
        import render_mp4
        render_mp4.render(str(HTML_OUT), str(AUDIO_OUT), str(MP4_OUT), fps)
        print(f"\n[ALL DONE] MP4 saved directly to: {MP4_OUT.resolve()}")
    else:
        print(f"\n[ALL DONE] HTML saved directly to: {HTML_OUT.resolve()}")

    Path("output/topic.txt").write_text(topic_title, encoding="utf-8")
    return 0


def run_from_step(start_step: str, state: dict) -> None:
    steps = ["topics", "script", "audio", "final"]
    idx = steps.index(start_step)

    if idx <= 0:
        picked = choose_topic_interactive()
        if picked is None:
            print("[SKIP] Skipped topic selection.")
            return
        state["topic"], state["hook"] = picked
        idx = 1

    if idx <= 1:
        topic_title = state.get("topic", "").strip()
        topic_hook = state.get("hook", "").strip()
        if not topic_title:
            return run_from_step("topics", state)
        _, script_text = generate_script_from_topic(topic_title, topic_hook)
        state = load_json(STATE_FILE, state)
        print("\n--- PHASE 2: GENERATED TELUGU SCRIPT ---")
        print(script_text)
        print("----------------------------------------")
        ok = ask_choice("Is the script OK? (y = continue / r = regenerate script / t = pick new topic / s = skip): ", ("y", "r", "t", "s"))
        if ok == "s":
            print("[SKIP] Script skipped.")
            return
        if ok == "r":
            return run_from_step("script", state)
        if ok == "t":
            return run_from_step("topics", state)
        state["script_ok"] = True
        save_json(STATE_FILE, state)

    if idx <= 2:
        script_text = SCRIPT_OUT.read_text(encoding="utf-8").strip()
        generate_voiceover_tts(script_text, AUDIO_OUT)
        print(f"\nListen to: {AUDIO_OUT.resolve()}")
        ok = ask_choice("Is the audio OK? (y = continue / r = regenerate audio / s = skip): ", ("y", "r", "s"))
        if ok == "s":
            print("[SKIP] Stopped after audio.")
            return
        if ok == "r":
            return run_from_step("audio", state)
        state["audio_ok"] = True
        save_json(STATE_FILE, state)

    if idx <= 3:
        success = auto_short.build_final_html(SCRIPT_OUT, AUDIO_OUT, HTML_OUT)
        if not success:
            print("[ERROR] Final HTML build failed.")
            return
        state["output_ok"] = True
        state["updated_at"] = datetime.now().isoformat(timespec="seconds")
        save_json(STATE_FILE, state)

        exp = ask_choice("Save directly as MP4 now? (y = fast MP4 / n = keep HTML only): ", ("y", "n"))
        if exp == "y":
            fps = int(os.environ.get("MP4_FPS", "24"))
            import render_mp4
            render_mp4.render(str(HTML_OUT), str(AUDIO_OUT), str(MP4_OUT), fps)
            print(f"\n[DONE] MP4 saved: {MP4_OUT.resolve()}")
        else:
            print(f"\n[DONE] HTML saved: {HTML_OUT.resolve()}")

        ok = ask_choice("Is the final output OK? (y = done / r = rebuild HTML / a = redo audio / n = new topic): ", ("y", "r", "a", "n"))
        if ok == "r":
            return run_from_step("final", state)
        if ok == "a":
            return run_from_step("audio", state)
        if ok == "n":
            return run_from_step("topics", state)

        print("\n[ALL DONE] Short approved and saved in output/!")


def main() -> int:
    print("=== Telugu Voiceover Shorts: Automated Pipeline ===\n")

    if is_auto_run():
        return run_auto()

    state = load_json(STATE_FILE, None)

    if state and SCRIPT_OUT.is_file():
        print(f"Last generated script: {state.get('topic', 'Unknown')} ({state.get('updated_at', '')})")
        print(f"  Script OK : {state.get('script_ok', False)}")
        print(f"  Audio OK  : {state.get('audio_ok', False)}")
        print(f"  Output OK : {state.get('output_ok', False)}")
        print()
        print("What would you like to do?")
        print("  [t] Generate 20 NEW topics (Phase 1)")
        print("  [s] Regenerate SCRIPT for current topic (Phase 2)")
        print("  [a] Regenerate AUDIO (Achird TTS, then rebuild final)")
        print("  [f] Regenerate FINAL HTML (keep script & audio)")
        print("  [m] Render current HTML directly to fast MP4")
        print("  [k] Skip current script and exit")
        choice = ask_choice("Choose (t/s/a/f/m/k): ", ("t", "s", "a", "f", "m", "k"))

        if choice == "k":
            print("[SKIP] Skipped current script.")
            return 0
        if choice == "m":
            fps = int(os.environ.get("MP4_FPS", "24"))
            import render_mp4
            render_mp4.render(str(HTML_OUT), str(AUDIO_OUT), str(MP4_OUT), fps)
            return 0
        if choice == "t":
            run_from_step("topics", state)
        elif choice == "s":
            run_from_step("script", state)
        elif choice == "a":
            run_from_step("audio", state)
        elif choice == "f":
            run_from_step("final", state)
    else:
        print("No previous run found in history/. Starting from Phase 1 (20 Topics).")
        run_from_step("topics", {})

    return 0


if __name__ == "__main__":
    sys.exit(main())