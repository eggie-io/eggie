"""Coding agents: which are connected where, and Connect an agent (3a–3d)."""
from __future__ import annotations

import logging
import threading

from host.core.connect.flow import instance_alias
from host.providers import claude_ssh, codex_app, ssh_alias

from .. import agents
from ..settings import AGENTS_DONE, done_flag
from ..view import agent_cards, connect_targets, local_card, route_for
from .base import ApiBase

log = logging.getLogger(__name__)


class ConnectApi(ApiBase):
    def _agent_manifests(self) -> list:
        if self._manifests is None:
            try:
                self._manifests = agents.load(self._ui_dir)
            except (OSError, ValueError):
                # The shipped guides are checked by a test; a broken one hides agents, not Home.
                log.exception("could not load the agent guides")
                self._manifests = []
        return self._manifests

    def _agent_chips(self, local: str) -> dict[str, list[str]]:
        """Each Home card's connected agents' names. File reads, plus on Windows two
        quick `wsl.exe` calls for this computer's Codex; never ssh: Home redraws often."""
        ids = [k["id"] for k in self._kitchens or []] + (["local"] if local != "none" else [])
        chips = {}
        for kitchen_id in ids:
            connected = self._connected_agents(kitchen_id)
            chips[kitchen_id] = [m.name for m in self._agent_manifests() if connected[m.id]]
        return chips

    def _agent_target(self, kitchen_id: str) -> tuple[str, str | None]:
        """("local" or "cloud", the ssh host agents reach it by)."""
        if kitchen_id == "local":
            return "local", getattr(self._provider, "local_ssh_alias", None)
        row = next((k for k in self._kitchens or [] if k.get("id") == kitchen_id), None)
        alias = instance_alias(row) if row and row.get("name") else None
        return "cloud", alias if alias and ssh_alias.valid_alias(alias) else None

    def _connected_agents(self, kitchen_id: str) -> dict[str, bool]:
        """From what the connect steps leave behind: the ssh block plus the agent's entry
        (or Done); on Windows' own VM the provider's answer (or Done). Never for an
        agent whose app is gone: what it left behind outlives it."""
        kind, alias = self._agent_target(kitchen_id)
        done = self._settings.members(AGENTS_DONE)
        block = bool(alias) and ssh_alias.host_installed(self._ssh_config, alias)
        connected = {}
        for m in self._agent_manifests():
            pressed = done_flag(m.id, kitchen_id) in done
            if not self._installed(m.id):
                connected[m.id] = False
            elif alias:
                if m.connect == "claude":
                    own = claude_ssh.entry_installed(self._claude_dir, alias)
                elif m.connect == "codex":
                    own = codex_app.has(self._codex_home, alias)
                else:
                    own = pressed
                connected[m.id] = block and own
            elif kind == "cloud":
                # A kitchen whose name can't be an ssh host was never connected.
                connected[m.id] = False
            elif m.id in getattr(self._provider, "agent_connections", ()):
                connected[m.id] = self._added(m.id)
            else:
                connected[m.id] = pressed
        return connected

    def _installed(self, agent_id: str) -> bool:
        try:
            return bool(self._provider.agent_installed(agent_id))
        except Exception as e:
            # Only picks the card's line; connecting still works.
            log.warning("checking whether %s is installed failed: %s", agent_id, e)
            return False

    def _added(self, agent_id: str) -> bool:
        try:
            return bool(self._provider.agent_connected(agent_id))
        except Exception as e:
            # Only decides a chip or a card's line; reads as not connected.
            log.warning("checking %s's connection failed: %s", agent_id, e)
            return False

    def _manifest(self, agent_id: object):
        return next((m for m in self._agent_manifests() if m.id == agent_id), None)

    def _targets(self) -> list[dict]:
        # Fresh each time: a kitchen that just finished setting up must be pickable.
        # A failed load keeps the last list.
        self.load_kitchens()
        readiness = self._probe(self._provider)
        return connect_targets(self._kitchens, local_card(*route_for(readiness))
                               if readiness.vm_exists else "none")

    def _owned(self, kitchen_id: object) -> bool:
        return kitchen_id == "local" or any(
            k.get("id") == kitchen_id and k.get("is_owner") for k in self._kitchens or [])

    def _guide(self, manifest, kitchen: dict) -> list[dict]:
        kind, alias = self._agent_target(kitchen["id"])
        return agents.render_steps(manifest, self._provider.guide_os, kind, alias or "",
                                   kitchen["title"])

    def agents(self, kitchen_id: str) -> dict:
        """3a for one kitchen: where it can connect to, and each agent's card."""
        targets = self._targets()
        kitchen = next((t for t in targets if t["id"] == kitchen_id), None)
        if kitchen is None:
            return {"ok": False}
        manifests = self._agent_manifests()
        kind, alias = self._agent_target(kitchen_id)
        cards = agent_cards(
            manifests, kind=kind, alias=alias,
            installed={m.id: self._installed(m.id) for m in manifests},
            connected=self._connected_agents(kitchen_id),
            signed_in={m.id: (self._codex_home / "auth.json").is_file()
                       for m in manifests if m.connect == "codex"})
        for card, m in zip(cards, manifests):
            card["has_app"] = self._provider.agent_app(m.id) is not None
        return {"ok": True, "kitchen": kitchen, "targets": targets, "cards": cards}

    def start_connect(self, agent_id: str, kitchen_id: str) -> dict:
        manifest = self._manifest(agent_id)
        kitchen = next((t for t in self._targets() if t["id"] == kitchen_id), None)
        if manifest is None or kitchen is None or not kitchen["enabled"]:
            return {"ok": False, "message": "That kitchen can't take an agent right now."}
        if self.jobs.running():
            return {"ok": False, "message": "Wait for the current job to finish first."}
        cancel = self._connect_cancel = threading.Event()
        local = kitchen_id == "local"
        instance_id = None if local else kitchen_id
        # The job's emit, once it runs; the connector is made first for its rows.
        sink = {}

        def opened(url):
            self._connect_url = url
            self._open_url(url)

        connector = self._connector_factory(
            progress=lambda step, status, message: sink["emit"](
                {"type": "step", "step": step, "status": status, "message": message}),
            cancelled=cancel.is_set, open_url=opened)
        rows = connector.rows(manifest.connect, instance_id)

        def work(emit):
            sink["emit"] = emit
            found = connector.connect_one(manifest.connect, instance_id)
            if cancel.is_set():
                return {"type": "cancelled"}
            lines = [f"{'✓' if line.ok else '✗'} "
                     f"{line.target}{f' · {line.agent}' if line.agent else ''}: {line.text}"
                     for line in found]
            failed = next((line for line in found if not line.ok), None)
            if failed and not local and self._account is not None and not self._account.signed_in:
                return {"type": "signed_out"}
            if failed:
                return {"type": "failed", "message": failed.text, "lines": lines}
            return {"type": "done", "lines": lines, "steps": self._guide(manifest, kitchen)}

        self._connect_url = ""
        return {"ok": True, "job": self.jobs.start("connect", work), "rows": rows}

    def cancel_connect(self) -> dict:
        self._connect_cancel.set()
        return {"ok": True}

    def open_connect_page(self) -> dict:
        if not self._connect_url:
            return {"ok": False}
        self._open_url(self._connect_url)
        return {"ok": True}

    def mark_done(self, agent_id: str, kitchen_id: str) -> dict:
        """3c's Done: the only trace an agent without an entry of its own leaves."""
        if self._manifest(agent_id) is None or not self._owned(kitchen_id):
            return {"ok": False}
        self._settings.add_member(AGENTS_DONE, done_flag(agent_id, kitchen_id))
        return {"ok": True}

    def open_agent(self, agent_id: str, kitchen_id: str = "") -> dict:
        if self._manifest(agent_id) is None:
            return {"ok": False}
        return {"ok": bool(self._provider.open_agent(agent_id, local=kitchen_id == "local"))}

    def open_agent_download(self, agent_id: str) -> dict:
        manifest = self._manifest(agent_id)
        if manifest is None:
            return {"ok": False}
        self._open_url(manifest.get_url)
        return {"ok": True}
