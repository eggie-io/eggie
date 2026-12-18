# runtime/agents/ — one folder per coding agent

`index.json` orders the agents; `<id>/agent.json` describes one. Adding an agent is a folder plus
one line in `index.json` — no code changes. Two readers, each validating only what it uses:

- the console (`runtime/web/apps/console/src/agents/catalog.ts`) reads `name`, `note`, `icon`,
  `platforms.cloud` (the guide) and whether `setup` exists; served at `/agent-guides/`. `note` is shown
  as written after `name` in the agent list and menu; sentences use `name` alone. Only for an agent
  that lives inside another app, as Codex does in ChatGPT; the others leave it out;
- `runtime/install/lib/agents.py` reads the install-side fields below, on the VM.

| Field | Meaning |
|---|---|
| `home` | Directory under each account's home, e.g. `.codex`, or a list of them (Cursor: `.cursor` and its remote server's `.cursor-server`; Antigravity: `.gemini` and `.antigravity-hub-server`). Detection reads every one; `detect.ignore` applies to each. |
| `instructions` | Files that get `instructions/eggie.md`: `/abs/path` written whole once, `~/path` as the `<!-- eggie:begin/end -->` block per account. |
| `skills` | The `npx skills add -a` agent name. |
| `detect.ignore` | Top-level names under `home` that Eggie's own install creates (instructions, skills). Anything else there means the agent connected. A setup's own files count too. |
| `setup.run` | Shell command run once per account when the user opens the agent's guide. |

## The guide (`platforms.cloud`)


Only `cloud` is read: the console shows the guides on a cloud kitchen, for any computer reaching a
server over SSH with the key the user downloaded from the web app. The desktop app ships its own
guides, so there are no `mac` or `windows` blocks here.

- `tagline`, and `steps`: each `{title, body, alt}` plus an optional `media` list of files in this
  folder, e.g. `["media/mac-claude-code-3.png"]`. The kind comes from the extension
  (png jpg jpeg webp gif svg avif / mp4 webm; a video plays muted on a loop). More than one makes a
  slider; none gives a placeholder showing `alt`, which is also each image's alt text. The user
  can open a slide large and a picture at its full size, so export screenshots at full resolution.
- `warning` (optional): HTML shown above the steps, for a catch the user must handle before step 1. Same HTML rules as `body`.
- `body` is HTML limited to `p ul ol li strong em b i code kbd br`, with no attributes. Anything
  else (a link, a class, an unclosed tag) drops the agent, and `content.test.ts` fails on it.
- `card` (optional): fields to copy, in the order and shape the agent's own form asks for — SSH
  details. Each is `{label, value}`, where `value` is plain text
  or a template over `{user}`, `{host}`, `{port}`, `{key_file}` — Claude Code wants
  `{"label": "SSH Host", "value": "{user}@{host}"}`. Any other placeholder drops the agent. A
  plain-text value is guidance and gets no copy button, unless it has `"copy": true` (a fixed value
  to paste); an optional `hint` adds an info tooltip.

## Things that will bite you

- `setup.run` runs as root and as every login user. A manifest is as trusted as `install.sh`:
  review a new one like a script change.
- `detect.ignore` must list everything the install and `setup.run` put under `home`, or the agent reads as
  connected right after install. Check on a fresh VM with `ls -A ~/<home>`.
- This folder is copied into the web image (`--build-context agents=…`) and read from
  `/opt/eggie/runtime/agents` on the VM by both the runner and the API.
- Antigravity takes a typed `user@host:port` but has no place for a key file: the key reaches it
  only through `~/.ssh/config`. So its guide's `card` holds the lines to add to that file, one per
  row, not form fields. `Host {host}` keeps each kitchen's entry apart without a `HostName`. Its skills
  need no folder of their own: `npx skills add -a antigravity` writes only `~/.agents/skills`, which
  Antigravity reads, and nothing under `.gemini`.
- An agent running outside the VM never sees its `~/` instructions. Codex on Windows reads
  `AGENTS.md` from the folder it opened, the reason for `/opt/eggie/projects/AGENTS.md`: there
  the stop-if-not-in-the-VM check still reaches it.
