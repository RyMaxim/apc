import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from apc import adf, populations
from apcgui import gui


def value(data):
    """Create the minimal AdfValue shape used by population readers."""
    return SimpleNamespace(value=data)


def population_file(*species_groups):
    """Build a parsed ADF containing the given lists of animal groups."""
    populations_data = []
    for groups in species_groups:
        group_values = [value({"Animals": value(animals)}) for animals in groups]
        populations_data.append(value({"Groups": value(group_values)}))
    root = value({"Populations": value(populations_data)})
    return SimpleNamespace(table_instance_full_values=[root])


class EmptyPopulationTests(unittest.TestCase):
    def test_empty_reserves_are_rejected_but_empty_species_are_allowed(self):
        for reserve in (population_file(), population_file([]), population_file([[]])):
            with self.subTest(reserve=reserve):
                with self.assertRaises(populations.EmptyPopulationError):
                    populations.validate_population("rancho", reserve)

        populations.validate_population("valid", population_file([], [[object()]]))

    def test_missing_species_slot_returns_no_animals(self):
        with patch.object(populations, "get_reserve", return_value={"species": ["moose", "bear"]}):
            result = populations.describe_animals("reserve", "bear", population_file([[object()]]))
        self.assertEqual(result, [])

    def test_explore_skips_missing_and_blank_reserves(self):
        valid = SimpleNamespace(adf=population_file([[object()]]))
        blank = SimpleNamespace(adf=population_file())
        row = ["Reserve", "level", "gender", 100, 250, "fur", "trophy", object()]
        progress = Mock()
        with (
            patch.object(populations.config, "reserve_keys", return_value=["valid", "blank", "missing"]),
            patch.object(populations, "valid_species_for_reserve", return_value=True),
            patch.object(populations.adf, "load_reserve", side_effect=[valid, blank, adf.FileNotFound("missing")]),
            patch.object(populations.config, "get_save_path", return_value=Path("saves")),
            patch.object(populations.config, "get_population_file_name", return_value="population"),
            patch.object(populations, "describe_animals", return_value=[row]) as describe,
        ):
            result = populations.find_animals("moose", progress_bar=progress)
        self.assertEqual(result, [row])
        describe.assert_called_once_with("valid", "moose", valid.adf, good=False)
        self.assertEqual(progress.update.call_count, 3)

    def test_blank_reserve_shows_same_popup_as_missing_file(self):
        reserve = SimpleNamespace(
            reserve_key="rancho", filename=Path("population"), parse=Mock(),
            parsed_adf=SimpleNamespace(adf=population_file()),
        )
        missing = adf.FileNotFound(f"{gui.config.FILE_NOT_FOUND}: population")
        with (
            patch.object(gui.adf, "LoadedReserve", side_effect=[reserve, missing]),
            patch.object(gui, "_show_error"),
            patch.object(gui, "_show_popup") as popup,
        ):
            self.assertIsNone(gui._load_reserve(Mock(), "rancho"))
            self.assertIsNone(gui._load_reserve(Mock(), "rancho"))
        self.assertEqual(popup.call_count, 2)
        self.assertEqual(popup.call_args_list[0], popup.call_args_list[1])
        self.assertIn(gui.config.MAP_DATA_NOT_FOUND_INSTRUCTIONS, popup.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
