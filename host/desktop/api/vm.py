"""Starting, stopping, restarting and recovering the VM."""
from __future__ import annotations

from .base import ApiBase


class VmApi(ApiBase):
    def start_vm(self) -> dict:
        def work(emit):
            self._provider.start()
            return {"type": "done"}

        return {"job": self.jobs.start("vm", work)}

    def stop_vm(self) -> dict:
        def work(emit):
            self._provider.stop()
            return {"type": "done"}

        return {"job": self.jobs.start("vm", work)}

    def restart_vm(self) -> dict:
        def work(emit):
            self._provider.stop()
            self._provider.start()
            return {"type": "done"}

        return {"job": self.jobs.start("vm", work)}

    def recover_vm(self, everything: bool) -> dict:
        from host.core.provider import VmUnresponsive

        everything = bool(everything)

        def work(emit):
            try:
                self._provider.recover(everything=everything)
            except VmUnresponsive as e:
                # Not a crash: the first attempt failing is what earns the
                # wider restart, and the user has to see its warning first.
                return {"type": "unresponsive", "everything": everything,
                        "message": f"{e}",
                        "warning": self._provider.recover_warning}
            return {"type": "done"}

        return {"job": self.jobs.start("recover", work)}
