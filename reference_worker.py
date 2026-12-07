"""Local speech synthesis process. One JSON response per request, diagnostics go to stderr."""
import contextlib
import json
import re
import textwrap
import sys
from pathlib import Path


def russian_phrases(text):
    from num2words import num2words
    text = re.sub(r"(?<!\d)\d{1,12}(?!\d)", lambda m: num2words(int(m[0]), lang="ru"), text)
    # Keep punctuation so the model receives complete questions and exclamations.
    for phrase in re.split(r"(?<=[.!?…])\s+|[\r\n]+", text.strip()):
        yield from textwrap.wrap(phrase, width=250, break_on_hyphens=False)


def russian_voice(model_file):
    import numpy as np
    import torch
    model = torch.package.PackageImporter(str(model_file)).load_pickle("tts_models", "model")

    def speak(text, speed):
        parts = [model.apply_tts(text=phrase, speaker="kseniya", sample_rate=48000).numpy()
                 for phrase in russian_phrases(text) if re.search(r"\w", phrase)]
        if not parts:
            raise ValueError("В ответе нет слов для озвучивания.")
        audio = np.concatenate(parts)
        if speed != 1:
            from librosa.effects import time_stretch
            audio = time_stretch(audio, rate=speed)
        return audio
    return speak


def soften_sibilants(audio, rate):
    import numpy as np
    from scipy.signal import butter, sosfilt
    # Reduce the high band only where it dominates the local speech energy.
    high = sosfilt(butter(2, 4800, fs=rate, btype="highpass", output="sos"), audio)
    block = max(1, rate // 100)
    def energy(signal):
        padded = np.pad(signal, (0, (-len(signal)) % block))
        return np.mean(padded.reshape(-1, block)**2, axis=1)
    ratio = energy(high) / (energy(audio) + 1e-8)
    reduction = np.clip((ratio - 0.12) * 0.8, 0, 0.42)
    gain = np.interp(np.arange(len(audio)), (np.arange(len(ratio))+0.5)*block, reduction)
    return (audio - gain * high).astype(np.float32)


def xtts_voice(directory, reference=None):
    import torch
    from TTS.tts.configs.xtts_config import XttsConfig
    from TTS.tts.models.xtts import Xtts
    config = XttsConfig()
    config.load_json(str(directory / "config.json"))
    model = Xtts(config)
    model.load_checkpoint(config, checkpoint_dir=directory, eval=True)
    if torch.cuda.is_available() and torch.cuda.mem_get_info()[0] > 3 * 1024**3:
        model.cuda()
    if reference:
        reference_style, speaker = model.get_conditioning_latents(str(reference), gpt_cond_len=12)
        conditioning = model.speaker_manager.speakers["Brenda Stern"]["gpt_cond_latent"].to(reference_style)
        if Path(reference).name in {"your-reality-vocal.wav", "sati-akura-your-reality-ru.wav"}:
            # Retain some of the vocal delivery while keeping a spoken rhythm.
            conditioning = 0.35 * reference_style + 0.65 * conditioning
    else:
        preset = model.speaker_manager.speakers["Brenda Stern"]
        conditioning, speaker = preset["gpt_cond_latent"], preset["speaker_embedding"]

    def speak(text, speed):
        pcm = model.inference(text, "ru", conditioning, speaker,
                              speed=speed * (0.97 if reference else 1.0),
                              temperature=0.62 if reference else 0.68,
                              enable_text_splitting=True)["wav"]
        return soften_sibilants(pcm, 24000) if reference and len(pcm) else pcm
    return speak


def main():
    import os
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    replies = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        import numpy as np
        import soundfile as sf
        import torch
        path = Path(sys.argv[1])
        torch.set_num_threads(min(4, torch.get_num_threads()))
        with torch.inference_mode():
            if path.is_file():
                speak, rate = russian_voice(path), 48000
            else:
                speak, rate = xtts_voice(path, sys.argv[2] if len(sys.argv) > 2 else None), 24000
            for line in sys.stdin:
                try:
                    job = json.loads(line)
                    pcm = np.asarray(speak(job["text"], job["speed"]), dtype=np.float32).ravel()
                    if not pcm.size or not np.all(np.isfinite(pcm)) or np.max(abs(pcm)) < 0.001:
                        raise ValueError("Синтезатор вернул тишину.")
                    pcm *= min(1.0, 0.97 / np.max(abs(pcm)))
                    sf.write(job["output"], pcm, rate, subtype="PCM_16")
                    response = {"ok": True}
                except Exception as error:
                    response = {"error": str(error)}
                print(json.dumps(response), file=replies, flush=True)


if __name__ == "__main__":
    main()
