# Security

## Supported versions

Only the [latest release](https://github.com/JaiPasDBlaZz/BlueBerry/releases/latest) gets security
fixes. Please check that the problem is still there with it before you report it.

## Reporting a vulnerability

**Please do not open a public issue.** Report it privately on GitHub: **Security ▸ Report a
vulnerability** on this repository, or
[open the form](https://github.com/JaiPasDBlaZz/BlueBerry/security/advisories/new). Only you and the
maintainer can read the report.

Please include:

- what an attacker can do, and what they need first (a web page you open, a file, access to the
  network…);
- the steps to reproduce it, or a proof of concept;
- your system and the versions of Blender, of the add-on and of the plugin.

This is a project made in free time by one person: there is no guaranteed delay and no reward. You
get an answer in the report, and credit in the release notes if you want it.

## What to report where

This repository is the Blender add-on: the local server and the **Install everything** installer. The
Stream Deck plugin is in
[BananaDeck](https://github.com/JaiPasDBlaZz/BananaDeck/blob/main/SECURITY.md). If you are not sure,
report it here: it will be moved.

The [Security section of the README](README.md#security) explains what the server refuses. A web page
that gets past it is exactly what we want to hear about.

**By design, not a vulnerability:**

- Programs running on your computer can run any command: they already have access to your files.
  `script.run` is refused until the user ticks **Allow clients to run scripts**; once ticked, any
  local program can use it.
- Listening on another address than `localhost` gives the same control to anyone who can reach it.

**Known limit:** **Install everything** does not check the plugin it downloads yet. This is listed
under “Planned” in the [CHANGELOG](CHANGELOG.md).
