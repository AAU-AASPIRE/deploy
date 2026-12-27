# The slice, run live

Phase 7's end-to-end run: a batch of vials through the line's modules, simulated in FORTE on this PC,
called through BaSyx and the DMP by bt-controller, planned by pddl-planner from the live state store.
Python: the workspace's environment (`aaspire-tools/.venv`); run from `deploy`.

1. The stack: `python aas.py up` (the state store, BaSyx, the DMP).
2. The modules: `docker compose up -d --build` in `simulators/`, all seven, and they come back after a restart of the computer
   (then step 5 again). Or each in a terminal of its own (Modbus simulator, FORTE, the deployed module; Ctrl+C ends it), from
   `aseptic-line`, the ports as in `common.MODULES`:

   ```
   python cell/sim/run_module.py cell/modules/filling.yaml
   python cell/sim/run_module.py cell/modules/stoppering.yaml --opcua-port 4841 --mgmt-port 61511
   python cell/sim/run_module.py cell/modules/capping.yaml --opcua-port 4843 --mgmt-port 61512
   python -m modpy serve cell/modules/python/inspection.yaml --port 4844
   python -m modpy serve cell/modules/python/loading.yaml cell/modules/python/unloading.yaml cell/modules/python/rejecting.yaml --port 4845
   ```

   The last serves the three robots' modules in Python (modpy) with the robots simulated: without `--live` it reaches none.
3. `python slice/generate_modules.py .cache/modules-aas`: the modules' AASs, reached at `host.docker.internal`. What
   each needs, changes and uses up comes from its type in aas-model, through modreg; what it is loaded with at first and where it
   stands, from aas-model's module of that name (its `docs/lab-aas.md`). A planner
   or controller built before 26 Dec 2026 refuses these modules: exchange pddl-planner's and bt-controller's images first.
4. `python slice/publish_slice.py .cache/modules-aas`: aas-model's instances and examples, the generated
   modules in place of theirs. Wait until the DMP has applied it (`repairPending` false). A controller that ran
   before keeps the Operations it has read: `docker restart bt-controller-slice`. A module that is on the server keeps what
   it was loaded with there (`Parameters/MaterialLoad`) and where it stands (`Installation`, with its base's pose), and the
   state store the amount it has left.
5. `python slice/prep_module.py`: the modules in Execute and free.
6. An order, planned by modorder (the stack's `lab-modorder`, port 8098): `POST /orders` with the product and
   quantity, then `POST /orders/<n>/release` once it is Checked.
7. The controller, once: `docker run -d --name bt-controller-slice --network lab-aas_default -p 8090:8090
   -e AAS_SERVER=aas-environment -e AAS_PORT=8081 -e AAS_REGISTRY=aas-registry -e AAS_REGISTRY_PORT=8080
   -e STATE_STORE_URL=http://state-store:7878 -e BT_METRICS_DIR=/tmp/metrics
   -e TRACE_INFLUX_URL=http://influxdb:8086 -e TRACE_INFLUX_TOKEN=<INFLUX_TOKEN of aas/.env> bt-controller:execution-model`
   (the trace, plan D48: spans of each unit's steps, phases and checks in InfluxDB's bucket `execution`, which
   `aas.py up` creates; without TRACE_INFLUX_URL nothing is traced).

`two_occupy.py` checks that the module serves two Occupy calls at once (one accepted, one refused).
The controller compiles each Process AAS's graph into a unit's tree itself (plan 4.14 step 7).
