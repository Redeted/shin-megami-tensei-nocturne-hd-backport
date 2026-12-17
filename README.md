# Shin Megami Tensei III: Nocturne HD Backport (PS2)

Small research project, not confirmed as fully playable. Brings features of *Shin Megami Tensei III: Nocturne HD Remaster* to the US PS2 disc:

- **Voice acting:** HD's English or Japanese voices.
- **Manual skill inheritance:** choose the skills a fused demon inherits.
- **Merciful difficulty:** selectable at New Game.
- **HD's script translated:** Spanish, French, German or Italian, or keep the original English script.

## Requirements
- Your own **Shin Megami Tensei III: Nocturne** US PS2 disc image (SLUS-20911), unmodified.
- Your own **Shin Megami Tensei III: Nocturne HD Remaster** installed from Steam.
- Windows, [Python 3.10+](https://www.python.org/downloads/) and [Go](https://go.dev/dl/).

## Usage
```
python -m pip install -r requirements.txt
python backport.py --iso "path\to\Nocturne (USA).iso" --hd "path\to\Nocturne HD" --spanish --voice-en
```
- `--hd`: the game's install folder (Steam: right-click the game > Manage > Browse local files).
- Language: `--spanish`, `--french`, `--german`, `--italian`, or `--english` (original PS2 script).
- Voices: `--voice-en` or `--voice-jp`.
- `--out "file.iso"` chooses the output file. Your original disc image is never changed.

The first run takes a while and keeps its files in `work/`; later runs reuse them.

Tested on PCSX2; playability on real hardware is still unconfirmed. No full playthrough has been done, so please
report problems as [issues](../../issues) (a memory card save or savestate near the problem helps).

## Building from source
See [DEVELOPMENT.md](DEVELOPMENT.md).

## Credits
- **Original game:** ATLUS.
- **Direction and playtesting:** Redeted.
- **Tools, patches and the translations of lines HD doesn't have:** Claude (Anthropic), via Claude Code.
- **[Atlus-Script-Tools](https://github.com/tge-was-taken/Atlus-Script-Tools)** by TGE and contributors (downloaded during the build, not included).

## Legal
This is an unofficial, non-commercial fan project. It is not affiliated with or endorsed by Atlus, SEGA or any rights holder; *Shin Megami Tensei III: Nocturne* and all related names and assets belong to their respective owners. Please support the official releases.

- The repository contains **no game data**. The script, voices and other assets are read from copies you supply yourself. Use only a disc image created from media you own, where permitted by applicable law.
- Never share patched disc images.

The tools and patches written for this project are released under the [MIT licence](LICENSE).
