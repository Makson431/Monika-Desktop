"""Offline inference for the bundled Russian XTTS profile on CPU."""
from functools import lru_cache
from collections import OrderedDict
import os
import re
import textwrap

import numpy as np


def _sample(logits, seen, rng):
    # Same repetition penalty, temperature and nucleus sampling as the XTTS profile.
    scores = logits.ravel().copy()
    scores[seen] = np.where(scores[seen] < 0, scores[seen] * 10, scores[seen] / 10)
    best = np.argpartition(scores, -50)[-50:]
    best = best[np.argsort(scores[best])[::-1]]
    weights = np.exp((scores[best] - scores[best[0]]) / 0.62)
    cutoff = np.searchsorted(weights.cumsum(), 0.85 * weights.sum()) + 1
    weights = weights[:cutoff]
    return int(rng.choice(best[:cutoff], p=weights / weights.sum()))


class RussianVoice:
    def __init__(self, directory):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        options = ort.SessionOptions()
        # Leave CPU time for the desktop, audio output and speech recognition.
        options.intra_op_num_threads = min(4, max(1, (os.cpu_count() or 1) // 2))
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.gpt = ort.InferenceSession(str(directory / "voice.onnx"), options, providers=["CPUExecutionProvider"])
        self.decoder = ort.InferenceSession(str(directory / "decoder.onnx"), options, providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(directory / "vocab.json"))
        with np.load(directory / "embeddings.npz", allow_pickle=False) as arrays:
            self.style = arrays["style"]
            self.text = arrays["text"]
            self.audio = arrays["audio"]
            self.text_position = arrays["text_position"]
            self.audio_position = arrays["audio_position"]
            self.start, self.stop, self.bos, self.eos = arrays["tokens"]
        self.cache_names = [entry.name for entry in self.gpt.get_inputs()[2:]]
        self.recent = OrderedDict()

    def _phrase(self, ids, speed, cancel):
        text = self.text[ids] + self.text_position[:len(ids)]
        first = self.audio[self.bos] + self.audio_position[0]
        x = np.concatenate((self.style[0], text, first[None, :]))[None, :, :]
        size = x.shape[1]
        mask = np.triu(np.full((1, 1, size, size), -1e4, np.float32), 1)
        cache = {name: np.empty((1, 16, 0, 64), np.float32) for name in self.cache_names}
        seen = np.zeros(len(self.audio), dtype=bool)
        seen[[1, self.bos]] = True
        rng = np.random.default_rng()
        frames = []
        # The transformer returns the acoustic features for the vocoder together
        # with the next-token distribution. Reuse its attention cache per phrase.
        for position in range(1, min(605, len(self.audio_position))):
            if cancel.is_set():
                raise InterruptedError
            *present, latent, logits = self.gpt.run(None, dict(cache, x=x, mask=mask))
            frames.append(latent)
            token = _sample(logits, seen, rng)
            if token == self.eos:
                break
            seen[token] = True
            cache = dict(zip(self.cache_names, present))
            x = (self.audio[token] + self.audio_position[position])[None, None, :]
            mask = np.zeros((1, 1, 1, size + position), np.float32)

        if cancel.is_set():
            raise InterruptedError
        features = np.concatenate(frames, axis=1)
        if speed != 1:
            count = max(1, round(len(frames) / speed))
            indices = np.clip((np.arange(count) + 0.5) * speed - 0.5, 0, len(frames) - 1)
            lower = indices.astype(int)
            upper = np.minimum(lower + 1, len(frames) - 1)
            mix = (indices - lower).astype(np.float32)[:, None]
            features = features[:, lower] * (1 - mix) + features[:, upper] * mix
        return self.decoder.run(None, {"latent": features})[0].ravel()

    def speak(self, text, rate, cancel):
        from num2words import num2words

        if cancel.is_set():
            raise InterruptedError
        key = (text, rate)
        if key in self.recent:
            self.recent.move_to_end(key)
            return self.recent[key]
        text = re.sub(r"(?<!\d)\d{1,12}(?!\d)", lambda m: num2words(int(m[0]), lang="ru"), text)
        parts = []
        for paragraph in re.split(r"(?<=[.!?…])\s+|[\r\n]+", text.lower()):
            for phrase in textwrap.wrap(paragraph, width=145):
                if not re.search(r"\w", phrase):
                    continue
                ids = self.tokenizer.encode("[ru]" + phrase.replace(" ", "[SPACE]")).ids
                for index in range(0, len(ids), 390):
                    tokens = [self.start, *ids[index:index + 390], self.stop]
                    parts.append(self._phrase(tokens, (1 + rate / 100) * 0.97, cancel))
        if not parts:
            raise ValueError("Нет слов для озвучки.")
        pcm = np.concatenate(parts)
        if not np.all(np.isfinite(pcm)):
            raise ValueError("Ошибка синтеза голоса Моники.")
        pcm *= min(1.0, 0.97 / max(0.001, float(np.max(np.abs(pcm)))))
        result = (pcm * 32767).astype("<i2")
        if not result.any():
            raise ValueError("Голос Моники вернул тишину.")
        if len(key[0]) <= 145 and result.nbytes <= 384000 and not cancel.is_set():
            # One voice worker. Keep at most 4.4 MiB of recent clips, in RAM only.
            self.recent[key] = result
            if len(self.recent) > 12:
                self.recent.popitem(last=False)
        return result


@lru_cache(maxsize=1)
def load_voice(directory):
    return RussianVoice(directory)
