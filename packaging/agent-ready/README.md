# Agent-driven install

What a person hands to their coding agent: "Install Eggie using https://eggie.io/agent-ready.md".
The agent reads the instructions, runs the one-line installer for the OS, waits while the app
sets itself up, then runs `eggie agent connect <claude|codex|cursor>`.

| File | Served as |
| --- | --- |
| `agent-ready.md` | `https://eggie.io/agent-ready.md` (`text/markdown` or `text/plain`) |
| `install.ps1` | `https://eggie.io/install.ps1` |
| `install.sh` | `https://eggie.io/install.sh` |

The site serves copies of these files; this folder is where they are edited and tested
(`tests/test_agent_ready_install.py`). Both scripts download the newest `app-v*` release from
GitHub and refuse a file that does not match the release's `SHA256SUMS`.

This is a second way in, next to the downloaded installer, not a replacement:

- A file fetched by PowerShell or curl carries no "downloaded from the internet" mark, so
  SmartScreen and Gatekeeper's first-open warning do not appear.
- It does not remove the Windows UAC prompt for turning on WSL (still "unknown publisher" until
  the installer is signed), Defender or Smart App Control verdicts, or the restart WSL may need.
- `eggie agent connect` exists from the app release that contains it; until that release is out,
  step 4 of the instructions fails on an older app.

Not yet run on a real Windows or macOS machine.
