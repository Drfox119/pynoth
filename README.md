# pynoth

A Dynamic Island / notch for Hyprland, packaged as a local `.deb`.

pynoth is a GTK3 layer-shell overlay at the top center of the screen. It shows:

- clock and notification count
- green dot next to the notification icon while someone is connected to
  this PC over SSH (inbound, established connections to the SSH port)
- media info and playback controls from any MPRIS player (`playerctl`)
- album art cached in `~/.cache/pynoth`
- volume from `wpctl` (click/scroll on the chip, or the expanded slider)
- on hover, a bar-shaped expansion that fits between the Waybar modules:
  power menu, a gear button opening position settings (X/Y offset sliders,
  saved across restarts), volume slider and eye-protection (night light)
  toggle on the
  left; a background-apps button on the right — clicking it opens a panel
  inside the notch with a small (max 20px) icon per app open on another
  workspace, click an icon to show its name, right-click it and choose
  Close to kill that app — plus CPU usage and package temperature, and GPU
  usage and temperature
- notifications from the D-Bus notification monitor / swaync; the notch
  stays expanded (and visible even over a fullscreen window) for as long
  as the swaync panel or a notification popup is open
- drag-and-drop Bluetooth file sending (`blueman-sendto`)
- optional weather via `PYNOTH_WEATHER_SCRIPT`

## Send files via Bluetooth

Drag one or more files from your file manager onto the notch. It expands and
lists your paired Bluetooth devices; click one to send the file(s) over OBEX
Object Push. If nothing is paired yet, choose **Open Bluetooth settings** to
pair a device, then drop the file again.

This needs `blueman` (it provides `blueman-sendto`) and `bluez-obexd`. Both are
listed as recommendations of the package.


## Install

Download `pynoth_1.1.2-1_all.deb` from the GitHub release and run:

```bash
sudo apt install ./pynoth_1.1.2-1_all.deb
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

Output: `pynoth_1.1.2-1_all.deb`.

The package is architecture `all` and contains only Python/CSS. Runtime dependencies are resolved by apt at install time.

## Optional environment variables

- `PYNOTH_WEATHER_SCRIPT` — path to a script printing JSON with a `text` field
- `PYNOTH_CACHE_DIR` — album-art/log cache directory (default `~/.cache/pynoth`)
- `PYNOTH_CSS` — path to an alternate `style.css`
- `PYNOTH_SSH_PORT` — SSH port used for the SSH indicator (default `22`)
- `PYNOTH_EXPANDED_MAX_WIDTH` — max width of the expanded bar (default `920`)
- `PYNOTH_SETTINGS` — settings file for the saved X/Y offsets
  (default `~/.config/pynoth/settings.json`); `PYNOTH_OFFSET_X` /
  `PYNOTH_OFFSET_Y` provide the initial offsets before the file is read
- `PYNOTH_EYE_SCRIPT` — eye-protection toggle script (default
  `~/.config/hypr/scripts/Hyprsunset.sh`, falls back to `hyprsunset`)

## Looks
idle:

<img width="203" height="55" alt="idle" src="https://github.com/user-attachments/assets/23a99007-7a8f-4fb3-b094-6c7d21d98d12" />

-------
With Music on:

<img width="202" height="47" alt="Music on" src="https://github.com/user-attachments/assets/e4e03cc1-4259-4cb3-bee7-e5758f7bfde0" />

-------
expand on new notifications:

<img width="380" height="179" alt="expand on new notifications" src="https://github.com/user-attachments/assets/2994654f-b511-4b4d-9a47-59c03386aabb" />

------

fits the list of HyperLand:

<img width="457" height="774" alt="list" src="https://github.com/user-attachments/assets/c2884a64-202c-4834-bb54-6ed86d83f6e1" />



## License / attribution

Copyright (c) 2026 Drfox119. Licensed under **CC BY-NC 4.0**.

You may modify and share this work for non-commercial purposes with attribution. You may not sell it or claim it as your own. See [LICENSE](LICENSE) for the full legal text.

This is not a DFSG-free software license. The `.deb` is intended for local/private distribution, not for Debian or Ubuntu archives.
