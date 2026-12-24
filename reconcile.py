"""The modules' AASs on the AAS server kept in step with the modules plugged in round the table: each module is
known by its asset (its AAS's globalAssetId), its AASs kept and updated, never deleted and made again on a
reconnect (the user's choice, 22 Dec 2026; aaspire-internal design-log.md). register.py runs it each pass with
``--aas``.

A module whose service answers (register.py found it) is **connected**. Its AASs, and its components', are those
its AASX file holds (``GET /aas``, modreg.aasx), with their pictures and their CAD:

- published when the server lacks one of them or what the file says changed since the last pass that published it
  (whole: the shells and their submodels, replaced);
- an AAS on the server of the same asset under another id is stale, and removed with its submodels;
- its ModuleBase put where its port is (register.place_in_aas), its Registration (below) marked connected.

A module known but not answering for ``grace`` seconds (a reboot, a cable pulled) is **disconnected**: its
Registration says so, without a port or a place, and its AASs stay, so the ids the line, the orders and the
journal hold stay valid and a module that comes back is the same module. A module disconnected for ``forget``
seconds is removed from the server (its AASs and its components'), as are AASs named to ``remove``.

The Registration is a collection in the module's Variables submodel: Connected, Host, Port, Place and Since
(when it was last connected or disconnected), for the agents and the web UI.

What registration knows is in its ledger, a JSON file (``--state``): per asset the module, the AAS ids it
published, the digest of its AASX file's content, where it was and when it was last seen, so a restarted registration knows
the same.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from register import b64, place_in_aas

GRACE_S = 30.0                     # not answering this long: disconnected (a Pi reboots in about a minute)
FORGET_S = 7 * 24 * 3600.0         # disconnected this long: its AASs are removed
REGISTRATION = "Registration"      # the collection in the module's Variables


class Manifest:
    """What a module service from before the AASX files (24 Dec 2026) answers: the profiles its AASs are built from. As an
    ``aasx.Package`` to the reconciler, without pictures and CAD. For the modules whose service was not updated yet."""
    files: dict = {}
    _built: dict[str, list[dict]] = {}          # the AASs by the digest: building them takes seconds

    def __init__(self, profiles: list[dict]):
        self.profiles = profiles

    @classmethod
    def of(cls, answer) -> "Manifest | None":
        profiles = answer.get("profiles") if isinstance(answer, dict) else None
        return cls(profiles) if profiles else None

    def digest(self) -> str:
        return hashlib.sha256(json.dumps(self.profiles, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def module(self) -> str | None:
        return next((p["id"] for p in self.profiles if p.get("aas_type") == "Module" and p.get("id")), None)

    def shells(self) -> list[dict]:
        from modreg import model
        said = self.digest()
        if said not in self._built:
            self._built[said] = [model.build(p) for p in self.profiles]
        return self._built[said]


def at(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds")


def registration(connected: bool, host: str = "", port: str = "", place: str = "", since: str = "") -> dict:
    """The module's Registration collection."""
    def prop(name, kind, value, text):
        return {"idShort": name, "modelType": "Property", "valueType": kind, "value": value,
                "description": [{"language": "en", "text": text}]}
    return {"idShort": REGISTRATION, "modelType": "SubmodelElementCollection",
            "description": [{"language": "en", "text": "The module as the registration last found it (deploy/register.py)."}],
            "value": [prop("Connected", "xs:boolean", "true" if connected else "false",
                           "Whether the module's service answers on the lab network."),
                      prop("Host", "xs:string", host or "", "The address of the module's computer."),
                      prop("Port", "xs:string", port or "", "The switch port it is plugged into; empty when disconnected."),
                      prop("Place", "xs:string", place or "", "Its place round the planar table; empty when disconnected."),
                      prop("Since", "xs:dateTime", since, "When it was last connected or disconnected.")]}


class Ledger:
    """What registration knows of each asset, kept in a JSON file."""

    def __init__(self, path: Path | str | None):
        self.path = Path(path) if path else None
        self.assets: dict[str, dict] = {}
        if self.path and self.path.exists():
            self.assets = json.loads(self.path.read_text(encoding="utf-8"))

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.assets, indent=1, sort_keys=True), encoding="utf-8")
        tmp.replace(self.path)


class Reconciler:
    """Brings the AAS server (``server``: modreg's AasServer) in step with the modules found, pass by pass."""

    def __init__(self, server, ledger: Ledger, table: tuple[str, str] | None, coordinate: str = "TableBase",
                 grace: float = GRACE_S, forget: float | None = FORGET_S):
        self.server, self.ledger, self.table, self.coordinate = server, ledger, table, coordinate
        self.grace, self.forget = grace, forget
        self.said: dict[tuple, tuple[object, str]] = {}       # by service: its package and that one's digest (megabytes to hash)

    # ---- one pass ------------------------------------------------------------------------------------

    def run(self, found: list[dict], packages: dict[int, object], now: float) -> list[dict]:
        """``found``: register.py's modules (host, module, port, place, pose); ``packages``: what each one's AASX
        file holds (``modreg.aasx.Package``) by its index in ``found``. Returns what was done, one entry per asset that changed."""
        shells = self.server.listing("shells")
        by_asset = defaultdict(list)
        for shell in shells:
            by_asset[(shell.get("assetInformation") or {}).get("globalAssetId")].append(shell)
        held = {shell["id"] for shell in shells}
        events, seen = [], set()
        silent = set()              # hosts that answer, but whose AASs could not be read or written this time
        for i, m in enumerate(found):
            package = packages.get(i)
            if package is None:
                m["aas"] = "no AASX file"
                silent.add(m.get("host"))
                continue
            try:
                event = self.connected(m, package, by_asset, held, now)
            except (RuntimeError, OSError, KeyError, TypeError, ValueError) as error:
                m["aas"] = f"failed: {error}"
                silent.add(m.get("host"))
                continue
            seen.add(event["asset"])
            m["aas"] = ", ".join(event["done"]) or "up to date"
            if event["done"]:
                events.append(event)
        for asset, entry in list(self.ledger.assets.items()):
            if asset in seen:
                continue
            if entry.get("connected") and entry.get("host") in silent:
                entry["seen"] = now                             # it is there: only a module that is gone is away
                continue
            if entry.get("connected") and now - entry["seen"] >= self.grace:
                events.append(self.disconnected(asset, entry, now))
            elif not entry.get("connected") and self.forget is not None and now - entry["seen"] >= self.forget:
                events.append({"asset": asset, "module": entry.get("module"), "done": self.removed(entry)})
                del self.ledger.assets[asset]
        self.ledger.save()
        return events

    def digest(self, m: dict, package) -> str:
        """The package's digest, computed once for as long as the module's service gives the same one."""
        service = (m.get("host"), m.get("module"))
        if self.said.get(service, (None,))[0] is not package:
            self.said[service] = (package, package.digest())
        return self.said[service][1]

    def connected(self, m: dict, package, by_asset: dict, held: set, now: float) -> dict:
        from modreg.service import mapped_last

        envs, said = package.shells(), self.digest(m, package)
        shells = [env["assetAdministrationShells"][0] for env in envs]
        module = package.module() or shells[0]["id"]
        mine = next((s for s in shells if s["id"] == module), shells[0])
        asset = mine["assetInformation"]["globalAssetId"]
        entry = self.ledger.assets.get(asset)
        done = []
        changed = entry is None or entry.get("digest") != said
        missing = [s["idShort"] for s in shells if s["id"] not in held]
        if changed or missing:
            for env in mapped_last(envs):
                self.server.publish(env, package.files)
            done.append("published" if entry is None or (missing and not changed) else "replaced")
        ids = {s["id"] for s in shells}
        for shell in shells:
            for stale in by_asset.get(shell["assetInformation"]["globalAssetId"], []):
                if stale["id"] not in ids:
                    self.remove_shell(stale)
                    done.append(f"removed stale {stale.get('idShort')}")
        since = entry["since"] if entry and entry.get("connected") else at(now)
        if self.table and m.get("pose"):
            if place_in_aas(self.server.url, module, self.table[1], self.coordinate, m["pose"]) == "written":
                done.append("placed")
        if self.mark(module, registration(True, m.get("host"), m.get("port") or "", m.get("place") or "", since)):
            done.append("connected" if not (entry and entry.get("connected")) else "updated")
        self.ledger.assets[asset] = {
            "module": m.get("module"), "aas": module, "shells": sorted(ids),
            "submodels": sorted({sm["id"] for env in envs for sm in env.get("submodels", [])}),
            "digest": said, "host": m.get("host"), "port": m.get("port"), "place": m.get("place"),
            "seen": now, "connected": True, "since": since}
        return {"asset": asset, "module": self.ledger.assets[asset]["module"], "done": done}

    def disconnected(self, asset: str, entry: dict, now: float) -> dict:
        entry.update(connected=False, since=at(now), port=None, place=None)
        done = ["disconnected"]
        try:
            self.mark(entry["aas"], registration(False, entry.get("host") or "", since=entry["since"]))
        except RuntimeError as error:                  # the server is away: the ledger says so all the same
            done.append(f"not marked: {error}")
        return {"asset": asset, "module": entry.get("module"), "done": done}

    # ---- the server ----------------------------------------------------------------------------------

    def mark(self, shell: str, element: dict) -> bool:
        """The module's Registration put as ``element`` says, if it says otherwise; whether it was written."""
        variables = f"submodels/{b64(shell + '/submodels/Variables')}/submodel-elements"
        now = self.server.get(f"{variables}/{REGISTRATION}")
        if now is not None and values(now) == values(element):
            return False
        if now is None:
            if self.server.call("POST", variables, element) == 404:
                return False                              # no Variables: nothing to mark
        else:
            self.server.call("PUT", f"{variables}/{REGISTRATION}", element)
        return True

    def remove_shell(self, shell: dict) -> list[str]:
        done = [f"DELETE submodels {ref['keys'][0]['value']}" for ref in shell.get("submodels") or []
                if self.server.call("DELETE", f"submodels/{b64(ref['keys'][0]['value'])}") != 404]
        if self.server.call("DELETE", f"shells/{b64(shell['id'])}") != 404:
            done.append(f"DELETE shells {shell['id']}")
        return done

    def removed(self, entry: dict) -> list[str]:
        """An asset's AASs, as the ledger has them, removed from the server."""
        done = 0
        for kind in ("shells", "submodels"):
            for item in entry.get(kind, []):
                done += self.server.call("DELETE", f"{kind}/{b64(item)}") != 404
        return [f"removed ({done} items)"]

    def remove(self, names: list[str]) -> list[str]:
        """The AASs named (by id or idShort) removed with their submodels, and forgotten."""
        shells = self.server.listing("shells")
        done = []
        for name in names:
            found = [s for s in shells if name in (s["id"], s.get("idShort"))]
            if not found:
                done.append(f"{name}: not on the server")
            for shell in found:
                done += self.remove_shell(shell)
                self.ledger.assets.pop((shell.get("assetInformation") or {}).get("globalAssetId"), None)
        self.ledger.save()
        return done


def values(element: dict) -> dict:
    return {e["idShort"]: e.get("value") for e in element.get("value") or []}
