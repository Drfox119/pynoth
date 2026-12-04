# pynoth

A Dynamic Island / notch for Hyprland, packaged as a local `.deb`.

pynoth is a GTK3 layer-shell overlay at the top center of the screen. It shows:

- clock and notification count
- media info and playback controls from any MPRIS player (`playerctl`)
- album art cached in `~/.cache/pynoth`
- volume from `wpctl`
- notifications from the D-Bus notification monitor / swaync
- optional weather via `PYNOTH_WEATHER_SCRIPT`

## Install

Download `pynoth_1.0.0-1_all.deb` from the GitHub release and run:

```bash
sudo apt install ./pynoth_1.0.0-1_all.deb
```

Then add this to your Hyprland config (for example `~/.config/hypr/UserConfigs/Startup_Apps.conf`):

```
source = /usr/share/hyprland/pynoth.conf
```

That file adds:

```
exec-once = pynoth
bindd = SUPER ALT, N, restart pynoth, exec, pynoth-restart
```

You can copy those lines manually instead of sourcing the file.

## Commands

- `pynoth` — start the notch (usually via Hyprland `exec-once`)
- `pynoth-restart` — kill and relaunch it; bound to `Super+Alt+N` by the snippet

## Build locally

```bash
./build-deb.sh
```

Output: `pynoth_1.0.0-1_all.deb`.

The package is architecture `all` and contains only Python/CSS. Runtime dependencies are resolved by apt at install time.

## Optional environment variables

- `PYNOTH_WEATHER_SCRIPT` — path to a script printing JSON with a `text` field
- `PYNOTH_CACHE_DIR` — album-art/log cache directory (default `~/.cache/pynoth`)
- `PYNOTH_CSS` — path to an alternate `style.css`

## License / attribution

Copyright (c) 2026 Drfox119. Licensed under **CC BY-NC 4.0**.

You may modify and share this work for non-commercial purposes with attribution. You may not sell it or claim it as your own. See [LICENSE](LICENSE) for the full legal text.

This is not a DFSG-free software license. The `.deb` is intended for local/private distribution, not for Debian or Ubuntu archives.
