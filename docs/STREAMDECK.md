# The Stream Deck ready variant

This repository builds two Blender extensions from the same code: **BlueBerry**, the bridge alone
(see the [README](../README.md)), and **BananaDeck**, the same bridge with everything
[BananaDeck](https://github.com/JaiPasDBlaZz/BananaDeck) needs on the Blender side: the Stream Deck
plugin, its installer, the “Add to deck” menus and the tools for profiles and pages. This page
describes what that second variant adds.

Install one or the other. If both are enabled, BananaDeck runs and BlueBerry stands down: its
preferences say so. Neither ever disables the other.

## Installation

1. Install the app that drives the Stream Deck: the **Elgato Stream Deck** app 6.6 or later
   (Windows, macOS) or **OpenDeck** (Linux, see [Linux](#linux)).
2. Drag `BananaDeck-addon-0.1.0.zip` into the Blender window and confirm.
3. Open **Edit ▸ Preferences ▸ Add-ons ▸ BananaDeck** and click **Install everything**. A window
   lists what will be done on your computer before you confirm.

With the Elgato app, its own window then asks you to confirm the plugin. With OpenDeck, the plugin
and the pages are copied for you.

The Stream Deck then changes page with the mode (Object, Edit, Sculpt…) and with the editor under
the mouse (Shader Editor, Timeline, Graph Editor…). Pages, keys and settings are described in the
[BananaDeck user guide](https://github.com/JaiPasDBlaZz/BananaDeck/blob/main/docs/USER_GUIDE.md).

The installer never runs anything that needs administrator rights, and never overwrites a page you
already have. When something is missing, it shows the link or the command to run. To leave a Stream
Deck alone (OpenDeck), uncheck it under **Blender pages on** before installing.

The plugin is embedded in the add-on for Windows, macOS and Linux. Under **Advanced**,
**Build from source** compiles it on your computer instead (for developers; installs Rust with
rustup if it is missing). Set **Plugin sources** to a local clone of BananaDeck: downloading the
plugin or its sources from GitHub only works once that repository is public and has a release.

After an update of the add-on, the preferences say when it brings a newer Stream Deck plugin than
the one installed: **Update the Stream Deck plugin** installs it.

## Add to deck

Right-click a tool, an operator, a property, a menu
button, a brush, a material, an object or a node group, then **Add to deck** puts it on a **Slot** key
of your Stream Deck. It also works in the Asset Browser. With several Stream Decks, the menu groups the
Slots by deck.

## Profiles and pages

In the preferences of the add-on:

- The **first installation assistant** opens by itself the first time the add-on runs on a
  computer, never after an update (a marker is kept in Blender's configuration folder,
  `bananadeck/first-install.json`). It is shown in the Preferences window, in place of the
  settings of the add-on: Hello, the Stream Decks, the pages of each one, then the installation,
  shown while it runs; the window closes by itself at the end. With the Elgato app the Stream
  Decks are only known once the plugin runs, so they are chosen right after the installation.
  `BANANADECK_NO_FIRST_RUN=1` in the environment turns it off.
- **Choose decks and pages** is an assistant in three steps: the Stream Decks that get the Blender
  pages, the pages of each one, a summary. **Install everything** opens it first (OpenDeck). The pages
  of each deck are listed under it: take one away, or change the modes and editors that show it. In a
  mode or an editor whose page is left out, the deck keeps the page it shows. **Pages follow** chooses
  what changes the page: the modes only, or the modes and the editor under the mouse. With OpenDeck
  only the chosen pages are copied, and a page taken away is moved to `bananadeck-replaced-<date>/`
  when OpenDeck is closed. In the Elgato app the profile keeps every page, only the chosen ones are shown;
  the app must be open, with the plugin installed.
- **Export** saves a profile as it is now, with your keys, settings and icons, in a
  `.streamDeckProfile` file: from OpenDeck to the Elgato app, or from the Elgato app to OpenDeck.
  With OpenDeck, **Export an OpenDeck profile for OpenDeck** saves it as a `.zip` of its pages
  instead, for another computer with OpenDeck: the keys of every plugin stay, also those that
  only exist in OpenDeck.
- **Install** opens such a file on the other computer. Choose the pages you want, in a new profile or
  in the existing one (OpenDeck), whose replaced pages are kept in `bananadeck-replaced-<date>/`.
- **New page** (OpenDeck) adds a page and connects it to the modes and editors you choose: it is shown
  each time you use them.

## Sharing pages with other people

- **Share pages with the community** makes a file of the pages you choose, with a name, your name
  and a description. **Format** chooses the file: a `.streamDeckProfile` like the one **Export**
  makes, or a `.zip` of OpenDeck pages. Both are shared under the CC BY 4.0 license, and the
  add-on installs both in either app. The Python files run by your **Run custom script** keys go in the file, so
  everyone can read them. The paths of your computer do not: the window tells you if a key still
  holds one, or uses an asset of your own library.
- **Install pages someone shared** opens such a file. You see who made the pages, with which
  Blender, and what the keys of each page do, then choose the pages and where they go, as for
  **Install**. Nothing replaces a page of yours unless you ask for it.
  Both buttons also open a `.zip` of pages made for OpenDeck, such as the OpenDeck download of
  the website, for one page or a whole profile, whichever app you use.

**Scripts.** A script can do anything on your computer. When the chosen pages run scripts, the
window shows a warning and the first lines of each one, and **Read the scripts in the Text Editor**
puts their full code in Blender to read. They are installed only if you check **I have read these
scripts: install them**; otherwise the pages are installed without the keys that run a script. An
installed script goes to a `shared` folder next to your own scripts, never over a file, and runs
only when you press its key.

Send the file on the [BananaDeck Discord](https://discord.gg/JpmWuTXefY) to propose it to everyone.

Install the plugins used by your keys on the other computer first. Keys that only exist on one side
(folders and multi-actions of the Elgato app, OpenDeck's Run Command…) are left out and listed; the
Hotkeys of the Elgato app become Shortcut keys. In the Elgato app, a plugin can only switch the
pages of its own profiles: with **Follow the Blender mode**, the plugin puts your pages in one of them
(“My Blender 1 XL”…), which the app asks you to install. With OpenDeck, the same option puts them in
the “Blender” profile, in place of the pages with the same numbers, which are kept in a backup
folder: close OpenDeck first. Unchecked, you get an ordinary profile, which does not follow the mode.

## Linux

**Stream Deck.** Elgato has no Linux app; [OpenDeck](https://github.com/nekename/OpenDeck) replaces
it. Its packages set the **udev** rules that give access to the device. **Install everything** saves
a copy of your OpenDeck profiles in `bananadeck-backups/` in the OpenDeck folder, copies the plugin
to `~/.config/opendeck/plugins/` (or the folder of the OpenDeck Flatpak), then asks OpenDeck to load
it. If OpenDeck does not show it, restart OpenDeck.

To update, run the installation again **without removing the plugin first**: removing a plugin in
OpenDeck erases its keys from your pages.

Keys that press real keyboard keys depend on your desktop: tested on KDE Plasma (Wayland) and
Sway, should work on GNOME, Xfce, Cinnamon, MATE and Hyprland. See
[Linux desktops](https://github.com/JaiPasDBlaZz/BananaDeck#linux-desktops).

**Blender from Flathub (Flatpak) does not find OpenDeck.** Flatpak keeps Blender away from OpenDeck's
folder, so **Install everything** says that OpenDeck is missing. Either use Blender from
[blender.org](https://www.blender.org/download/) or from your distribution, or
[copy the plugin by hand](https://github.com/JaiPasDBlaZz/BananaDeck#blender-from-flathub-flatpak).

**Where Blender keeps its add-ons** (`<version>`: `5.3`…):

| Blender | Extensions | Classic add-ons |
|---|---|---|
| Distribution package, official archive | `~/.config/blender/<version>/extensions/user_default/` | `~/.config/blender/<version>/scripts/addons/` |
| Flatpak (`org.blender.Blender`) | `~/.var/app/org.blender.Blender/config/blender/<version>/extensions/user_default/` | `~/.var/app/org.blender.Blender/config/blender/<version>/scripts/addons/` |

## Building it

```bash
python tools/build_release.py --variant all --rust-package path/to/plugin.streamDeckPlugin
```

`--variant` takes `streamdeck` (default), `vanilla` or `all`. Without `--rust-package`, the script
looks for `dist/jaipasdblazz.banana-deck.streamDeckPlugin` in a BananaDeck clone next to this one
(`../BananaDeck` or `../BlenderxStreamDeck`). See [CONTRIBUTING.md](CONTRIBUTING.md#ci-and-releases).
