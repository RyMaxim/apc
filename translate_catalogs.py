"""
Translate empty PO entries using the unofficial Google Translate web service.
"""

import os
import time
from pathlib import Path

import polib
from googletrans import SyncTranslator
from tqdm import tqdm

from apc.logging_config import get_logger

logger = get_logger(__name__)

BASE_DIR = Path(__file__).resolve().parent / "apc" / "locale"


def single_translate(translator: SyncTranslator, text: str, target_lang: str, retries: int = 3, delay: float = 1.0) -> str:
    """Translate one English string, returning an empty string after failed retries."""
    for attempt in range(retries):
        try:
            result = translator.translate(text, src="en", dest=target_lang)
            if not result.text:
                raise ValueError("Google returned an empty translation")
            return result.text
        except Exception as e:
            logger.warning(f"Translation failed (attempt {attempt+1}): {e}")
            time.sleep(delay)
    return ""


def batch_translate(translator: SyncTranslator, texts: list[str], target_lang: str, retries: int = 2, delay: float = 1.0) -> list[str] | None:
    """Translate a list of strings or return None if the batch cannot be completed."""
    for attempt in range(retries):
        try:
            results = translator.translate(texts, src="en", dest=target_lang)
            translations = [result.text for result in results]
            if len(translations) != len(texts) or any(not text for text in translations):
                raise ValueError("Google returned an incomplete translation batch")
            return translations
        except Exception as e:
            logger.warning(f"Batch failed (attempt {attempt+1}): {e}")
            time.sleep(delay)
    return None


def process_language_dir(lang_dir: str) -> None:
    """Fill untranslated singular entries in one non-English locale catalog."""
    lang_path = BASE_DIR / lang_dir / "LC_MESSAGES" / "apc.po"
    if not lang_path.exists():
        return

    # English message IDs already provide the fallback for untranslated text.
    if lang_dir.split("_")[0] == "en":
        return

    logger.info(f"Processing: {lang_dir}")
    po = polib.pofile(str(lang_path))
    target_lang = lang_dir.split("_")[0]
    if target_lang == "zh":
        target_lang = "zh-cn"
    entries_to_translate = [entry for entry in po if entry.msgid and not entry.msgstr and not entry.obsolete and not entry.msgid_plural]
    if not entries_to_translate:
        logger.info(f"No untranslated entries in {lang_dir}")
        return
    # The list API performs individual requests; keep concurrency low and make
    # HTTP failures explicit rather than accepting the library's dummy response.
    with SyncTranslator(raise_exception=True, list_operation_max_concurrency=1) as translator:
        success_count, fail_count = translate_entries(
            translator, entries_to_translate, lang_dir, target_lang
        )

    po.save(str(lang_path))
    logger.info(f"Saved: {lang_path}")
    logger.info(f"Translated: {success_count}, Failed: {fail_count}")


def translate_entries(translator: SyncTranslator, entries: list[polib.POEntry], lang_dir: str, target_lang: str) -> tuple[int, int]:
    """Translate entries in batches and return the successful and failed counts."""
    success_count = 0
    fail_count = 0

    for i in tqdm(range(0, len(entries), 10), desc=f"Translating {lang_dir}"):
        batch = entries[i : i + 10]
        texts = [entry.msgid for entry in batch]
        translations = batch_translate(translator, texts, target_lang)

        if translations and len(translations) == len(batch):
            for entry, translated in zip(batch, translations):
                entry.msgstr = translated
                if "fuzzy" in entry.flags:
                    entry.flags.remove("fuzzy")
                success_count += 1
        else:
            for entry in batch:
                translated = single_translate(translator, entry.msgid, target_lang)
                if translated:
                    entry.msgstr = translated
                    if "fuzzy" in entry.flags:
                        entry.flags.remove("fuzzy")
                    success_count += 1
                else:
                    fail_count += 1

        time.sleep(0.5)

    return success_count, fail_count


def main() -> None:
    """Translate empty entries in each available locale catalog."""
    for lang_dir in os.listdir(BASE_DIR):
        process_language_dir(lang_dir)
    logger.info("All translations complete.")


if __name__ == "__main__":
    main()
