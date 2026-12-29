"""The modules' AASs on the AAS server kept in step with the modules plugged in round the table: each module is
known by its asset (its AAS's globalAssetId), its AASs kept and updated, never deleted and made again on a
reconnect (the user's choice, 22 Dec 2026; aaspire-internal design-log.md). register.py runs it each pass with
``--aas``.

A module whose service answers (register.py found it) is **connected**. Its AASs, and its components', are those
its AASX file holds (``GET /aas``, modreg.aasx), with their pictures and their CAD:

- published when the server lacks one of them or what the file says changed since the last pass that published it
  (whole: the shells and their submodels, replaced, but for what people did to it, as_people_left_it: what it was loaded with, where it
  was put);
- an AAS on the server of the same asset under another id is stale, and removed with its submodels;
- its ModuleBase put where its port is (register.place_in_aas), its Registration (below) marked connected;
- its Installation (Parameters, plan D85: the line's place it stands at, which a changeover is planned with) put to that
  port's place when it is plugged in there, whatever was said before. What an operator says after that stands until it is plugged in
  again: they take it off the line while it still answers. A module that has none is left without.

A module known but not answering for ``grace`` seconds (a reboot, a cable pulled) is **disconnected**: its
Registration says so, without a port or a place, and its AASs stay, so the ids the line, the orders and the
journal hold stay valid and a module that comes back is the same module. Its Installation stays too: a module without
power still stands there, and only the operator who takes it to the storage knows that it does not. A module disconnected for ``forget``
seconds, and not in the storage, is removed from the server (its AASs and its components'), as are AASs named to ``remove``.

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
import re
import sys

from register import b64, place_in_aas

GRACE_S = 30.0                     # not answering this long: disconnected (a Pi reboots in about a minute)
FORGET_S = 7 * 24 * 3600.0         # disconnected this long: its AASs are removed
REGISTRATION = "Registration"      # the collection in the module's Variables
INSTALLATION = "Installation"      # the one in its Parameters


def renamed(profiles: list[dict]) -> list[dict]:
    """The profiles under the names of today. Before 21 Dec 2026 an AAS was called after its asset with AAS behind it
    (.../aas/FillingModuleAAS of .../assets/FillingModule); now both are .../aas/FillingModule."""
    old = [p["id_short"] for p in profiles if p.get("id_short", "").endswith("AAS")]
    if not old:
        return profiles
    names = "|".join(re.escape(name.removesuffix("AAS")) for name in old)
    text = re.sub(rf"\b({names})AAS\b", r"\1", json.dumps(profiles))
    return json.loads(re.sub(rf"/assets/({names})(?=\")", r"/aas/\1", text))


def old_names(shells: list[dict]) -> list[dict]:
    """The AASs named as before 21 Dec 2026 (``renamed``): not the same id as today's of the same thing, nor the same asset."""
    return [s for s in shells if s.get("idShort", "").endswith("AAS") and s["id"].endswith(f"/aas/{s['idShort']}")]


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
        return cls(renamed(profiles)) if profiles else None

    def digest(self) -> str:
        return hashlib.sha256(json.dumps(self.profiles, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def module(self) -> str | None:
        return next((p["id"] for p in self.profiles if p.get("aas_type") == "Module" and p.get("id")), None)

    def shells(self) -> list[dict]:
        """Its AASs; none if the profiles were written for an older aas-model, which today's does not take."""
        from modreg import model
        said = self.digest()
        if said not in self._built:
            try:
                self._built[said] = [model.build(p) for p in self.profiles]
            except (ValueError, TypeError, KeyError) as error:
                print(f"{self.module()}: its profiles are of an older aas-model ({str(error).splitlines()[0]}); update its module service "
                      "(pi.py aas, pi.py service)", file=sys.stderr, flush=True)
                self._built[said] = []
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
        by_old_name = {shell["id"].removesuffix("AAS"): [shell] for shell in old_names(shells)}
        by_id = {shell["id"]: [shell] for shell in shells}
        events, seen = [], set()
        silent = set()              # hosts that answer, but whose AASs could not be read or written this time
        for i, m in enumerate(found):
            package = packages.get(i)
            if package is None:
                m["aas"] = "no AASX file"
                silent.add(m.get("host"))
                continue
            try:
                event = self.connected(m, package, by_asset, by_old_name, by_id, now)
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
            elif not entry.get("connected") and self.forget is not None and now - entry["seen"] >= self.forget and not self.stored(entry):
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

    def connected(self, m: dict, package, by_asset: dict, by_old_name: dict, by_id: dict, now: float) -> dict:
        from modreg.service import mapped_last

        envs, said = package.shells(), self.digest(m, package)
        shells = [env["assetAdministrationShells"][0] for env in envs]
        if not envs:                              # an older service: the module is there, its AAS is the one published for it
            shells = by_id.get(package.module(), [])
            if not shells:
                raise ValueError("its AASs are of an older aas-model and the server has none for it: publish.py")
        module = package.module() or shells[0]["id"]
        mine = next((s for s in shells if s["id"] == module), shells[0])
        asset = mine["assetInformation"]["globalAssetId"]
        entry = self.ledger.assets.get(asset)
        done = []
        changed = bool(envs) and (entry is None or entry.get("digest") != said)
        missing = [s["idShort"] for s in shells if s["id"] not in by_id]
        if changed or missing:
            for env in mapped_last(envs):
                self.server.publish(as_people_left_it(self.server, env), package.files)
            done.append("published" if entry is None or (missing and not changed) else "replaced")
        ids = {s["id"] for s in shells}
        for shell in shells:
            for stale in [*by_asset.get(shell["assetInformation"]["globalAssetId"], []), *by_old_name.get(shell["id"], [])]:
                if stale["id"] not in ids:
                    self.remove_shell(stale)
                    done.append(f"removed stale {stale.get('idShort')}")
        since = entry["since"] if entry and entry.get("connected") else at(now)
        if self.table and m.get("pose"):
            if place_in_aas(self.server.url, module, self.table[1], self.coordinate, m["pose"]) == "written":
                done.append("placed")
        plugged = not (entry and entry.get("connected") and entry.get("installed") == m.get("installed"))
        installed = self.install(module, m["installed"], at(now), plugged) if m.get("installed") else None
        if installed:
            done.append("installed")
        if self.mark(module, registration(True, m.get("host"), m.get("port") or "", m.get("place") or "", since)):
            done.append("connected" if not (entry and entry.get("connected")) else "updated")
        self.ledger.assets[asset] = {
            "module": m.get("module"), "aas": module, "shells": sorted(ids),
            "submodels": sorted({ref["keys"][-1]["value"] for shell in shells for ref in shell.get("submodels") or []}),
            "digest": said, "host": m.get("host"), "port": m.get("port"), "place": m.get("place"), "installed": m.get("installed") if installed is not None else None,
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

    def install(self, shell: str, place: str, now: str, plugged: bool = True) -> bool | None:
        """The module's Installation put to the line's ``place`` (W2), if it says otherwise; whether it was written, None where it has none. Unless it was just
        ``plugged`` in there it is only written where nobody has said a place: an operator who takes it off the line says so while
        it still answers, and is right."""
        path = f"submodels/{b64(shell + '/submodels/Parameters')}/submodel-elements/{INSTALLATION}"
        element = self.server.get(path)
        if element is None:                                   # it cannot be moved, or its AAS is from before 26 Dec 2026
            return None
        from aas_model.resource_template.resources import place_iri
        if (there := values(element).get("Place")) == place_iri(place) or (there and not plugged):
            return False
        said = {"Place": place_iri(place), "PlacedAt": now, "PlacedBy": "registration"}
        element["value"] = [{**e, "value": said.get(e["idShort"], e.get("value"))} for e in element["value"]]
        self.server.call("PUT", path, element)                # whole: the DMP takes it over into the state store
        return True

    def stored(self, entry: dict) -> bool:
        """Whether the module is in the line's storage: it has no power there, and is not gone. True as well where the server does not say."""
        from aas_model.resource_template.resources import STORAGE
        try:
            element = self.server.get(f"submodels/{b64(entry['aas'] + '/submodels/Parameters')}/submodel-elements/{INSTALLATION}")
        except RuntimeError:
            return True
        return str(values(element or {}).get("Place") or "").endswith(f".{STORAGE}")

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
            others = {item for e in self.ledger.assets.values() if e is not entry for item in e.get(kind, [])}
            for item in entry.get(kind, []):
                if item in others:              # a part several modules have (a rail, a latch: a type AAS)
                    continue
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


OF_THE_MODULE = {"Capacity"}                    # of MaterialLoad: how much fits in, however it was loaded


def as_people_left_it(server, env: dict) -> dict:
    """``env`` with what the server says people did to the module, which publishing it again does not change: what they loaded it
    with (Parameters/MaterialLoad, plan D84) and where they put it (Installation, plan D85), with its base's pose there. The amount
    it starts with, should the state store have none (MaterialAmount's Initial), is then that load's. A description from the module's
    spec alone (modreg) has the load, empty, but knows of no place: the Installation is then the server's as it is."""
    found = lambda elements, name: next((e for e in elements or [] if e.get("idShort") == name), None)  # noqa: E731
    parameters = found(env.get("submodels"), "Parameters")
    names = {e.get("idShort") for e in (parameters or {}).get("submodelElements") or []} & {"MaterialLoad", "Installation"}
    names |= {"Installation"} if names else set()
    on_server = (server.get(f"submodels/{b64(parameters['id'])}") or {}).get("submodelElements") if names else None
    kept = {name: held for name in names if (held := found(on_server, name)) is not None}
    if not kept:                                                # not there yet, or as it was before 25 Dec
        return env
    env = json.loads(json.dumps(env))

    def keep(element: dict, held: dict) -> None:
        if element["idShort"] in OF_THE_MODULE:
            return
        value = (found(held["value"], element["idShort"]) or {}).get("value")
        element.pop("value", None)
        if value is not None:
            element["value"] = value

    stated = found(env["submodels"], "Parameters")["submodelElements"]
    for name, held in kept.items():
        if (described := found(stated, name)) is None:
            stated.append(held)
            continue
        for element in described["value"]:
            keep(element, held)
    variables = found(env["submodels"], "Variables") or {}
    amount = (found((kept.get("MaterialLoad") or {}).get("value"), "Amount") or {}).get("value")
    knowledge = found(variables.get("submodelElements"), "Knowledge")
    initial = found((found((knowledge or {}).get("value"), "MaterialAmount") or {}).get("value"), "Initial")
    if initial is not None and amount not in (None, ""):
        initial["value"] = amount
    if "Installation" in kept:
        base = lambda elements: found((found((found(elements, "Measurements") or {}).get("value"), "Coordinates") or {})  # noqa: E731
                                      .get("value"), "ModuleBase")
        held = base((server.get(f"submodels/{b64(variables['id'])}") or {}).get("submodelElements"))
        for element in (base(variables.get("submodelElements")) or {}).get("value") or [] if held else []:
            if element["idShort"] in ("X", "Y", "Z", "Roll", "Pitch", "Yaw", "RelativeTo"):
                keep(element, held)
    return env


def values(element: dict) -> dict:
    return {e["idShort"]: e.get("value") for e in element.get("value") or []}
