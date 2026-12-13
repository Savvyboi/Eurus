"""Offline Turkish → English machine translation of headlines, leads and the snippets of body matches.

Uses the open Argos Translate tr→en model (OPUS-trained Transformer) through CTranslate2 directly:
free, no API keys, runs on the GitHub runner's CPU. Quality is serviceable and occasionally clumsy; the
site labels these as machine translations.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

import requests

log = logging.getLogger("eurus.translate")

MODEL_URL = os.environ.get("EURUS_MT_URL", "https://argos-net.com/v1/translate-tr_en-1_5.argosmodel")
MODEL_NAME = "translate-tr_en-1_5"
MT_VERSION = os.environ.get("EURUS_MT_VERSION", "argos-tr_en-1.5")
MODEL_HOME = Path(os.environ.get("EURUS_MODELS", Path.home() / ".cache" / "eurus" / "models"))


def ensure_model() -> Path | None:
    target = MODEL_HOME / MODEL_NAME
    if (target / "model" / "model.bin").exists() and (target / "sentencepiece.model").exists():
        return target
    MODEL_HOME.mkdir(parents=True, exist_ok=True)
    log.info("downloading translation model from %s", MODEL_URL)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            zpath = Path(tmp) / "model.zip"
            with requests.get(MODEL_URL, stream=True, timeout=(20, 300)) as r:
                r.raise_for_status()
                with open(zpath, "wb") as fh:
                    shutil.copyfileobj(r.raw, fh)
            with zipfile.ZipFile(zpath) as z:
                for info in z.infolist():
                    name = info.filename
                    if name.endswith("/") or "/stanza/" in name:
                        continue
                    rel = Path(*Path(name).parts[1:])  # drop the top-level folder
                    dest = target / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(info) as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out)
    except Exception as exc:
        log.warning("translation model unavailable: %s", exc)
        return None
    return target if (target / "model" / "model.bin").exists() else None


# A sentence ends at . ! ? or … followed by a space and a capital letter, a digit or an opening quotation
# mark — unless the full stop closes an initial ("R. T. Erdoğan") or a common abbreviation ("Prof. Dr.").
_BREAK = re.compile(r"(?<=[.!?…])(?:\s+(?=[«„“\"'(]?[A-ZÇĞİÖŞÜ0-9])|(?=[«„“][A-ZÇĞİÖŞÜ0-9]))")
_LAST_WORD = re.compile(r"([^\s.(«„“\"']+)\.$")
_ABBREV = frozenset("""prof dr doç yrd av alb gen org bşk mah cad sok no vb vs vd bk bkz örn yy km m2
tl usd eur tc abd ab bm nato yök meb msb tsk mit pkk feto fetö pyd ypg sgk tcmb""".split())
# Words that cannot end a sentence when a lead or snippet was cut off with an ellipsis.
_DANGLING = frozenset("""ve veya ya ama fakat ancak lakin ile için gibi göre kadar karşı doğru üzere
dair ilişkin olarak bu şu o bir her tüm bütün bazı kendi ki de da mi mı mu mü""".split())


def sentences(text: str) -> list[str]:
    """The sentences of a text, to be translated one by one: the model was trained on single sentences and
    tends to drop or run together the second of two."""
    out, start = [], 0
    for m in _BREAK.finditer(text):
        before = text[start:m.start()]
        last = _LAST_WORD.search(before)
        if last and (len(last.group(1)) == 1 or last.group(1).lower().replace("i̇", "i") in _ABBREV):
            continue
        out.append(before.strip())
        start = m.end()
    out.append(text[start:].strip())
    return [s for s in out if s]


def _cut_off(sentence: str) -> str:
    """A sentence that was cut off, without its ellipsis and the little words left dangling before it."""
    if not sentence.endswith("…"):
        return sentence
    words = sentence[:-1].rstrip().split()
    while len(words) > 2 and words[-1].lower().rstrip(",;:-") in _DANGLING:
        words.pop()
    return " ".join(words).rstrip(",;:-")


class Translator:
    def __init__(self, model_dir: Path):
        import ctranslate2
        import sentencepiece as spm
        self.sp = spm.SentencePieceProcessor(model_file=str(model_dir / "sentencepiece.model"))
        self.ct = ctranslate2.Translator(str(model_dir / "model"), device="cpu", inter_threads=1,
                                         intra_threads=max(1, min(4, os.cpu_count() or 2)))

    def translate(self, texts: list[str], batch_size: int = 32) -> list[str]:
        """Translate a batch of Turkish strings to English. Returns "" for strings that were empty."""
        clean = [re.sub(r"\s*\|\s*", " — ", (t or "").strip()) for t in texts]
        jobs = []   # (index in texts, sentence text, cut off?)
        for i, t in enumerate(clean):
            if not t:
                continue
            for s in sentences(t):
                cut = s.endswith("…")
                jobs.append((i, _cut_off(s) if cut else s, cut))
        if not jobs:
            return ["" for _ in texts]
        tokens = [self.sp.encode(s, out_type=str) for _, s, _ in jobs]
        done = ["" for _ in texts]
        out: list[list[str]] = [[] for _ in texts]
        for start in range(0, len(jobs), batch_size):
            batch = tokens[start:start + batch_size]
            res = self.ct.translate_batch(batch, beam_size=2, max_decoding_length=192)
            for (idx, _, cut), r in zip(jobs[start:start + batch_size], res):
                en = self.sp.decode(r.hypotheses[0]).strip()
                if cut and en and not en.endswith(("…", "...")):
                    en = en.rstrip(".,;: ") + "…"
                if en:
                    out[idx].append(en)
        for i, parts in enumerate(out):
            done[i] = " ".join(parts)
        return done


_TR: Translator | None = None
_TRIED = False


def get_translator() -> Translator | None:
    global _TR, _TRIED
    if not _TRIED:
        _TRIED = True
        path = ensure_model()
        if path is not None:
            _TR = Translator(path)
    return _TR
