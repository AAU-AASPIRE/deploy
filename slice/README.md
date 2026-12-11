# The slice, run live

Phase 7's end-to-end run: a batch of vials through the filling module, simulated in FORTE on this PC,
called through BaSyx and the DMP by bt-controller, planned by pddl-planner from the live state store.
Python: the workspace's environment (`aaspire-tools/.venv`); run from `deploy`.

1. The stack: `python aas.py up --stations` (the state store, BaSyx, the DMP).
2. The module, in a terminal of its own (Modbus simulator, FORTE, the deployed module; Ctrl+C ends it):
   `python cell/sim/run_module.py cell/modules/filling.yaml`, from `aseptic-line`.
3. `python slice/generate_filling.py .cache/filling-aas`: the module's AASs, reached at
   `host.docker.internal:4840`.
4. `python slice/publish_slice.py .cache/filling-aas`: aas-model's instances and examples, the generated
   module in place of the example's. Wait until the DMP has applied it (`repairPending` false).
5. `python slice/prep_module.py`: the module in Execute and free.
6. `python slice/plan_slice.py .cache/filling-aas`: plan, tree and the Process AAS, with the plan as the process graph
   (`--fond`: the graph of PR2's FOND policy instead, Filling's outcomes as guarded edges; PR2 built as pddl-planner's README says,
   and the vendored unified-planning first: `PYTHONPATH=../pddl-planner/third_party/unified-planning`)
   beside the Policy (`--plan-only`,
   `--problem`, `--tree tree.xml` to look at it).
7. The controller, once: `docker run -d --name bt-controller-slice --network lab-aas_default -p 8090:8090
   -e AAS_SERVER=aas-environment -e AAS_PORT=8081 -e AAS_REGISTRY=aas-registry -e AAS_REGISTRY_PORT=8080
   -e STATE_STORE_URL=http://state-store:7878 -e BT_METRICS_DIR=/tmp/metrics
   -e TRACE_INFLUX_URL=http://influxdb:8086 -e TRACE_INFLUX_TOKEN=<INFLUX_TOKEN of aas/.env> bt-controller:execution-model`
   (the trace, plan D48: spans of each unit's steps, phases and checks in InfluxDB's bucket `execution`, which
   `aas.py up` creates; without TRACE_INFLUX_URL nothing is traced).
8. `python slice/run_batch.py --quantity 2 --instances 2`: exits 0 when the batch is COMPLETE.

`two_occupy.py` checks that the module serves two Occupy calls at once (one accepted, one refused).
On 7 Dec 2026 this ran 2 units, 2 at once, both succeeded. Phase 15 step 7 replaces the tree and its
Policy Blob (step 6) with the process graph.
