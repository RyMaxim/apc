"""Import game names and translations. Run without --apply to preview changes."""

import argparse
import contextlib
import copy
import json
import logging
import re
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Any, TypeAlias

import polib

from apc import config
from apc.hacks2 import RtpcAnimal, format_fur_keys, get_global_animals, merge_furs, open_rtpc
from apc.logging_config import get_logger
from deca.ff_adf import Adf
from deca.file import ArchiveFile
from deca.hashes import hash32_func

LANGUAGES = {"en_US": 0, "de_DE": 2, "es_ES": 3, "ru_RU": 4, "zh_CN": 9}
ROOT = Path(__file__).resolve().parent
logger = get_logger(__name__)
NameMap: TypeAlias = dict[str, dict[str, str]]
FurDisplays: TypeAlias = dict[str, dict[str, dict[str, dict[str, str]]]]
Translations: TypeAlias = dict[str, dict[str, set[str]]]
Report: TypeAlias = dict[str, list[list[Any]]]
ReserveMap: TypeAlias = dict[str, dict[str, Any]]


class StringLookup:
    """Index the game string lookup by language and hashed identifier."""

    def __init__(self, path: Path) -> None:
        """Deserialize the lookup file and build a hash-to-offset index per locale."""
        adf = Adf()
        with ArchiveFile(path.open("rb")) as stream, contextlib.redirect_stdout(None):
            adf.deserialize(stream)
        data = adf.table_instance_values[0]
        if len(data["Languages"]) <= max(LANGUAGES.values()):
            raise ValueError("The game string lookup does not contain the expected languages")
        self.text = bytes(data["Text"])
        self.indices = {}
        for locale, index in LANGUAGES.items():
            pairs = data["Languages"][index]["SortedPairs"]
            self.indices[locale] = {
                int(pair["Hash"]): int(pair["TextOffset"]) for pair in pairs
            }

    def get(self, identifier: str, *, original_case: bool = False) -> dict[str, str]:
        """Return available localized strings, optionally preserving game capitalization."""
        result = {}
        key = hash32_func(identifier)
        for locale, index in self.indices.items():
            offset = index.get(key)
            if offset is None:
                continue
            if not 0 <= offset < len(self.text):
                raise ValueError(f"Invalid text offset for {identifier}: {offset}")
            end = self.text.find(b"\0", offset)
            if end < 0:
                raise ValueError(f"Unterminated game string for {identifier}")
            value = self.text[offset:end].decode("utf-8").strip()
            if not original_case:
                value = re.sub(r"(?<=[A-Za-z])(['’])S\b", r"\1s", value.title())
            result[locale] = value
        return result


def load(path: Path) -> Any:
    """Read a UTF-8 JSON file and return its decoded contents."""
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, value: Any) -> None:
    """Write a UTF-8 JSON file with readable indentation."""
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def add_translation(
    translations: Translations, values: dict[str, str], suffix: str = ""
) -> str | None:
    """Collect available translations and return the English message ID."""
    english = values.get("en_US")
    if not english:
        return None

    english += suffix
    for locale, value in values.items():
        if value:
            translations[english][locale].add(value + suffix)
    return english


def add_animal_name(
    animal: RtpcAnimal,
    lookup: StringLookup,
    names: NameMap,
    translations: Translations,
    report: Report,
) -> None:
    """Update one animal name or report a missing game string."""
    values = lookup.get(animal.full_name)
    if not values.get("en_US"):
        report["missing_species"].append([animal.name, animal.full_name])
        return

    old_name = names.get(animal.name, {}).get("animal_name")
    new_name = add_translation(translations, values)
    names[animal.name] = {"animal_name": new_name}
    if old_name != new_name:
        report["species_changes"].append([animal.name, old_name, new_name])


def find_trophy_translation(
    lookup: StringLookup, identifier: str, furs: list[dict[str, Any]]
) -> dict[str, str]:
    """Find the ordinary fur string matching a trophy model's identifier."""
    trophy_name = identifier.removeprefix("variation_trophy_").replace("_", "")
    candidates = set()
    prefix = "animal_visual_variation_"
    for fur in furs:
        other_identifier = fur["variation_name"]
        if not other_identifier.startswith(prefix):
            continue
        ordinary_name = other_identifier.removeprefix(prefix).replace("_", "")
        if ordinary_name == trophy_name:
            candidates.add(other_identifier)

    if len(candidates) == 1:
        return lookup.get(next(iter(candidates)))
    return {}


def resolve_fur_translations(
    lookup: StringLookup,
    animal_name: str,
    group: str,
    furs: list[dict[str, Any]],
    report: Report,
) -> list[tuple[dict[str, Any], dict[str, str]]]:
    """Resolve fur strings and record variations without an English name."""
    resolved = []
    for fur in furs:
        identifier = fur["variation_name"]
        values = lookup.get(identifier)
        if not values.get("en_US") and identifier.startswith("variation_trophy_"):
            values = find_trophy_translation(lookup, identifier, furs)
        if not values.get("en_US"):
            report["missing_furs"].append([animal_name, group, fur["index"], identifier])
            continue
        resolved.append((fur, values))
    return resolved


def record_fur_name(
    animal_name: str,
    group: str,
    fur: dict[str, Any],
    new_name: str,
    fur_names: NameMap,
    displays: FurDisplays,
    report: Report,
) -> None:
    """Record a resolved name and report changed names or duplicate keys."""
    key = fur["key"]
    target = displays.setdefault(animal_name, {}).setdefault(group, {})
    if key in target:
        report["ambiguous_furs"].append(
            [animal_name, group, fur["index"], key, "duplicate APC key"]
        )
        return

    target[key] = {"game_name": new_name}
    old_name = fur_names.get(key, {}).get("fur_name")
    if old_name != new_name:
        report["fur_changes"].append(
            [animal_name, group, fur["index"], key, old_name, new_name]
        )


def fur_variant_order(item: tuple[dict[str, Any], dict[str, str]]) -> tuple[bool, int]:
    """Prioritize spawnable furs, then use the game variation index."""
    fur, _ = item
    return fur["probability"] == 0, fur["index"]


def assign_variant_numbers(
    same_name: list[tuple[dict[str, Any], dict[str, str]]],
    animal_name: str,
    group: str,
    report: Report,
) -> dict[int, int]:
    """Assign numbers by fur object identity, preserving suffixes where possible."""
    used_numbers = set()
    # Fur records are dictionaries, so use their object identities as keys.
    numbers = {}
    ordered_furs = sorted(same_name, key=fur_variant_order)

    for fur, _ in ordered_furs:
        match = re.search(r"_(\d+)$", fur["key"])
        number = int(match.group(1)) if match else 1
        if number not in used_numbers:
            numbers[id(fur)] = number
            used_numbers.add(number)

    for fur, _ in ordered_furs:
        if id(fur) in numbers:
            continue
        for number in range(1, len(same_name) + 2):
            if number not in used_numbers:
                break
        numbers[id(fur)] = number
        used_numbers.add(number)
        report["ambiguous_furs"].append(
            [animal_name, group, fur["index"], fur["key"], number]
        )
    return numbers


def add_fur_group(
    lookup: StringLookup,
    animal: RtpcAnimal,
    group: str,
    source: list[dict[str, Any]],
    fur_names: NameMap,
    displays: FurDisplays,
    translations: Translations,
    report: Report,
) -> None:
    """Resolve and record the names for one animal and gender group."""
    # merge_furs can share dictionaries between groups, so isolate each group.
    isolated = {group: copy.deepcopy(source)}
    format_fur_keys(isolated, animal.name)
    resolved = resolve_fur_translations(lookup, animal.name, group, isolated[group], report)
    grouped = defaultdict(list)

    for fur, values in resolved:
        if fur["variation_name"].startswith("variation_trophy_"):
            # Trophy models reuse the corresponding ordinary fur name.
            name = add_translation(translations, values)
            record_fur_name(animal.name, group, fur, name, fur_names, displays, report)
        else:
            grouped[values["en_US"]].append((fur, values))

    for same_name in grouped.values():
        numbers = assign_variant_numbers(same_name, animal.name, group, report)
        for fur, values in sorted(same_name, key=fur_variant_order):
            number = numbers[id(fur)]
            suffix = f" {number}" if len(same_name) > 1 and number != 1 else ""
            name = add_translation(translations, values, suffix)
            record_fur_name(animal.name, group, fur, name, fur_names, displays, report)


def find_translation_conflicts(translations: Translations) -> list[list[Any]]:
    """List English messages with multiple translations for the same locale."""
    conflicts = []
    for english, locales in translations.items():
        for locale, values in locales.items():
            if len(values) > 1:
                conflicts.append([english, locale, sorted(values)])
    return conflicts


def new_locale_translations() -> defaultdict[str, set[str]]:
    """Create a mapping that collects translation candidates for each locale."""
    return defaultdict(set)


def update_shared_fur_names(
    fur_names: NameMap, displays: FurDisplays, report: Report
) -> NameMap:
    """Update globally shared names and report keys with conflicting names."""
    updated_furs = copy.deepcopy(fur_names)
    by_key = defaultdict(set)
    for animal_groups in displays.values():
        for group in animal_groups.values():
            for key, value in group.items():
                by_key[key].add(value["game_name"])

    for key, values in by_key.items():
        if len(values) == 1:
            updated_furs[key] = {"fur_name": next(iter(values))}
        else:
            report["fur_key_conflicts"].append([key, sorted(values)])
    return dict(sorted(updated_furs.items()))


def build_plan(
    lookup: StringLookup,
    animals: list[RtpcAnimal],
    animal_names: NameMap,
    fur_names: NameMap,
) -> tuple[NameMap, NameMap, FurDisplays, Translations, Report]:
    """Prepare shared animal and fur names, translations, and review findings."""
    names = copy.deepcopy(animal_names)
    displays = {}
    translations = defaultdict(new_locale_translations)
    report = {
        "missing_species": [],
        "missing_furs": [],
        "ambiguous_furs": [],
        "fur_key_conflicts": [],
        "translation_conflicts": [],
        "species_changes": [],
        "fur_changes": [],
    }

    for animal in animals:
        add_animal_name(animal, lookup, names, translations, report)
        groups = merge_furs(copy.deepcopy(animal.fur_data), animal.name)
        for group, source in groups.items():
            add_fur_group(
                lookup, animal, group, source, fur_names, displays, translations, report
            )

    known_animals = {animal.name for animal in animals}
    for name in names:
        if name not in known_animals:
            report["missing_species"].append([name, "not in game data"])
    report["translation_conflicts"] = find_translation_conflicts(translations)
    updated_furs = update_shared_fur_names(fur_names, displays, report)
    return names, updated_furs, displays, translations, report


def reserve_string_identifier(path: Path) -> str:
    """Read the display-name string identifier from a reserve file."""
    root = open_rtpc(path)
    for prop in root.prop_table:
        if prop.name_hash != 0xBEE1461F:
            continue
        identifier = prop.data
        if isinstance(identifier, bytes):
            identifier = identifier.decode("utf-8")
        if isinstance(identifier, str) and identifier:
            return identifier
        raise ValueError("missing string identifier")
    raise StopIteration


def reserve_translations(
    lookup: StringLookup, identifier: str
) -> tuple[dict[str, str], bool]:
    """Prefer mixed-case game strings and indicate when case was inferred."""
    alternate = identifier.removesuffix("_uppercase")
    values = lookup.get(identifier)
    inferred_case = False

    if alternate != identifier:
        original = lookup.get(alternate, original_case=True)
        if original.get("en_US"):
            for locale, text in original.items():
                if text:
                    values[locale] = text
        else:
            inferred_case = True
    else:
        values = lookup.get(identifier, original_case=True)
        if values.get("en_US", "").isupper():
            values = lookup.get(identifier)
            inferred_case = True

    return values, inferred_case


def build_reserve_plan(
    lookup: StringLookup,
    reserves: ReserveMap,
    reserve_dir: Path,
    translations: Translations,
    report: Report,
) -> ReserveMap:
    """Resolve each configured index; leave missing or unreadable files unchanged."""
    result = copy.deepcopy(reserves)
    report.update(missing_reserves=[], reserve_changes=[], reserve_inferred_case=[])

    for key, details in result.items():
        path = reserve_dir / f"reserve_{details['index']}.bin"
        if not path.is_file():
            report["missing_reserves"].append([key, str(path), "file missing"])
            continue
        try:
            identifier = reserve_string_identifier(path)
            values, inferred_case = reserve_translations(lookup, identifier)
            if inferred_case:
                report["reserve_inferred_case"].append([key, identifier])
            if not values.get("en_US"):
                raise ValueError(f"no English string for {identifier}")
        except (OSError, ValueError, UnicodeError, StopIteration, KeyError, IndexError) as exc:
            report["missing_reserves"].append([key, str(path), str(exc) or "identifier missing"])
            continue

        old_name = details["reserve_name"]
        new_name = add_translation(translations, values)
        details["reserve_name"] = new_name
        if old_name != new_name:
            report["reserve_changes"].append([key, old_name, new_name, identifier])

    report["translation_conflicts"] = find_translation_conflicts(translations)
    return result


def read_game_context_entries(locale_dir: Path) -> dict[str, dict[str, polib.POEntry]]:
    """Save legacy game-context translations before Babel updates the catalogs."""
    existing = {}
    for locale in LANGUAGES:
        path = locale_dir / locale / "LC_MESSAGES" / "apc.po"
        catalog = polib.pofile(str(path))
        entries = {}
        for entry in catalog:
            if entry.msgctxt == "game" and not entry.obsolete:
                entries[entry.msgid] = copy.deepcopy(entry)
        existing[locale] = entries
    return existing


def refresh_babel_catalogs(locale_dir: Path) -> None:
    """Extract messages and update each locale's PO catalog with Babel."""
    template = locale_dir / "apc.pot"
    subprocess.run(
        [
            "pybabel", "extract", "-o", str(template),
            "-F", str(ROOT / "babel.cfg"), "-k", "translate", "apc",
        ],
        cwd=ROOT.parent,
        check=True,
    )
    subprocess.run(
        [
            "pybabel", "update", "--domain=apc", "-d", str(locale_dir),
            "-i", str(template), "--no-fuzzy-matching",
        ],
        check=True,
    )


def update_locale_catalog(
    path: Path,
    locale: str,
    translations: Translations,
    previous_entries: dict[str, polib.POEntry],
) -> None:
    """Insert game translations and migrate legacy contextual entries."""
    catalog = polib.pofile(str(path))
    for entry in list(catalog):
        if entry.msgctxt == "game":
            catalog.remove(entry)
            continue
        if entry.msgctxt is not None or entry.obsolete:
            continue

        candidates = translations.get(entry.msgid, {}).get(locale, set())
        if len(candidates) == 1:
            entry.msgstr = next(iter(candidates))
        elif not candidates and entry.msgid in previous_entries:
            entry.msgstr = previous_entries[entry.msgid].msgstr
        else:
            continue
        if "fuzzy" in entry.flags:
            entry.flags.remove("fuzzy")
    catalog.save(str(path))


def update_catalogs(translations: Translations) -> None:
    """Refresh gettext catalogs and insert available game translations."""
    locale_dir = ROOT / "locale"
    # Preserve legacy contextual translations when a source reserve is missing.
    previous_entries = read_game_context_entries(locale_dir)
    refresh_babel_catalogs(locale_dir)
    for locale in LANGUAGES:
        path = locale_dir / locale / "LC_MESSAGES" / "apc.po"
        update_locale_catalog(path, locale, translations, previous_entries[locale])


def main() -> None:
    """Preview or apply a game translation import from command-line arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--lookup", type=Path, default=ROOT / "config" / "string_ids.stringlookup"
    )
    parser.add_argument(
        "--reserve-dir", type=Path, default=ROOT / "config",
        help="directory containing reserve_<index>.bin files",
    )
    parser.add_argument(
        "--apply", action="store_true",
        help="write config and PO files after preparing the report",
    )
    parser.add_argument("--report", type=Path, help="write the complete JSON report to this path")
    args = parser.parse_args()
    logging.getLogger("apc.hacks2").setLevel(logging.ERROR)
    if not args.lookup.is_file():
        parser.error(f"game string lookup not found: {args.lookup}. Supply --lookup with the extracted file")
    if not config.GLOBAL_ANIMAL_TYPES.is_file():
        parser.error(f"game animal data not found: {config.GLOBAL_ANIMAL_TYPES}")
    lookup = StringLookup(args.lookup)
    animal_names = load(ROOT / "config" / "animal_names.json")
    fur_names = load(ROOT / "config" / "fur_names.json")
    animals = get_global_animals()
    names, furs, displays, translations, report = build_plan(
        lookup, animals, animal_names, fur_names
    )
    reserve_details = load(ROOT / "config" / "reserve_details.json")
    reserves = build_reserve_plan(
        lookup, reserve_details, args.reserve_dir, translations, report
    )
    if args.report:
        save(args.report, report)
    summary = "\n".join(f"{key}: {len(value)}" for key, value in report.items())
    logger.info("Import summary:\n%s", summary)
    if args.apply:
        if report["fur_key_conflicts"] or report["translation_conflicts"]:
            parser.error("conflicting game names or translations; review the preview report before updating")
        save(ROOT / "config" / "animal_names.json", names)
        save(ROOT / "config" / "fur_names.json", furs)
        save(ROOT / "config" / "reserve_details.json", reserves)
        update_catalogs(translations)
        logger.info("Updated game names and PO catalogs; compile the catalogs to use them.")
    else:
        logger.info("Preview only; pass --apply to update files.")


if __name__ == "__main__":
    main()
