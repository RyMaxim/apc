import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import polib

import translate_catalogs


class TranslateCatalogsTests(unittest.TestCase):
    def make_catalog(self, root, locale, entries):
        path = root / locale / "LC_MESSAGES" / "apc.po"
        path.parent.mkdir(parents=True)
        po = polib.POFile()
        po.metadata = {"Content-Type": "text/plain; charset=utf-8"}
        po.extend(entries)
        po.save(str(path))
        return path

    @patch("translate_catalogs.time.sleep")
    @patch("translate_catalogs.SyncTranslator")
    def test_only_missing_active_entries_are_translated(self, translator, sleep):
        client = translator.return_value.__enter__.return_value
        client.translate.return_value = [SimpleNamespace(text="translated")]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = self.make_catalog(root, "de_DE", [
                polib.POEntry(msgid="New button", msgstr="", flags=["fuzzy"]),
                polib.POEntry(msgid="Game name", msgstr="Game translation"),
                polib.POEntry(msgid="Old entry", msgstr="", obsolete=True),
                polib.POEntry(msgid="Item", msgid_plural="Items", msgstr_plural={0: "", 1: ""}),
            ])
            with patch.object(translate_catalogs, "BASE_DIR", root):
                translate_catalogs.process_language_dir("de_DE")
            po = polib.pofile(str(path))
            self.assertEqual(po.find("New button").msgstr, "translated")
            self.assertNotIn("fuzzy", po.find("New button").flags)
            self.assertEqual(po.find("Game name").msgstr, "Game translation")
            client.translate.assert_called_once_with(["New button"], src="en", dest="de")
            translator.return_value.__exit__.assert_called_once()

    @patch("translate_catalogs.SyncTranslator")
    def test_english_and_complete_catalogs_do_not_call_google(self, translator):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_catalog(root, "en_US", [polib.POEntry(msgid="New", msgstr="")])
            self.make_catalog(root, "de_DE", [polib.POEntry(msgid="Existing", msgstr="Vorhanden")])
            with patch.object(translate_catalogs, "BASE_DIR", root):
                translate_catalogs.process_language_dir("en_US")
                translate_catalogs.process_language_dir("de_DE")
        translator.assert_not_called()

    @patch("translate_catalogs.time.sleep")
    def test_incomplete_batch_falls_back_without_overwriting_existing_entries(self, sleep):
        translator = unittest.mock.Mock()
        translator.translate.side_effect = [[], [], SimpleNamespace(text="translated")]
        entries = [polib.POEntry(msgid="New", msgstr="")]
        result = translate_catalogs.translate_entries(translator, entries, "zh_CN", "zh-cn")
        self.assertEqual(result, (1, 0))
        self.assertEqual(entries[0].msgstr, "translated")
        translator.translate.assert_called_with("New", src="en", dest="zh-cn")


if __name__ == "__main__":
    unittest.main()
