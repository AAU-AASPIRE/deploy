"""Raspberry Pi helper (Pi 4 and 5): install the cross-built FORTE, blink an LED, run a module, read the log.

    python pi.py install                  # copy FORTE to the Pi, build and start its container
    python pi.py stop | start | status    # the FORTE container
    python pi.py blink                    # blink the green on-board LED (ACT)
    python pi.py blink --line 17          # blink an LED on header pin 11 (GPIO17)
    python pi.py module                   # run the module (cell/modules/filling.yaml) on its Pi
    python pi.py module --spec cell/modules/stoppering.yaml --print   # show the boot file
    python pi.py aas --spec <spec>        # only the module's AASX file (its AASs, pictures, CAD): the program runs on
    python pi.py log
    python pi.py service                  # the module service (module_service/) on port 8000, beside FORTE
    python pi.py modpy --spec cell/modules/python/inspection.yaml   # a module run in Python instead of FORTE (modpy/): all of it
    python pi.py pools                    # Docker's own networks out of the lab network (172.20.0.0/15)

The Pi's address and login are the ``pi`` target's ``host`` and ``user`` in the module spec
(cell/modules/filling.yaml), or ``--host``/``--user``. Any 64-bit Linux on the Pi works (Raspberry
Pi OS, Ubuntu); the login needs SSH key access and read/write access to /dev/gpiochip0 (group
``gpio`` on Raspberry Pi OS, ``dialout`` on Ubuntu). Build FORTE first:
forte-runtime's ``build-modules.ps1 -Config pi/modules-pi -SkipValidate``.

FORTE runs in a Docker container (forte-runtime's pi/compose.yaml, copied to ~/forte on the Pi) with
host networking and /dev/gpiochip0; it restarts after a reboot unless stopped. The login needs
to be in group ``docker``. On the Pi: ``cd ~/forte && docker compose ps | logs -f | stop | start``.
sudo is needed only for the on-board LED; it asks on the terminal or reads ``PI_SUDO_PASSWORD``.

A program is deployed as FORTE's boot file and the container is restarted, so every run starts
from a fresh process and the last program also runs after a reboot. Deleting a running resource
over the management protocol is avoided on purpose: FORTE 3.3.0 crashed deleting a resource
with a GPIOChip, and it shuts itself down on a KILL of a resource that does not exist.

On-board LED: the green ACT LED is GPIO42 of gpiochip0, but the kernel's LED driver holds it.
``blink`` without ``--line`` unbinds that driver (both on-board LEDs stop showing SD card and
power activity until the next reboot) so FORTE can take the line. An external LED needs a
resistor: GPIO17 (pin 11) -> 330 ohm -> LED anode, LED cathode -> GND (pin 9).
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

from iec61499_mgmt.bootfile import boot_file, deployment
from iec61499_mgmt.protocol import Client, Command, ProtocolError
from iec61499_mgmt.sysfile import load_application
from modgen import SPECS, load, system_file
from modgen.module import app_name

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent                # AAU-AASPIRE: the repositories side by side
SPEC = SPECS / "filling.yaml"
FORTE = ROOT / "forte-runtime" / "fbe" / "build" / "modules-pi" / "output" / "bin" / "forte"
DOCKER = ROOT / "forte-runtime" / "pi"   # FORTE's container: Dockerfile, compose.yaml, .dockerignore
SERVICE = TOOLS / "module_service"       # the module service: service.py, Dockerfile, compose.yaml
MODPY = TOOLS / "modpy"                  # the modules run in Python: Dockerfile, compose.yaml
INSPECTION = SPECS / "python" / "inspection.yaml"   # the one with a Pi of its own
CAMERA_PACKAGES = "pillow>=10,<13 opencv-python-headless>=4.9,<5"     # what a module with a camera needs more
GPIOCHIP = "eclipse4diac::io::gpiochip::GPIOChip"
PWMCHIP = "eclipse4diac::io::pwmsysfs::PWMChip"
ONBOARD_LED = 42  # Pi 4: ACT LED on gpiochip0
LEDS_DRIVER = "/sys/bus/platform/drivers/leds-gpio"

def ssh(args, command, stdin=None):
    """Run a shell command on the Pi; ``stdin`` is sent as UTF-8 bytes with LF line ends (bytes as they are).

    A text-mode pipe on Windows would turn LF into CRLF, and FORTE's boot-file loader only ends
    a command at "/>\n" or "</Request>\n".
    """
    print(f"[{args.host}] {command.splitlines()[0]}")
    data = stdin.encode("utf-8") if isinstance(stdin, str) else stdin
    subprocess.run(["ssh", f"{args.user}@{args.host}", command], input=data, check=True)


def sudo(args, command):
    """Run ``command`` as root on the Pi: password from PI_SUDO_PASSWORD, else asked on the terminal."""
    password = os.environ.get("PI_SUDO_PASSWORD")
    if password is None:
        print(f"[{args.host}] sudo {command}")
        subprocess.run(["ssh", "-t", f"{args.user}@{args.host}", f"sudo sh -c '{command}'"], check=True)
    else:
        ssh(args, f"sudo -S -p '' sh -c '{command}'", stdin=password + "\n")


def pools(args):
    """Docker's own networks out of the lab network (deploy/docker_pools.py), as root on the Pi."""
    import getpass
    password = os.environ.get("PI_SUDO_PASSWORD") or getpass.getpass(f"sudo password of {args.user}@{args.host}: ")
    script = (TOOLS / "docker_pools.py").read_text(encoding="utf-8")
    ssh(args, "sudo -S -p '' python3 -", stdin=f"{password}\n{script}")


def compose(args, command):
    """Run ``docker compose <command>`` in ~/forte on the Pi."""
    ssh(args, f"cd ~/forte && docker compose {command}")


def install(args):
    """Copy FORTE and its container definition to ~/forte on the Pi, build the image and start it."""
    forte = Path(args.forte)
    if not forte.is_file():
        sys.exit(f"{forte} not found; build it with build-modules.ps1 -Config pi/modules-pi first")
    # Earlier installs ran FORTE as a systemd user service; it would hold the ports. The folders the
    # containers mount are made first: docker compose makes a missing one as root's.
    ssh(args, "systemctl --user disable --now forte 2>/dev/null; rm -f ~/.config/systemd/user/forte.service; "
              "mkdir -p ~/forte/boot ~/forte/manifest && touch ~/forte/boot/forte.fboot")
    # The image takes the binary as "forte", whatever the file is called here (forte-runtime's bin/forte-aarch64).
    subprocess.run(["scp", "-q", str(forte), f"{args.user}@{args.host}:forte/forte"], check=True)
    # From Windows the file arrives without its executable bit, and the image keeps the file's mode.
    ssh(args, "chmod 755 ~/forte/forte")
    files = [DOCKER / f for f in ("Dockerfile", "compose.yaml", ".dockerignore")]
    subprocess.run(["scp", "-q", *map(str, files), f"{args.user}@{args.host}:forte/"], check=True)
    if args.lds:
        # The discovery server FORTE registers at (compose.yaml, extra_hosts); other lines of .env are kept.
        name, _, address = args.lds.partition("=")
        ssh(args, "touch ~/forte/.env && sed -i '/^LDS_HOST=/d; /^LDS_IP=/d; /^FORTE_LDS_REGISTER=/d' ~/forte/.env && "
                  f"printf 'LDS_HOST=%s\nLDS_IP=%s\nFORTE_LDS_REGISTER=1\n' {name} {address} >> ~/forte/.env")
    compose(args, "up -d --build --force-recreate && docker compose ps")


def blink_commands(line: int, chip: int = 0, period_ms: int = 500, resource: str = "RES") -> list[Command]:
    """Resource with one GPIO output toggled every ``period_ms``: GPIOChip line -> QX <- E_T_FF <- E_CYCLE."""
    fbs = {"Led": GPIOCHIP, "Out": "eclipse4diac::io::QX",
           "Cycle": "iec61499::events::E_CYCLE", "Toggle": "iec61499::events::E_T_FF"}
    # The GPIOChip handle name (VALUE, WSTRING) is what QX.PARAMS (STRING) refers to.
    # ReadWriteMode 1 = push-pull output.
    values = {"Led.QI": "TRUE", "Led.VALUE": '"Led"', "Led.ChipNumber": str(chip), "Led.LineNumber": str(line),
              "Led.ReadWriteMode": "1", "Out.QI": "TRUE", "Out.PARAMS": "'Led'", "Cycle.DT": f"T#{period_ms}ms"}
    # The line must exist before QX binds to it: GPIOChip INITO -> QX INIT -> start the cycle.
    events = [("START.COLD", "Led.INIT"), ("START.WARM", "Led.INIT"), ("Led.INITO", "Out.INIT"),
              ("Out.INITO", "Cycle.START"), ("Cycle.EO", "Toggle.CLK"), ("Toggle.EO", "Out.REQ")]
    data = [("Toggle.Q", "Out.OUT")]
    commands = [Command(op="create_fb", resource="", name=resource, type="iec61499::system::EMB_RES")]
    commands += [Command(op="create_fb", resource=resource, name=n, type=t) for n, t in fbs.items()]
    commands += [Command(op="write", resource=resource, destination=d, value=v) for d, v in values.items()]
    commands += [Command(op="connect", resource=resource, source=s, destination=d) for s, d in events + data]
    commands.append(Command(op="start", resource="", name=resource))
    return commands


def wait_port(host: str, port: int, timeout: float = 20):
    """Wait until FORTE accepts management connections again."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            with socket.create_connection((host, port), timeout=1):
                return
        except OSError:
            if time.monotonic() > deadline:
                raise TimeoutError(f"FORTE on {host}:{port} did not come back")
            time.sleep(0.5)


def gpio_report(host: str, port: int, commands: list[Command], settle_s: float = 2.0):
    """Print QO and STATUS of every GPIOChip line and PWMChip channel: whether FORTE got it."""
    time.sleep(settle_s)
    lines = [c.name for c in commands if c.op == "create_fb" and c.type in (GPIOCHIP, PWMCHIP)]
    resource = commands[0].name
    ok = True
    with Client(host, port) as client:
        for line in lines:
            try:
                qo, status = (client.execute(Command(op="read", resource=resource, source=f"{line}.{p}"))
                              .read_value(f"{line}.{p}") for p in ("QO", "STATUS"))
            except ProtocolError:          # empty STATUS: INIT has not reached this line yet
                qo, status = "?", "not initialised yet"
            ok &= qo == "TRUE"
            print(f"  {line}: QO={qo} {status}")
    if not ok:
        # A line that fails is retried 5 times (1+2+3+4 s) before the INIT chain moves on.
        print("  A line was not acquired: see 'pi.py log' (busy line, wrong chip, or FORTE not in group gpio)")


def run(args, commands: list[Command]):
    """Make ``commands`` FORTE's boot file on the Pi, restart the service and report the GPIO lines."""
    ssh(args, "cat > ~/forte/boot/forte.fboot && cd ~/forte && docker compose restart", stdin=boot_file(commands))
    wait_port(args.host, args.port)
    gpio_report(args.host, args.port, commands)


def blink(args):
    """Blink one GPIO line."""
    line = ONBOARD_LED if args.line is None else args.line
    commands = blink_commands(line, args.chip, args.period_ms)
    if args.print:
        sys.stdout.buffer.write(boot_file(commands).encode("utf-8"))
        return
    if args.line is None:
        # Free GPIO42 from the kernel's LED driver (bound as "leds"); skipped once unbound.
        sudo(args, f"[ ! -e {LEDS_DRIVER}/leds ] || echo leds > {LEDS_DRIVER}/unbind")
    run(args, commands)
    print(f"Blinking gpiochip{args.chip} line {line} every {args.period_ms} ms on {args.host}")


def module(args):
    """Run the module's application for the target (replaces whatever runs on the Pi)."""
    if in_python(args.spec):
        sys.exit(f"{args.spec} is run in Python, not by FORTE: pi.py modpy")
    spec = load(args.spec)
    app = load_application(system_file(spec.project), app_name(spec, args.target))
    commands = deployment(app, container=app_name(spec, args.target))    # as the IDE deploys: it can monitor it
    if args.print:
        sys.stdout.buffer.write(boot_file(commands).encode("utf-8"))
        return
    run(args, commands)
    print(f"{spec.module} ({args.target}) runs on {args.host}: OPC UA opc.tcp://{args.host}:4840{spec.opcua_root}")
    aas(args, spec)


def in_python(spec: str) -> bool:
    """Whether the module is run in Python (modpy): its spec is in cell/modules/python."""
    return Path(spec).resolve().parent.name == "python"


def aas(args, spec=None):
    """The module's AASX file (its AAS and its components', with their pictures and CAD: modreg package) to
    ~/forte/manifest/<Module>.aasx, from where the module service (GET /aas) and port 8088 give it to the
    registration. It replaces the one there; FORTE is not touched. (A manifest.json beside it is what a module
    service from before 24 Dec 2026 gives instead; ``service`` updates that one and removes the file.) A module run in
    Python has its file in ~/modpy/manifest and gives it itself."""
    try:
        from modreg import aasx, profile as profiles, pymodules
    except ImportError as e:
        print(f"no AASX file written (modreg needs the registration extra: {e})")
        return
    spec = spec or load(args.spec)
    name = spec.opcua_root.rstrip("/").rsplit("/", 1)[-1]
    python = in_python(args.spec)
    found = pymodules.describe_all(spec, args.target, f"opc.tcp://{args.host}:4840") if python else \
        profiles.describe_all(spec, args.target)
    data, folder = aasx.of(found, name), "~/modpy/manifest" if python else "~/forte/manifest"
    # A folder that docker compose made (for a missing bind mount) is root's: it is given back to the
    # login through a container, since the login may run containers but has no sudo without a password.
    ssh(args, f'mkdir -p {folder} && {{ [ -w {folder} ] || docker run --rm -v {folder.replace("~", "$HOME")}:/m '
              f'busybox:1.36 chown -R "$(id -u):$(id -g)" /m; }} && cd {folder} && cat > new.tmp && '
              f'find . -maxdepth 1 -name "*.aasx" ! -name "{name}.aasx" -delete && mv new.tmp "{name}.aasx"',
        stdin=data)
    if not python:
        compose(args, "up -d manifest")
    print(f"{name}.aasx ({len(data) / 1e6:.1f} MB): http://{args.host}:8088/{name}.aasx")


def service(args):
    """Build and start the module service in ~/module-service on the Pi (a compose project of its own: FORTE's
    container is not touched) and show its health. The lab's Pis reach no package index (since Dec 2026), so
    by default its image is built here for arm64 and loaded on the Pi (``--build-on-pi``: built there)."""
    ssh(args, "mkdir -p ~/module-service/data ~/forte/manifest ~/forte/boot")
    files = [SERVICE / f for f in ("service.py", "Dockerfile", "compose.yaml")]
    subprocess.run(["scp", "-q", *map(str, files), f"{args.user}@{args.host}:module-service/"], check=True)
    if not args.build_on_pi:
        ship_image(args, SERVICE, "module-service:latest")
    # The login's ids for the container's user, and the docker group's for reading Docker's socket.
    build = "--build" if args.build_on_pi else "--no-build --force-recreate"
    ssh(args, 'cd ~/module-service && printf "UID=%s\nGID=%s\nDOCKER_GID=%s\n" "$(id -u)" "$(id -g)" '
              f'"$(stat -c %g /var/run/docker.sock)" > .env && docker compose up -d {build} && docker compose ps && '
              'if ls ~/forte/manifest/*.aasx > /dev/null 2>&1; then rm -f ~/forte/manifest/manifest.json; '
              'else echo "no AASX file yet: python pi.py aas --spec <its spec>"; fi')
    print(f"module service: http://{args.host}:8000/health")


def image_store_keys(login: str | None) -> dict[str, str]:
    """The key a camera sends its images to the image store with: the environment's, else from the stack's aas/.env,
    this computer's or (``login``: user@host) the lab server's, read over SSH. Never printed."""
    names = ("IMAGE_STORE_KEY", "IMAGE_STORE_SECRET")
    if all(os.environ.get(n) for n in names):
        return {n: os.environ[n] for n in names}
    if login:
        text = subprocess.run(["ssh", login, "cat aaspire/deploy/aas/.env"], capture_output=True, text=True, check=True).stdout
    else:
        env = TOOLS / "aas" / ".env"
        text = env.read_text(encoding="utf-8") if env.exists() else ""
    found = {n: v for n, _, v in (line.partition("=") for line in text.splitlines()) if n in names}
    if len(found) != len(names):
        sys.exit(f"No key for the image store in {login + chr(39) + 's' if login else 'this computer' + chr(39) + 's'} "
                 "aas/.env: start its stack first (aas.py up, lab_server.py deploy)")
    return found


def modpy(args):
    """Install a module that is run in Python (modpy) in ~/modpy on its Pi: its image, built here for arm64, its AASX file
    and, for one with a camera, the image store's key. It is the whole module: no FORTE, no service beside it."""
    if not in_python(args.spec):
        sys.exit(f"{args.spec} is run by FORTE: pi.py install, module, service")
    spec = load(args.spec)
    camera = any("camera" in (eq.device or {}) for eq in spec.equipment.values())
    keys = image_store_keys(args.keys_from) if camera else {}
    ssh(args, "mkdir -p ~/modpy/data ~/modpy/manifest")
    subprocess.run(["scp", "-q", str(MODPY / "compose.yaml"), f"{args.user}@{args.host}:modpy/"], check=True)
    ship_image(args, ROOT, "modpy:latest", MODPY / "Dockerfile", {"EXTRA": CAMERA_PACKAGES} if camera else {})
    aas(args, spec)
    # The key comes in on stdin, so that no command line holds it; .env is the login's only.
    ssh(args, 'umask 077 && cd ~/modpy && { cat; printf "UID=%s\nGID=%s\nVIDEO_GID=%s\nTARGET=%s\nSPEC=%s\n" "$(id -u)" "$(id -g)" '
              f'"$(getent group video | cut -d: -f3)" {args.target} {Path(args.spec).name}; }} > .env && '
              "docker compose up -d --force-recreate && docker compose ps", stdin="".join(f"{n}={v}\n" for n, v in keys.items()))
    print(f"{spec.module}: opc.tcp://{args.host}:4840{spec.opcua_root}, http://{args.host}:8000/health"
          + (f", the live picture http://{args.host}:8000/stream.mjpg" if camera else ""))


def ship_image(args, context: Path, image: str, dockerfile: Path | None = None, build_args: dict | None = None):
    """Build ``image`` from ``context`` here for the Pi (linux/arm64, Docker's emulation; the first build takes
    minutes, later ones come from the cache) and load it into the Pi's Docker."""
    subprocess.run(["docker", "buildx", "build", "--platform", "linux/arm64", "-t", image, "--load",
                    *(["-f", str(dockerfile)] if dockerfile else []),
                    *(part for name, value in (build_args or {}).items() for part in ("--build-arg", f"{name}={value}")), str(context)],
                   check=True)
    print(f"[{args.host}] docker load < {image}")
    saved = subprocess.Popen(["docker", "save", image], stdout=subprocess.PIPE)
    subprocess.run(["ssh", f"{args.user}@{args.host}", "docker load"], stdin=saved.stdout, check=True)
    if saved.wait() != 0:
        raise subprocess.CalledProcessError(saved.returncode, "docker save")


def log(args):
    """Show the FORTE container log."""
    compose(args, f"logs --no-color --tail {args.lines}")


def stop(args):
    """Stop the FORTE container (it stays stopped after a reboot)."""
    compose(args, "stop")


def start(args):
    """Start the FORTE container again."""
    compose(args, "start")


def status(args):
    """Show the FORTE container."""
    compose(args, "ps")


def main():
    """Parse arguments and run one subcommand."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name, fn in [("install", install), ("blink", blink), ("module", module), ("aas", aas), ("log", log),
                     ("stop", stop), ("start", start), ("status", status), ("pools", pools), ("service", service), ("modpy", modpy)]:
        sub = commands.add_parser(name)
        sub.set_defaults(fn=fn)
        sub.add_argument("--spec", default=str(INSPECTION if name == "modpy" else SPEC), help="Module spec (its target names the Pi)")
        sub.add_argument("--target", default="pi", help="Target in the module spec")
        sub.add_argument("--host", help="Default: the target's host in the module spec")
        sub.add_argument("--user", help="SSH login; default: the target's user in the module spec")
        sub.add_argument("--port", type=int, default=61499, help="FORTE management port")
        if name == "install":
            sub.add_argument("--forte", default=str(FORTE))
            sub.add_argument("--lds", metavar="HOST=IP", help="the OPC UA discovery server FORTE registers at, "
                             "e.g. labpc.local=172.20.100.187 (its name as it announces itself by mDNS)")
        if name == "blink":
            sub.add_argument("--line", type=int, help=f"GPIO (BCM) line; default: on-board ACT LED ({ONBOARD_LED})")
            sub.add_argument("--chip", type=int, default=0)
            sub.add_argument("--period-ms", type=int, default=500)
        if name == "service":
            sub.add_argument("--build-on-pi", action="store_true",
                             help="build the image on the Pi (it needs to reach PyPI) instead of here")
        if name == "modpy":
            sub.add_argument("--keys-from", metavar="USER@HOST", help="the computer whose stack keeps the images (the lab "
                             "server), to read its key from; default: this computer's aas/.env")
        if name in ("blink", "module"):
            sub.add_argument("--print", action="store_true", help="Print the boot file, send nothing")
        if name == "log":
            sub.add_argument("--lines", type=int, default=50)
    args = parser.parse_args()
    target = load(args.spec).targets[args.target]
    args.host, args.user = args.host or target.host, args.user or target.user or "pi"
    args.fn(args)


if __name__ == "__main__":
    main()
