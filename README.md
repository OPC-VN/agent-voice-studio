# Agent Voice Studio

A voice-production process an AI agent runs end to end: from hours of raw recordings to a
verified speaking voice whose delivery you control from inside the script.

**[Tiếng Việt](README.vi.md)** · [Guide](GUIDE.md) · [Website](https://opc-os.one/sites/plugins/agent-voice-studio/) · MIT

## Get started in the OpcOS ecosystem

- **Integrated in OpcOS:** The OpcOS resolver uses `workspace.station.json` to locate the station and keep working data outside the repository.
- **Standalone (without OpcOS):** Ignore OpcOS integration and follow [GUIDE.md](GUIDE.md); runtime dependencies and station outputs stay self-contained under your own local station folder.

[User guide](GUIDE.md) · [Ecosystem role](ECOSYSTEM.md) · [Explore OpcOS](https://opc-os.one/)

---

## What this is

Cloning a voice is easy. Getting a voice that reads *your* text correctly, sounds different
when the meaning is different, and does the same thing twice — that is the hard part, and
that is what this is.

Four things it gives you:

**A way to find the styles already in someone's voice.** People do not have one delivery.
They explain, they persuade, they narrate, they demonstrate. Mining separates those out of
long recordings by measured prosody rather than by guesswork.

**Six automatic gates instead of a human ear.** A reference clip is not an input among many —
it *is* the voice, and everything downstream inherits its faults. Every candidate is checked
by machine, including a round trip through speech recognition.

**Delivery control from inside the script.** Markers in the text switch which reference clip
speaks each passage. The caller picks one profile name; the writing decides the delivery.

**A Vietnamese pronunciation ruleset that was measured, not guessed.** Every rule was
established by synthesizing text and transcribing the audio back. The measurements are in
the table, including the ones that overturned an earlier belief.

## What it is not

Not an engine — you install that yourself. Not a hosted service. Not a source of voices:
this repository contains **no audio at all**, by design.

Also not one piece of a suite you have to install whole. This repository stands alone:
install it when you need a speaking voice, and only then. A content pipeline (for example
`agent-marketing-team`) *can* call it through the shared contract — exit code plus a final
JSON line on stdout — when it is present, but that pipeline runs fine without it and says
plainly that the voice capability is missing rather than failing mid-run. There is no
required install order and no bundle.

## Install

**Let your AI agent do it.** Paste this into Claude Code, Codex or Antigravity. The agent
follows [`INSTALL.md`](INSTALL.md): it checks the machine, asks before installing anything or
downloading the engine, lets *you* choose where the voice station lives, and reports every
`voice-studio doctor` line. Windows and macOS.

```text
Install Agent Voice Studio on this machine (Windows or macOS) for the AI app you are running in.
Single source: https://github.com/OPC-VN/agent-voice-studio
First read, then follow every step of the agent guide at
https://raw.githubusercontent.com/OPC-VN/agent-voice-studio/main/INSTALL.md
(if the link cannot be opened, clone the repo and read its INSTALL.md).
Ask me before installing software, anything needing admin rights, downloading the multi-GB engine,
or choosing where the voice station lives. Do not change system policy, do not download-and-run
scripts, never read or write passwords, keys or .env files. Run voice-studio doctor and copy every
line; on any error stop and explain in plain words. Finish with a summary: repo path, station
location, doctor result, software added, and what I need to do next.
```

By hand (Vietnamese walkthrough: [`START-HERE.md`](START-HERE.md)):

```bash
git clone https://github.com/OPC-VN/agent-voice-studio
cd agent-voice-studio
```

Create a venv, install torch for your OS plus `omnivoice==0.2.1`, then install the package and
set up a voice station. Step-by-step (Vietnamese): [`docs/INSTALL.md`](docs/INSTALL.md) — which
venv, the two station modes, the `.env` template, and what has actually been run on which
platform. The engine-specific steps, the weights licence warning (CC-BY-NC) and two traps that
cost real time are in
[`skills/voice-routing/references/install-omnivoice.md`](skills/voice-routing/references/install-omnivoice.md).

```bash
pip install -e .          # inside the engine venv — provides the voice-studio command
voice-studio init         # asks: station inside the repo (embedded, recommended) or outside (separate)
voice-studio doctor       # tells you what is still missing
```

`-e` is for a development machine and for an embedded machine (voice installed into the video
repo's venv, even when it runs on a schedule). Only a **Windows workshop machine with its own
voice station** that runs `voice-studio` on a schedule installs a **copy** (no `-e`), so editing or
pulling the repo never changes a run in progress — the one rule, with Windows and macOS commands,
lives in
[`docs/INSTALL.md` section 3](docs/INSTALL.md#3-cài-package---e-hay-bản-sao).

`init` **presents a two-option table before doing anything**, rather than asking an open
question. `embedded` — station at `<repo>/workspaces/`, configuration in `<repo>/.env` — is
the **recommendation**: unless the machine sets `OPCOS_WORKSPACES`, press Enter and you are done, with no variables to set.
Choose `separate` when you work across machines, are comfortable with the technical side, or
this repository is your own public fork. With nobody to answer (CI, a scheduled task) and `OPCOS_WORKSPACES` unset, `init`
prints that table and **exits with code 2 without writing a byte** — an installing agent must
show the table to the user instead of choosing silently. When `OPCOS_WORKSPACES` is set the
OpcOS resolver supplies the destination for `--yes` and unattended setup.

Use `voice-studio doctor` to see the station and its source. From a plugin checkout,
`python "<plugin root>/scripts/station_resolve.py" slot profiles` prints the profile directory.
The `music` and `out` slots locate the background music library and output directory.

`embedded` means clone-and-run: `init` lays down the station tree and copies `.env.example`
to `<repo>/.env` for you to fill in. Both `workspaces/` and `.env` are blocked by
`.gitignore` and again by the `pre-commit` hook. `.env` holds **paths and configuration**,
never tokens.

The station holds your voices (`profiles/<name>/voice/`, one folder per voice with its raw recordings, lab, reports and products), background music (`music/`), output and archive — every folder is described in
[`docs/WORKSPACE.md`](docs/WORKSPACE.md). An older station (flat `omnivoice/voices`) keeps working; move it with `voice-studio station migrate-layout`. Generating background music: [`docs/bgm-generation.md`](docs/bgm-generation.md).

As an agent plugin:

```bash
# Claude Code
claude plugin marketplace add OPC-VN/agent-voice-studio
claude plugin install agent-voice-studio@agent-voice-studio

# Codex
codex plugin marketplace add OPC-VN/agent-voice-studio
codex plugin install agent-voice-studio@agent-voice-studio
```

## Use

```bash
voice-studio lab mine  --dir recordings/ --name narrator   # find the speaking styles
voice-studio lab build --name narrator --mode new          # gate clips, build the profile
voice-studio speak --file script.txt --profile narrator --out out.mp3
```

Mining and building happen once per voice. Writing and speaking happen every time.

### The `voice-studio` command (package `voice_studio`)

The same tools behind one command, run with the engine venv's python
(`python -m voice_studio …` until the command is installed):

This is the whole list — the same one `voice-studio --help` prints, and a test keeps the two
from drifting apart:

| Command | Does |
|---|---|
| `speak` | text → audio file (the stable contract, `--json`, exit codes 0/1/2/3) |
| `listen` | audio → transcript + voice critique + spoken reply (`--json`) |
| `chapters` | export chapter timestamps, with optional AAC audiobook (`--m4b`) |
| `narrate` | silent video + narration → MP4 with voice (+ background music) |
| `make-profile` | build a voice profile from a recording / video / instruction |
| `clone` | build a profile from long media or a URL — **requires `--consent`** |
| `verify` | run one reference clip through the six gates |
| `reftext` | punctuate the reference text according to the real pauses |
| `clean` | isolate the voice + denoise a reference clip (see `voice_studio/clean/README.md`) |
| `bgm` | background-music library: `list` \| `pick <style>` |
| `tts` | read one sentence straight to a file |
| `ui` | a local web page for quick listening |
| `doctor` | check the station, name the install step still missing |
| `mcp` | run an MCP server (stdio) for an agent |
| `lab` | the multi-style builder: `mine` \| `build` \| `split` \| `organize` |
| `init` | lay out a station (embedded \| separate) + `station.json` |
| `export` | pack personal voices to move machines (`--personal`) |
| `import` | unpack a personal voice pack |
| `backup` | zip the whole station (no venv/cache/out) |
| `migrate` | move an embedded station out of the repo |
| `profiles` | `profiles list [--json]`: voice profiles of the station (new `profiles/<name>/voice/` layout + old flat store), default, marker count |
| `station` | `station migrate-layout [--dry-run\|--apply\|--undo]`: move an old station (flat `omnivoice/voices`, `assets/bgm`) to the `profiles/` + `music/` tree, with a ledger and exact undo |
| `update` | update the clone (`git pull --ff-only`) |
| `uninstall` | remove the package + pre-commit hook, **keep** the station and voices (`--dry-run` to preview) |

```bash
voice-studio speak --text "Xin chào" --profile narrator --out a.wav --json   # for other pipelines
voice-studio narrate --video silent.mp4 --file script.txt --out final.mp4 --json
voice-studio chapters --manifest episode.json --out-dir out/episode --m4b --json
voice-studio make-profile --audio rec.wav --start 120 --dur 18 --name narrator
voice-studio clone --file talk.m4a --name narrator --consent
voice-studio lab mine|build|split|organize …     # the multi-style builder above
voice-studio export --personal --out voices.zip  # move machines: voices + music + station.json
```

`chapters` writes `chapters.txt` for a YouTube description and UTF-8 `chapters.json`. Use
a story manifest with `audio` (relative to the manifest or absolute) and
`chapters[].title/start/dur` with times measured in seconds from the start of the audio.
If the first chapter follows an intro, JSON, M4B, and CUE preserve its original time.
The YouTube text starts that chapter at `00:00:00`, including the intro in the first section.
For a directory of tracks,
use `--audio-dir tracks` in place of `--manifest`. Files are sorted by name and paired
with one `HH:MM:SS Title` line per file in `tracks/chapters.txt` (or `--chapters-file`).
The command calculates actual boundaries from decoded samples. `--m4b` also writes
`chapters.m4b` and `chapters.cue`. FFmpeg is required for directory input and M4B.
M4B with an intro: chapter times were checked with FFmpeg only; playback in VLC,
Apple Books, iOS and other players is **not yet tested**.

`speak`/`narrate` are the **stable contract** for other pipelines: `--json` prints exactly one
JSON line as the last line of stdout, logs go to stderr, exit codes `0` ok · `1` engine error ·
`2` bad call/config (missing profile, empty text) · `3` station/engine not installed. The old
`python studio/*.py` commands still work (they are aliases). `clone` and `make-profile` are for
**consented** voices only — see rule 4.

An agent with the plugin installed reads `skills/voice-routing/SKILL.md` and loads only the
reference the current step needs.

## Rules

These are not advice. The first three are why this process exists; the fourth is a condition
of using it.

1. **Never trust your ear — measure.** Synthesize, transcribe back, compare. "Sounds better"
   is not a result.
2. **Pin the seed.** The engine is not reproducible by default. An unpinned comparison
   measures sampling noise.
3. **A bad reference clip poisons everything built from it.** Never wave one through.
4. **Clone only your own voice, or one whose owner agreed in writing.** `clone` and
   `make-profile` are for consented voices only; `clone` demands an explicit `--consent` flag so
   nobody does it by accident. Asking **before** you clone somebody else's voice is a condition
   of using this repository, not a step to skip when you are in a hurry.
5. **Check the licence of every model checkpoint you download.** Weights are licensed separately
   from the code that loads them — see [Acknowledgments](#acknowledgments).

This repository ships **no audio at all**, and a test gate blocks real profile names, machine
paths and `*.wav` / `*.mp3` / `*.pt` files before a commit can go through.

## Acknowledgments

This project orchestrates engines you install yourself; it bundles none of their code.

- [OmniVoice](https://github.com/k2-fsa/OmniVoice) (k2-fsa) — Apache-2.0 — synthesis and cloning
- [ClearerVoice-Studio](https://github.com/modelscope/ClearerVoice-Studio) (modelscope) — Apache-2.0 — enhancement
- [python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator) (nomadkaraoke) — MIT — separation

**Model weights are licensed separately from the code that loads them**, and some separation
variants are non-commercial. Check the licence of every checkpoint you download before using
its output commercially.

## Author

**Nguyễn Quang Đức** (Tobi) — founder and CEO of KPIM and co-founder of COMPA Class; Data/AI practitioner and instructor in Vietnam.

Website: https://opc-os.one/ · GitHub: [OPC-VN](https://github.com/OPC-VN) · Contact: ducnguyen.ams@gmail.com

## Licence

MIT — see [LICENSE](LICENSE).

## 🤝 ACD Ecosystem Integration

Khai báo vai của repo trong hệ thống nhiều repo ACD (Role, Upstream, Downstream, Bundles, Handoff) tại [ECOSYSTEM.md](ECOSYSTEM.md).
