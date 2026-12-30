"""Making a cloud kitchen (1d), paying for it and watching it get ready (1e)."""
from __future__ import annotations

from urllib.parse import quote, urlencode

from host.client import ApiError, ApiUnavailableError
from host.core.cloud.account import NotSignedIn
from host.core.cloud.client import web_app_url

from ..view import (checkout_url, checkout_wait, cloud_card, default_kitchen_name, from_price,
                    new_kitchen, region_tiles, setup_rows, size_tiles)
from .base import ApiBase


class CloudApi(ApiBase):
    @staticmethod
    def _cloud_failure(e: Exception) -> dict:
        if isinstance(e, NotSignedIn):
            return {"ok": False, "signed_out": True, "message": ""}
        if isinstance(e, ApiUnavailableError):
            return {"ok": False, "signed_out": False, "message": "Can't reach Eggie right now."}
        return {"ok": False, "signed_out": False, "message": str(e)}

    def catalog(self) -> dict:
        if self._cloud is None:
            return {"ok": False, "signed_out": False, "message": "Can't reach Eggie right now."}
        try:
            instances = self._cloud.instance_catalog()
            billing = self._cloud.billing_catalog()
        except (NotSignedIn, ApiError, ApiUnavailableError) as e:
            return self._cloud_failure(e)
        sizes = size_tiles(instances, billing)
        regions = {size["id"]: region_tiles(instances, size["id"]) for size in sizes}
        self._picks = {size["id"]: {r["id"] for r in regions[size["id"]] if r["enabled"]}
                       for size in sizes if size["enabled"]}
        return {"ok": True, "name": default_kitchen_name(self._account.first_name if self._account else ""), "sizes": sizes,
                "regions": regions, "from_price": from_price(sizes)}

    def start_checkout(self, name: str, size: str, region: str) -> dict:
        name = name.strip() if isinstance(name, str) else ""
        if not name or len(name) > 100:
            return {"ok": False, "signed_out": False, "message": "Give the kitchen a name."}
        if region not in self._picks.get(size, ()):
            return {"ok": False, "signed_out": False,
                    "message": "That size isn't available there. Pick another."}
        try:
            before = frozenset(row["id"] for row in self._cloud.instances())
        except (NotSignedIn, ApiError, ApiUnavailableError) as e:
            return self._cloud_failure(e)
        url = checkout_url(web_app_url(), name, size, region)
        self._checkout = {"url": url, "before": before, "started": self._clock()}
        self._open_url(url)
        return {"ok": True}

    def open_checkout_page(self) -> dict:
        checkout = self._checkout
        if checkout is None:
            return {"ok": False}
        self._open_url(checkout["url"])
        return {"ok": True}

    def checkout_status(self) -> dict:
        checkout = self._checkout
        if checkout is None:
            return {"state": "none", "kitchen_id": "", "wait": 0}
        wait = checkout_wait(self._clock() - checkout["started"])
        try:
            rows = self._cloud.instances()
        except NotSignedIn:
            return {"state": "signed_out", "kitchen_id": "", "wait": 0}
        except (ApiError, ApiUnavailableError):
            return {"state": "waiting", "kitchen_id": "", "wait": wait}
        found = new_kitchen(checkout["before"], rows)
        if found is None:
            return {"state": "waiting", "kitchen_id": "", "wait": wait}
        # Kept, not cleared: an answer the page drops (parked under Settings) is asked again.
        self._kitchens, self._kitchens_error = rows, ""
        return {"state": "found", "kitchen_id": found["id"], "wait": 0}

    def cancel_checkout(self) -> dict:
        self._checkout = None
        return {"ok": True}

    def kitchen(self, kitchen_id: str) -> dict:
        if self._cloud is None or not isinstance(kitchen_id, str) or not kitchen_id:
            return {"ok": False, "signed_out": False, "message": "No such kitchen."}
        try:
            row = self._cloud.instance(kitchen_id)
        except (NotSignedIn, ApiError, ApiUnavailableError) as e:
            return self._cloud_failure(e)
        if self._kitchens is not None:
            # 3a's Connect to reads this list; the row must not stay "getting ready".
            known = any(k.get("id") == row.get("id") for k in self._kitchens)
            self._kitchens = ([row if k.get("id") == row.get("id") else k for k in self._kitchens]
                              + ([] if known else [row]))
        status = row.get("status") or ""
        return {"ok": True, **cloud_card(row), "rows": setup_rows(status, row.get("step")),
                "last_error": row.get("last_error") or "",
                "slow_boot": bool(row.get("slow_boot")),
                "size_label": row.get("size_label") or "",
                "region_label": row.get("region_label") or ""}

    def open_kitchen_page(self, kitchen_id: str) -> dict:
        if not isinstance(kitchen_id, str) or not kitchen_id:
            return {"ok": False}
        self._open_url(f"{web_app_url()}/kitchens/{quote(kitchen_id, safe='')}")
        return {"ok": True}

    def open_cloud_console(self, kitchen_id: str) -> dict:
        row = next((k for k in self._kitchens or [] if k.get("id") == kitchen_id), None)
        host = (row or {}).get("console_hostname")
        if not host:
            return {"ok": False}
        self._open_url(f"{web_app_url()}/kitchens/open?{urlencode({'host': host})}")
        return {"ok": True}
