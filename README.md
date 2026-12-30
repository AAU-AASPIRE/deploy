<img src=".github/icon.png" alt="" width="96" align="right">

# deploy
Deployment of an AASPIRE line: the server stack (BaSyx, MongoDB, Mosquitto, InfluxDB, the DMP, the state store, the web UI, the services, optionally the simulated stations) by Docker Compose, and a Raspberry Pi set up as an IEC 61499 module.

| What | Where |
| --- | --- |
| The lab's AAS stack: BaSyx with MongoDB, Mosquitto, InfluxDB, the DMP, the state store (included from `state-store`), the web UI, the skill service, the simulation service, the agents and the gateway (the line's state, mode and commands; with `--agents`) | `aas/compose.yaml`, `aas.py` (`up`, `status`, `rows`, `down`) |
| The simulated PackML stations (included from `station-simulator`) | `aas/stations.yaml`, `aas.py up --stations` |
| The line's seven modules simulated on this computer, one container each (the three robots' in one), on the ports `slice/common.py` names. FORTE has to be built before (forte-runtime, `fbe/build/modules-linux`) | `simulators/compose.yaml` |
| The stack on the lab's research server (172.20.100.172): pull the repositories, build, start, check that every part answers | `lab_server.py` (on the server: `python3 ~/aaspire/deploy/lab_server.py deploy`), `aas/server.yaml` |
| The server as it is now, kept whole and put back: commits, images, `.env` and every volume, in `~/snapshots/<name>` on the server. The stack stands still meanwhile; refused while the agents run | `lab_server.py snapshot --name <name>`, `snapshots`, `restore <name> --yes` |
| The agents and the gateway on the server: what the agents are started with is `AGENTS_OPTIONS` in `aas/.env` (the lab's: `--table auto --driver pmc --pmc-ip <table> --table-mqtt mqtt://mosquitto:1883`; without it a line without shuttles). Starting them resets and homes the modules. Each order's batch record as it ends: `http://<server>:8095/records` | `aas/agents.Dockerfile` (the services' image with Planar Motor's library and mono), `aas.py up --agents`, `lab_server.py deploy --agents` |
| Is the line ready for a run, or again after one: servers, mappings, every module (homed, free, its program the one its AAS describes), open orders, stock, shuttles. Reads only; `--wait` until all is well, and how long that took | `ready.py` |
| The stack as one system: the state store and its vocabulary, every mapping installed, a skill call from BaSyx through the DMP to a station with its state in the store, the web UI | `tests/test_stack.py` (`pytest tests/test_stack.py --stack --stations` on a stack that is up); nightly and on demand in CI (`.github/workflows/stack.yml`) |
| Does the DMP compile every resource aas-model authors (aas-model's catalog through aas-camel-dmp's contract test); in CI with the stack test | `scripts/check_dmp_compiles_models.sh` (uv, Maven, JDK 25) |
| Publish every AAS of the line (aas-model's instances, the example line, the modules on their Pis) | `publish.py` |
| Write an AASX file of each module, of the table and of the line, with the AASs of everything it is made of, their pictures and their CAD, and check it | `packages.py` |
| A module's Raspberry Pi: install FORTE and its container (forte-runtime's `pi/`), run the module, its log | `pi.py` |
| At the bench: status, homing, moves and skills with a watchdog; the stepper's test | `bench.py`, `steptest.py` |
| Jogging a linear axis with the arrow keys (`python jog.py Filling`), by mm or steps, its points noted and its steps per mm measured with a calliper (`calibration/axis-<Module>.csv`) | `jog.py` |
| At the robot: a robot module's status, Reset (the robot home), one skill at a time, Clear; Ctrl-C stops the module | `robotbench.py` |
| At the robot, in T1: one job of its program at a time over the C3 Bridge, with its gripper, at any height over the point, to see whether its points are right | `robotrun.py` |
| A robot's KRL programs over the C3 Bridge: its state and what it needs before its module can run it, our programs on it, a new program put and read back, a program read back (aaspire-internal robot-workflow.md) | `krl.py` |
| The grippers by hand through their ESP32: one opened or closed, timed | `gripper.py` |
| Calibration: a module's processing point found with a shuttle, a robot's base from touches of a shuttle's mark, the robots' variables read (read-only) over the C3 Bridge; every value recorded in `calibration/*.csv` | `calibrate.py` |
| Docker's own networks out of the lab network (172.20.0.0/15) | `docker_pools.py` (`pi.py pools` on a Pi) |
| The lab switch's host table: which port each MAC, and each module, is on (SwOS, digest login) | `switch.py` |
| A module's own service on its Pi: its AASX file (its AASs with pictures and CAD), its position, its health (containers, program, module state, the Pi), HTTP on port 8000 | `module_service/`, `pi.py service` |
| The registration from the switch: each module's service (found by its mDNS announcement or a scan), its port and so its place around the table (`places.yaml`), written to the module and its AAS; a robot module's place is fixed, where its robot stands (`places.yaml` `fixed`). With `--aas` it keeps the modules' AASs in step, keyed by their assets: published from their AASX files with their pictures and CAD, marked connected or disconnected, installed at the place of the line their port has (`Installation`, plan D85), removed only after a week away; on the lab server it runs as the stack's `registration` container (`aas/server.yaml`) | `register.py`, `reconcile.py` |
| A module run in Python (modpy) on its own Pi, instead of FORTE: the inspection module. One container serves OPC UA on 4840 and the module's own service on 8000, and drives the camera: it takes the image, gives a simulated verdict and sends the image to the image store by HTTP | `modpy/compose.yaml`, `pi.py modpy` |
| The image store (SeaweedFS, S3 over HTTP, port 8333, bucket `inspection`): anyone in the lab reads an image by its address, only the camera's key writes; images of good vials are deleted after 2 days (the spec's `keep_passed_days`), those of bad ones stay | `image-store` in `aas/compose.yaml`; its key is made into `aas/.env` |
| The robot modules (Loading, Unloading, Rejecting) on the research server: one modpy for the three KUKAs over the C3 Bridge, OPC UA on 4840, their module service on 172.20.100.172:8000 (`/modules/<Module>/`) | `modpy/robots.compose.yaml` |

```powershell
python aas.py up                                                     # the stack on this computer
python ready.py --without Loading Unloading Rejecting Inspection     # is the lab's line ready for a run without these
python aas.py up --stations                                          # ... with the simulated stations
python -m pytest tests/test_stack.py --stack --stations              # the stack as one system
python publish.py                                                    # every AAS, created or replaced
python publish.py --url http://<server>:8081 --robots <server> --retire-old   # the lab's: also the robot modules; AASs named as before 21 Dec go
python packages.py --out <folder>                                    # an AASX file of each module, the table and the line, with all their parts
python pi.py install --spec ../aseptic-line/cell/modules/capping.yaml --forte ../forte-runtime/bin/forte-aarch64
python bench.py status --spec ../aseptic-line/cell/modules/capping.yaml
python pi.py service --spec ../aseptic-line/cell/modules/stoppering.yaml   # the module service (its image built here)
python pi.py modpy --keys-from admin@172.20.100.172                  # the inspection module, in Python; the store's key read from the server
python register.py --watch 5                                         # place the modules by their switch ports
docker compose -f deploy/modpy/robots.compose.yaml up -d --build    # on the server, in ~/aaspire: the robot modules
```

The tools find the other repositories beside this one (`AAU-AASPIRE/<repo>`): the line's specs in
`aseptic-line`, FORTE in `forte-runtime`, the DMP (`aas-camel-dmp`) and the web UI
(`basyx-aas-web-ui`) for the stack's images. The services' and modpy's images are built from the
folder that holds the repositories (`aas/services.Dockerfile`, `modpy/Dockerfile`). Part of
[AASPIRE](https://github.com/AAU-AASPIRE/aaspire).
