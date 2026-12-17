# Development

`backport.py` runs every step below. This page is for changing the tools or adding a language.

## Layout
| Path | Holds |
|---|---|
| `backport.py` | the command: checks the inputs, prepares `work/`, builds one language, writes the ISO |
| `tools/` | the tools (run from `tools/`, Python 3.10+; `paths.py` takes the ISO and HD paths from `NOCTURNE_ISO` / `NOCTURNE_HD`) |
| `tools/lang/<lang>.json` | hand-made text per language (see below) |
| `tools/adpcmenc/` | SPU-ADPCM encoder in Go, built on the first run |
| `data/` | language-neutral maps (ids and addresses only), copied into `work/` |
| `work/` | everything generated: extracted files, caches, logs, outputs. Never commit it |

## Preparation (once)
1. Atlus-Script-Tools v1.1.1 is downloaded to `work/tools/`. Its compiler and decompiler (`-Library SMT3`) handle every script.
2. `dds3.py` extracts `SLUS_209.11`, `font0/1.fnt` and every `.bf` / `.bmd` from the disc (`DDS3.DDT` + `DDS3.IMG`).
3. `decomp_all.py` decompiles them twice: `work/ps2/src` (`-Matching`, byte-exact round trip, the base for the text) and `work/ps2/decomp`.
4. `elfbmd.py extract` carves the 81 message files embedded in the ELF (help text, negotiation, battle talk).
5. `dump_all_text.py` reads HD's `localize_text` assets into `work/steam/text_<lang>.json` (always `en`, plus the target).
6. `fontbuild.py` (with `fontgen.py`, `fnt.py`) adds the accented letters and condensed copies of every glyph to `font0/1.fnt`, in glyph slots of unused Korean characters (`data/font_slots.json`). It writes `work/out/fontmap.json`, which `charmap.py` reads.

## Language build (`buildlang.py LANG`)
| Step | Does |
|---|---|
| `hd2ps2` | rewrites every field/event script message with HD's text (tags, word wrap to the PS2 box, re-paging) and adds the voice codes `[f 0 25 N]`; compiles to `work/out/<lang>/dds3` |
| `lbpack` | repacks the compressed field script chunks inside the `.LB` field packs |
| `elfpatch` | item, skill, demon and menu names and help in the ELF's string tables (`data/elf_tables.json`); overflow goes to an extra ELF segment (`elfext.py`) |
| `elfbmd`, `elfpack`, `elfcheck` | the embedded message files: rewrite, repack into freed space within the relocation table's reach, then check them the way the game reads them |
| `elfrecords` | place names and other fixed-width records |
| `tmxtext` | texture labels (menus, Cathedral, title), drawn with the system fonts |
| `voice` | mixes HD's voices into the audio of the two movies HD voices (E727, E617) and retimes their subtitles |
| `voicepack` | HD's clips -> PS2 ADPCM stream files `sound/VO/XXXX` (22.05 kHz stereo; cached in `work/voice/adb_<voice>`) |
| `voicehook` | ELF hook that plays the clip of a message code when its page opens |
| `merciful`, `cfgdiff` | Merciful in the New Game mode select and in Config |
| `inherit` | manual skill inheritance in the Cathedral of Shadows |
| `isopatch` | writes the new files past the disc's padding (`DUMMY.DAT`) and rebuilds `DDS3.DDT`; every untouched file keeps its LBA |

`--english` (`LANG en`) keeps the original script: `hd2ps2 --keep-text` only adds the voice codes (each PS2 page gets the clip of the HD page it matches), and the ELF is the original one plus the voiced battle lines.

## Maps in `data/`
Generated once from the English HD text, then fixed by hand where the alignment was wrong. The build uses them as they are.
- `table_map.json`: PS2 pages of label-less tables (shops, Cathedral, compendium, ELF message files) -> HD rows. Built by `tables.py` and `elfbmd.py map`.
- `dialog_map.json`, `page_map.json`: PS2 dialogs and pages the label matching (`msgmatch.py`) gets wrong -> HD rows.
- `elf_tables.json`: ELF string pointer tables -> HD tables (`elftext.py`, plus the manual entries in it).
- `font_slots.json`: the font slots that may be replaced.
- `voice/ids.json`: the clip numbers used by the voice codes. **Append only**: a number must never change.
- `voice/inventory.json`, `voice/overwrite.json`: clip -> HD bundle, and text rows HD voices with another clip (`voicepack.py inventory | maniax | in | overwrite`).

## Language files (`tools/lang/<lang>.json`)
Spanish also has some entries inside the tools (`hd2ps2.OPTION_EXTRA`, `elfrecords.SHORT`, `tmxtext`).
| Section | Holds |
|---|---|
| `pages` | `{script: {dialog: {page: text}}}` for lines HD doesn't have in that language |
| `options` | choice options with no HD row: `{english option (lower case): translation}` |
| `rows` | HD rows rewritten to fit the PS2 boxes: `{"bundle:ASSET|ROW": text}` |
| `short` | shortened place names for fixed-width records |
| `labels` | texture labels: `{"texture|english" or "english": text}` |
| `screens` | whole texture screens (the disclaimer) |
| `elfcode` | messages built in ELF code (memory card, name entry) |

`langtext.py find LANG TEXT` finds the HD row that holds a text.

## Adding a language
1. Add it to `LANGS` in `backport.py`. A language needs every character of its HD script in the font (`fontbuild.EXTRA` and the accent list in `fontgen.py`).
2. Run `python backport.py ... --<language> --voice-en` once to prepare `work/`, then iterate with `python tools/buildlang.py LANG --text-only`.
3. Fill `tools/lang/<lang>.json` until these logs are clean:
   - `work/out/<lang>/build.log`: no `COMPILE FAIL`, no `DOES NOT FIT`, `0 broken` from `elfcheck`;
   - `python tools/fitcheck.py LANG`: nothing wider or longer than the tested Spanish build;
   - `python tools/leftovers.py LANG`: the English pages left.

## Notes
- The ELF grows: the extra segment at `0x5a0340` holds overflow strings and the moved message files; the heap start is moved past it.
- Glyph `i` of the extended font is written as the two bytes `0x80 + i // 128, 0x80 + i % 128`.
- PCSX2 identifies the game by the ELF's CRC, which changes: per-game settings and cheats made for the original disc don't apply.
