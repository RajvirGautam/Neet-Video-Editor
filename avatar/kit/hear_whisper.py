"""Fallback word clock with openai-whisper, for a machine without the repo's whisper.cpp.

    python avatar/kit/hear_whisper.py <audio.wav> [model]     -> JSON list of {w, s, e}

Run by words.hear() through settings "whisper_python" (a Python that has `pip install openai-whisper`).
The base model hears the TIMES well and the Hindi WORDS badly (the PYQ kit's finding, 16 Nov 2026);
the kit only uses the times, and spells every caption from the approved script.
"""
import json
import sys
import warnings

warnings.filterwarnings("ignore")
import whisper  # noqa: E402

wav = sys.argv[1]
model = sys.argv[2] if len(sys.argv) > 2 else "base"
r = whisper.load_model(model).transcribe(wav, language="hi", word_timestamps=True, fp16=False, condition_on_previous_text=False)
words = [{"w": w["word"].strip(), "s": round(w["start"], 3), "e": round(w["end"], 3)}
         for s in r["segments"] for w in s.get("words", []) if w["word"].strip() and w["end"] > w["start"]]
print(json.dumps(words, ensure_ascii=False))
