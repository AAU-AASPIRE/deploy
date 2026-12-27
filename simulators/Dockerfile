# The simulated modules of the line, as the lab stack's AASs expect them on this computer (compose.yaml): Martin's module programs
# on FORTE with their Modbus simulator (cell/sim/run_module.py), and those that run in Python (modpy, simulated without --live).
# Built from the folder that holds the repositories side by side (AAU-AASPIRE):
#   docker build -f deploy/simulators/Dockerfile -t module-simulators .
# FORTE is not in git: forte-runtime builds it (fbe/build/modules-linux), one file without libraries.
FROM python:3.12-slim
RUN pip install --no-cache-dir "pydantic>=2.9,<3" "pyyaml>=6,<7" "asyncua>=1.1,<3" "zeroconf>=0.132,<1" "paho-mqtt>=2,<3" \
      "defusedxml>=0.7,<1"
# The repositories lie side by side here too: that is how the programs find each other.
WORKDIR /lab/aseptic-line
ENV PYTHONPATH=/lab/aaspire-tools:/lab/iec61499-mgmt-py PYTHONUNBUFFERED=1
COPY iec61499-mgmt-py/iec61499_mgmt /lab/iec61499-mgmt-py/iec61499_mgmt
COPY aaspire-tools/modgen /lab/aaspire-tools/modgen
COPY aaspire-tools/modplan /lab/aaspire-tools/modplan
COPY aaspire-tools/modpy /lab/aaspire-tools/modpy
COPY aaspire-tools/modlearn /lab/aaspire-tools/modlearn
COPY aseptic-line/cell /lab/aseptic-line/cell
COPY forte-runtime/fbe/build/modules-linux/output/bin/forte /lab/forte-runtime/fbe/build/modules-linux/output/bin/forte
ENTRYPOINT ["python"]
