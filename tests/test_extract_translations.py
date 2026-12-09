import unittest
import tempfile
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import polib

from apc.extract_translations import build_plan, build_reserve_plan, update_catalogs
from apc.hacks2 import format_fur_keys
from apc.fur_seed import get_fur_for_seed


class FakeLookup:
    def get(self, identifier):
        return {
            "species": {"en_US": "Goat", "de_DE": "Ziege"},
            "white_brown": {"en_US": "White Brown", "de_DE": "Weissbraun"},
            "dark_brown": {"en_US": "Dark Brown", "de_DE": "Dunkelbraun"},
        }.get(identifier, {})


class ExtractTranslationsTests(unittest.TestCase):
    @patch("apc.fur_seed.seed_to_probability")
    def test_goat_keys_preserve_probability_positions(self, probability):
        probability.return_value = 0.05
        self.assertEqual(get_fur_for_seed(1, "feral_goat", "male"), "white_brown")
        probability.return_value = 0.40
        self.assertEqual(get_fur_for_seed(1, "feral_goat", "male"), "white_brown_2")

    def test_goat_duplicate_game_variations_get_distinct_shared_keys(self):
        group = {"male": [
            {"variation_name": "animal_visual_variation_white_brown", "index": 5},
            {"variation_name": "animal_visual_variation_white_brown", "index": 10},
        ]}
        format_fur_keys(group, "feral_goat")
        self.assertEqual([fur["key"] for fur in group["male"]], ["white_brown", "white_brown_2"])

    def test_one_unnumbered_variant_needs_no_manual_mapping(self):
        group = {"male": [
            {"variation_name": "animal_visual_variation_piebald", "index": 1, "male_modelc": "animal_male.modelc"},
            {"variation_name": "animal_visual_variation_piebald", "index": 2, "male_modelc": "animal_male_piebald2.modelc"},
        ]}
        format_fur_keys(group, "example")
        self.assertEqual([fur["key"] for fur in group["male"]], ["piebald", "piebald_2"])

    @patch("apc.extract_translations.format_fur_keys")
    @patch("apc.extract_translations.merge_furs")
    def test_shared_keys_and_duplicate_names_keep_their_context(self, merge, format_keys):
        def fur(key, identifier, index, probability=1):
            return {"key": key, "variation_name": identifier, "index": index, "probability": probability}

        merge.side_effect = [
            {"male": [fur("dark_brown", "white_brown", 5), fur("white_brown", "white_brown", 10)]},
            {"male": [fur("dark_brown", "dark_brown", 1)]},
        ]
        animals = [SimpleNamespace(name="goat", full_name="species", fur_data=[]),
                   SimpleNamespace(name="deer", full_name="species", fur_data=[])]
        old_furs = {"dark_brown": {"fur_name": "Dark Brown"}, "white_brown": {"fur_name": "White Brown"}}
        names, furs, displays, translations, report = build_plan(FakeLookup(), animals, {}, old_furs)

        self.assertEqual(displays["goat"]["male"]["dark_brown"]["game_name"], "White Brown")
        self.assertEqual(displays["goat"]["male"]["white_brown"]["game_name"], "White Brown 2")
        self.assertEqual(displays["deer"]["male"]["dark_brown"]["game_name"], "Dark Brown")
        self.assertEqual(furs["dark_brown"]["fur_name"], "Dark Brown")
        self.assertEqual(translations["White Brown 2"]["de_DE"], {"Weissbraun 2"})
        self.assertFalse(report["translation_conflicts"])
        self.assertEqual(report["fur_key_conflicts"][0][0], "dark_brown")

    def test_missing_reserve_file_preserves_name(self):
        reserves = {"test": {"index": 123, "reserve_name": "Existing Name", "species": []}}
        with tempfile.TemporaryDirectory() as directory:
            report = {}
            translations = defaultdict(lambda: defaultdict(set))
            result = build_reserve_plan(FakeLookup(), reserves, Path(directory), translations, report)
        self.assertEqual(result, reserves)
        self.assertEqual(report["missing_reserves"][0][0], "test")

    @patch("apc.extract_translations.format_fur_keys")
    @patch("apc.extract_translations.merge_furs")
    def test_trophy_model_reuses_spawnable_fur_name(self, merge, format_keys):
        class Lookup:
            def get(self, identifier):
                if identifier == "species":
                    return {"en_US": "Haggis"}
                if identifier == "animal_visual_variation_bald_calico":
                    return {"en_US": "Bald Calico", "zh_CN": "秃斑三花"}
                return {}

        merge.return_value = {"male": [
            {"key": "bald_calico", "variation_name": "animal_visual_variation_bald_calico", "index": 1, "probability": 25},
            {"key": "variation_trophy_baldcalico", "variation_name": "variation_trophy_baldcalico", "index": 7, "probability": 0},
        ]}
        animal = SimpleNamespace(name="wild_haggis", full_name="species", fur_data=[])
        _, furs, displays, translations, _ = build_plan(Lookup(), [animal], {}, {})
        self.assertEqual(displays["wild_haggis"]["male"]["variation_trophy_baldcalico"]["game_name"], "Bald Calico")
        self.assertEqual(furs["variation_trophy_baldcalico"]["fur_name"], "Bald Calico")
        self.assertNotIn("Bald Calico 2", translations)

    @patch("apc.extract_translations.open_rtpc")
    def test_reserve_prefers_game_mixed_case(self, open_rtpc):
        class ReserveLookup:
            def get(self, identifier, *, original_case=False):
                if original_case and identifier == "reserve_scotland_name":
                    return {"en_US": "Tòrr nan Sìthean", "es_ES": "Finca de caza"}
                return {"en_US": "Tòrr Nan Sìthean", "es_ES": "Finca De Caza"}

        root = SimpleNamespace(prop_table=[SimpleNamespace(name_hash=0xBEE1461F, data=b"reserve_scotland_name_uppercase")])
        open_rtpc.return_value = root
        translations = defaultdict(lambda: defaultdict(set))
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "reserve_20.bin").touch()
            report = {}
            result = build_reserve_plan(ReserveLookup(), {"scotland": {"index": 20, "reserve_name": "Old"}}, Path(directory), translations, report)
        self.assertEqual(result["scotland"]["reserve_name"], "Tòrr nan Sìthean")
        self.assertEqual(translations["Tòrr nan Sìthean"]["es_ES"], {"Finca de caza"})

    @patch("apc.extract_translations.subprocess.run")
    def test_existing_game_catalog_entry_survives_missing_source(self, run):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for locale in ("en_US", "de_DE", "es_ES", "ru_RU", "zh_CN"):
                path = root / "locale" / locale / "LC_MESSAGES" / "apc.po"
                path.parent.mkdir(parents=True)
                po = polib.POFile()
                po.metadata = {"Content-Type": "text/plain; charset=utf-8"}
                po.append(polib.POEntry(msgid="Name", msgstr=""))
                po.append(polib.POEntry(msgid="Name", msgctxt="game", msgstr="Existing"))
                po.save(str(path))

            # Simulate Babel marking dynamic entries obsolete during catalog update.
            def babel(*args, **kwargs):
                for path in root.glob("locale/*/LC_MESSAGES/apc.po"):
                    po = polib.pofile(str(path))
                    po[1].obsolete = True
                    po.save(str(path))
            run.side_effect = babel
            with patch("apc.extract_translations.ROOT", root):
                update_catalogs({})
            po = polib.pofile(str(root / "locale/de_DE/LC_MESSAGES/apc.po"))
            entry = po.find("Name")
            self.assertIsNotNone(entry)
            self.assertEqual(entry.msgstr, "Existing")
            self.assertFalse(any(e.msgctxt == "game" for e in po))

    @patch("apc.extract_translations.subprocess.run")
    def test_game_translation_updates_plain_entries(self, run):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for locale in ("en_US", "de_DE", "es_ES", "ru_RU", "zh_CN"):
                path = root / "locale" / locale / "LC_MESSAGES" / "apc.po"
                path.parent.mkdir(parents=True)
                po = polib.POFile()
                po.metadata = {"Content-Type": "text/plain; charset=utf-8"}
                po.append(polib.POEntry(msgid="Mahogany", msgstr=""))
                po.append(polib.POEntry(msgid="Light Buff", msgstr="Manual"))
                po.save(str(path))
            with patch("apc.extract_translations.ROOT", root):
                update_catalogs({"Mahogany": {"zh_CN": {"深红褐色"}}, "Light Buff": {"zh_CN": {"浅黄色"}}})
            po = polib.pofile(str(root / "locale/zh_CN/LC_MESSAGES/apc.po"))
            self.assertEqual(po.find("Mahogany").msgstr, "深红褐色")
            self.assertEqual(po.find("Light Buff").msgstr, "浅黄色")
            self.assertFalse(any(e.msgctxt == "game" for e in po))


if __name__ == "__main__":
    unittest.main()
