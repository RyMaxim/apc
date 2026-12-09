# Animal Population Changer - Revived

A GUI tool to modify attributes of animals across all reserves in *theHunter: Call of the Wild (COTW)*

Release builds are available in multiple locations:
* GitHub: https://github.com/RyMaxim/apc/releases
* NexusMods: https://www.nexusmods.com/thehuntercallofthewild/mods/440

![Screenshot](screenshot.png)

## Features

The following mods are possible with this tool:
1. Make an animal a Great One.
1. Make an animal a Diamond.
1. Make an animal have a rare fur.
1. Make a female animal a male.
1. Make a male a female.

Modded population files can be found in a `mods` folder in the same directory you are running the tool.

## Limitations:

* This tool was tested on Windows 11 with the game installed via Steam. It is smart enough to also look where Epic Games saves its files too. If your game files are saved somewhere else besides where Steam or Epic saves them, use the `Configure Game Path` button.
* The species that use the newer TruRACS trophy system may not become a diamond. This is an area where I am still doing research to figure out how exactly to manipulate.
* Antivirus software may flag the executable. PyInstaller-built applications can trigger false positives; verify that you downloaded the release from a trusted source, or install from the wheel or build from source.

## How To Build

> **NOTE:** This was built and tested with Python 3.12

1. Install `hatch`: https://hatch.pypa.io/latest/install
1. Set up the virtual environment:
   ```
   hatch env create
   ```
1. Run the application to test:
   ```
   hatch run apcgui
   ```
1. Build and package the application. The `apcgui_X.Y.Z.7z` file will be placed in `\dist`
   ```
   hatch run build:build
   hatch run build:pack
   ```

## Translations

The translation framework uses [Babel](https://github.com/python-babel/babel). Translations are available in English, German, Spanish, Russian, and Simplified Chinese.

* Animal, fur, and reserve names are pulled directly from game data where available. Some formatting converts all-caps names to title case ("Rocky Mountain Elk" instead of `ROCKY MOUNTAIN ELK`) and distinguishes fur variations. For example, alligators have five separate Piebald patterns that are all called `PIEBALD` in the game files.
* Remaining empty translations, including interface text, are generated using the unofficial [googletrans-curl](https://pypi.org/project/googletrans-curl/) client for Google Translate. This service does not require a Google Cloud account or API key, but may be rate-limited or change without notice.

### Updating Translation Data

To update the translation data and compile the files for APC:

1. Extract the following files using DECA or another modding tool:

   * `global/global_animal_types.blo`
   * `settings/hp_settings/string_ids.stringlookup`
   * `settings/hp_settings/reserve_XX.bin` (extract all reserve files to update every reserve name)

2. Place the files in `apc/config`.
3. Run this command to update translation data for all supported languages and compile the catalogs:

   ```
   hatch run translate
   ```

The global animal and stringlookup files are required. Reserve files are optional: missing files are reported, and their existing names and translations are retained. Use files from the same game version.

This command updates names and translations; it does not refresh animal scoring data or fur probabilities. Run `hacks2.update_global_animal_data()` separately when that data needs to be updated.

### Manually Editing Translations

The translation files are located in `apc/locale/<language>/LC_MESSAGES/apc.po`. Individual translations can be edited directly, but the `apc.mo` files must be recompiled for APC to read the changes.

* When `hatch run translate` resolves an animal, fur, or reserve name in the game data, its game translation replaces the matching PO entry. Unresolved names retain their existing translations. Interface translations are generally retained, although an interface string that shares the same English message as a game name also shares its translation entry.
* Google Translate fills remaining empty non-English entries, including new interface text and unresolved game names. It does not overwrite nonempty translations.
* To compile manually-edited catalogs without reimporting game names, run `hatch run python -m babel.messages.frontend compile --domain=apc --directory=apc/locale`.
* Preview the game import and write a detailed review report with `hatch run python -m apc.extract_translations --report translation-report.json`.

## Credits

This project would not exist without several generous developers that chose to open-source their tools and mods:
* [**cpypasta**](https://github.com/cpypasta): Developer of the original [Animal Population Changer](https://github.com/cpypasta/apc) that this is forked from
* [**kk49**](https://github.com/kk49): This project relies heavily on the wonderful [DECA](https://github.com/kk49/deca) to extract and modify game files
* [**xpltive**](https://github.com/xpltive)/[**0xsthsth1337**](https://next.nexusmods.com/profile/0xSthSth1337): Cracked the fur type algorithm, shared their code, and assisted greatly with understanding fur seed generation
