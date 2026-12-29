#!/usr/bin/env bash
# The robot modules' service on the lab's server (lab-robots: Loading, Unloading, Rejecting) replaced by an image that was built beside it,
# with the modules' AASX files, and the AASs of a module that has got another name removed. Run on the server:
#
#     scripts/update-robots.sh <image> <folder of the .aasx files>                        # only looks: the robots, the image, the files
#     scripts/update-robots.sh <image> <folder> --go [--retire Scrapping]                 # does it
#     scripts/update-robots.sh --back                                                     # the service as it was before
#
# STARTED, THE SERVICE WRITES AAS_JOB 0 AND AAS_START FALSE TO EVERY ROBOT that answers: only with a go, and no robot at a job (it stops here
# if one is). It moves none. What it replaces is kept: the image as modpy:before, the AASX folder and the removed AASs in ~/robots-backup.
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
aas=http://localhost:8081
service=http://172.20.100.172:8000
keep=~/robots-backup
up() { docker compose -f "$here/modpy/robots.compose.yaml" up -d --no-build; }
modules() { curl -s -m 5 "$service/" | python3 -c 'import json, sys; print(*json.load(sys.stdin)["modules"])'; }

if [ "${1:-}" = --back ]; then
  image=$(cat "$keep/image"); compose=$(cat "$keep/compose")
  docker tag "$image" modpy:latest
  cp -a "$keep/manifest/." "$here/modpy/manifest/"
  docker rm -f lab-robots
  docker compose -f "$here/modpy/robots.compose.yaml" -f "$compose" up -d --no-build
  echo "back; the removed AASs are in $keep (*.json) and come back with the registration, which reads them from the service"
  exit
fi

image=$1 files=$2; shift 2
go= retire=
while [ $# -gt 0 ]; do case $1 in --go) go=1;; --retire) retire=$2; shift;; *) echo "what is $1?"; exit 2;; esac; shift; done

docker image inspect "$image" > /dev/null
for m in Loading Unloading Rejecting; do test -s "$files/$m.aasx" || { echo "$files/$m.aasx is missing"; exit 1; }; done
echo "runs now: $(docker inspect lab-robots --format '{{.Config.Image}}, since {{.State.StartedAt}}'), modules $(modules)"

docker run --rm -i --network host --entrypoint python "$image" - <<'P' || exit 1
from modpy.c3bridge import C3Bridge
busy = False
for name, host, port in (("KUKA1", "172.20.100.15", 7001), ("KUKA4", "172.20.100.14", 7001), ("KUKA5", "172.20.100.16", 7000)):
    said = {}
    try:
        bridge = C3Bridge(host, port, timeout=3.0)
        for v in ("$MODE_OP", "$PRO_NAME1[]", "$PRO_STATE1", "AAS_BUSY", "AAS_START"):
            try:
                said[v] = bridge.read(v)
            except OSError:
                raise
            except Exception:
                said[v] = "?"
        bridge.close()
    except OSError as e:
        print(f"{name}: does not answer ({e})")
        continue
    print(f"{name}: " + "  ".join(f"{k} {v}" for k, v in said.items()))
    busy |= "TRUE" in (said["AAS_BUSY"], said["AAS_START"])
if busy:
    raise SystemExit("a robot is at a job: wait for it to end")
P
[ -n "$go" ] || { echo "nothing done: add --go"; exit; }

if [ "$(docker inspect lab-robots --format '{{.Image}}')" != "$(docker image inspect "$image" --format '{{.Id}}')" ]; then      # else it was done before: keep what is kept
  mkdir -p "$keep/manifest"
  docker inspect lab-robots --format '{{.Image}}' > "$keep/image"
  docker inspect lab-robots --format '{{json .Config.Cmd}}' | python3 -c 'import json, sys; print(json.dumps({"services": {"robots": {"command": json.load(sys.stdin)}}}))' > "$keep/before.yaml"
  echo "$keep/before.yaml" > "$keep/compose"
  cp -a "$here/modpy/manifest/." "$keep/manifest/"
  docker tag "$(cat "$keep/image")" modpy:before
fi
cp "$files"/{Loading,Unloading,Rejecting}.aasx "$here/modpy/manifest/"
docker tag "$image" modpy:latest
up
for _ in $(seq 30); do sleep 2; [ "$(modules 2>/dev/null)" = "Loading Unloading Rejecting" ] && break; done
echo "serves: $(modules)"

there() { curl -s -o /dev/null -w '%{http_code}' "$aas/shells/$(printf %s "https://smartproductionlab.aau.dk/aas/$1" | base64 -w0 | tr '+/' '-_' | tr -d '=')"; }
echo "waiting for the registration to publish RejectingModule"
for _ in $(seq 40); do [ "$(there RejectingModule)" = 200 ] && break; sleep 3; done
[ "$(there RejectingModule)" = 200 ] || { echo "it did not: docker logs lab-registration. Nothing was removed"; exit 1; }

[ -n "$retire" ] || exit 0
names=$(python3 - "$aas" "$retire" "$keep" <<'P'
import base64, json, sys, time, urllib.request
aas, old, keep = sys.argv[1:]
get = lambda path: json.load(urllib.request.urlopen(f"{aas}/{path}", timeout=60))
b64 = lambda t: base64.urlsafe_b64encode(t.encode()).decode().rstrip("=")
shells, cursor = [], ""
while cursor is not None:
    page = get("shells?limit=100" + (f"&cursor={cursor}" if cursor else ""))
    shells, cursor = shells + page["result"], (page.get("paging_metadata") or {}).get("cursor")
mine = [s for s in shells if s["idShort"].startswith(old)]
submodels = [get(f"submodels/{b64(r['keys'][-1]['value'])}") for s in mine for r in s.get("submodels") or []]
with open(f"{keep}/{old}-{time.strftime('%Y%m%d-%H%M%S')}.json", "w", encoding="utf-8") as f:
    json.dump({"assetAdministrationShells": mine, "submodels": submodels}, f, ensure_ascii=False)
print(*(s["idShort"] for s in mine))
P
)
[ -n "$names" ] || { echo "no AAS begins with $retire"; exit; }
echo "removed from the AAS server, kept in $keep: $names"
docker stop lab-registration > /dev/null          # it keeps what it knows in memory and would write it back
trap 'docker start lab-registration > /dev/null' EXIT
docker run --rm --network host --volumes-from lab-registration "$(docker inspect lab-registration --format '{{.Config.Image}}')" \
  python /deploy/register.py --aas "$aas" --state /data/registration.json --remove $names | grep -c DELETE
