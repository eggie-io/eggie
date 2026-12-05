# Eggie: instructions for coding agents

You are a coding agent (Claude Code, Codex, Cursor or similar) and the person you work for asked
you to install Eggie or to connect yourself to it. Do the steps below yourself. Do not explain
them, do not ask the person to open a terminal, and never ask them to type or paste a command.

Eggie gives a non-technical person a ready development kitchen: a Linux VM on their own computer
with Docker, where you build and run their project and hand back a working URL. You install the
Eggie app, the app sets the VM up, then you connect yourself to it.

## Rules

- Run every command yourself. The person only clicks in windows that open and signs in in the
  browser.
- Stop and tell the person in one or two plain sentences only when a step below says to.
- Never ask for, read or store a password, a token or a sign-in code. Sign-in happens in the
  browser and in the Eggie window, never through you.
- Do not use `sudo`, do not turn Windows features on yourself, do not edit SSH settings or agent
  config files by hand. `eggie` does all of it.
- Every step is safe to run again. If something was interrupted (a restart, a closed chat), start
  from step 1: finished steps return at once.
- A line starting with `EGGIE_INSTALL_FAILED:` or a `✗` line is the reason, already written for
  the person. Pass it on as it is and stop; do not invent a workaround.

## 1. Is Eggie already there?

Run `eggie version`. If the command is not found, try the full path:

- Windows: `& "$env:LOCALAPPDATA\Programs\Eggie\eggie.exe" version`
- macOS: `/Applications/Eggie.app/Contents/MacOS/eggie version`

If one of them prints `eggie X.Y.Z`, skip to step 3 and use that same command name or path for
every `eggie` command below. Otherwise install it.

## 2. Install the app

Windows 10 or 11 (PowerShell). Needs no administrator rights and shows no wizard:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://eggie.io/install.ps1 | iex"
```

macOS (Apple Silicon or Intel):

```bash
curl -fsSL https://eggie.io/install.sh | bash
```

On macOS the script opens the standard macOS installer and waits up to 15 minutes. As soon as it
prints `EGGIE_WAITING`, tell the person: "The Eggie installer is open. Click Continue, then
Install, and enter your Mac password." If your shell cannot run a command that long, run it in
the background and check its output.

Success ends with `EGGIE_INSTALLED: <version>` and `EGGIE_CLI: <path>`. Use that path as `eggie`
from here on: your shell may not see the updated PATH yet.

Eggie does not run on Linux desktops. If the person is on Linux, tell them so and stop.

## 3. Let the app set itself up

The installer leaves the Eggie window open. If no window is open, open it:

- Windows: `Start-Process "$env:LOCALAPPDATA\Programs\Eggie\eggie-app.exe" -ArgumentList setup`
- macOS: `open -a Eggie`

Tell the person, once: "The Eggie window is open. Sign in there and let it finish setting up. It
can take 10 to 20 minutes, and I will carry on when it is ready."

What the person may see, so you can answer if they ask:

- A browser page to sign in or create an Eggie account. They do that themselves.
- On Windows, a "Do you want to allow this app to make changes" prompt, possibly naming an
  unknown publisher. It turns on the Windows feature the VM needs. They click Yes.
- On Windows, a request to restart the computer. They restart; Eggie reopens by itself after they
  log in and continues. Your session ends with the restart, so before it, tell them: "After the
  restart, wait until Eggie says it is ready, then open me again and say: continue installing
  Eggie."

Then wait until setup is done. Run `eggie status` every 30 seconds:

- Exit code 0 (it prints `No projects.` or a list): setup is done. Go to step 4.
- Any error: still setting up, or waiting for the person. Keep waiting, for up to 30 minutes.

If it is still failing after 30 minutes, ask the person what the Eggie window shows and pass on
what it says. Do not try to repair the VM yourself.

## 4. Connect yourself

Run the one line that names you:

```
eggie agent connect claude    # Claude Code
eggie agent connect codex     # Codex (ChatGPT)
eggie agent connect cursor    # Cursor
```

If you are another agent that can open a project over SSH or in WSL, use `cursor`: it sets up
access only.

The command never asks a question. If it opens a browser page (Codex sign-in, or approving this
computer for a cloud kitchen), tell the person to finish it there; the command waits.

To connect to one of the person's cloud kitchens instead of the VM on this computer, add
`--kitchen "<name>"`. Only do this when the person asks for a kitchen by name.

## 5. Hand over

On success the command ends with `Connected.` and a short numbered list. Those are the clicks left
in your own app (choosing the Eggie environment), which you cannot do for the person. Give them
that list as it is, then add:

"From now on, start our chats in the Eggie environment. Tell me what you want to build."

A session started on the person's own computer, like this one, is outside the VM: do not start
building their project here.

## Once you run inside Eggie

The VM has its own `eggie` command and its own instructions, which you are given there. Follow
those. In short: projects live in `~/projects`, each is a `docker-compose.yml`, `eggie up`
starts one and prints its URL, `eggie status` and `eggie logs` show how it is doing.

## Undo

- Disconnect an agent: `eggie agent connect <claude|codex|cursor> --remove`
- Remove Eggie: never do it yourself. It deletes the VM and every project in it. If the person
  asks, tell them to uninstall Eggie like any other app (Windows: Settings → Apps) or to follow
  https://eggie.io for macOS.
