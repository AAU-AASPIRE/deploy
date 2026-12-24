# The order manager (aaspire-tools modorder, plan D56) for the lab's AAS stack (compose.yaml here): it keeps each order
# in its Order AAS, plans the order's Process AAS with pddl-planner (D58: PDDL 2.1, ENHSP's optimal search, on Java;
# PR2, the FOND solver, still built from the vendored unified-planning) and runs it on bt-controller. Built from the folder that holds the repositories side by
# side (AAU-AASPIRE); orders.Dockerfile.dockerignore keeps the context to what is copied:
#   docker build -f deploy/aas/orders.Dockerfile -t lab-orders .     (in AAU-AASPIRE)
FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends build-essential cmake default-jre-headless \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "pydantic>=2.9,<3" "defusedxml>=0.7,<1" "pyyaml>=6,<7" "rdflib>=7,<8" \
        "basyx-python-sdk>=2.1,<3" "gtpyhop-core==2.0.2" "pyparsing" "networkx" "ConfigSpace" "pddl" "up-enhsp==0.1.1" "numpy>=1.26" "scipy>=1.11" \
        "aas-model @ https://github.com/AAU-AASPIRE/aas-model/archive/16c986011e9b6c97efe6450f52b46fa4b97abf30.zip"
# The message schemas the pinned aas-model names (its submodule MQTTSchemas). An installed aas-model has no copy and
# fetches them from the internet at import; with these the services start on a lab network without it.
ENV MQTT_SCHEMAS_DIR=/app/mqtt_schemas-9447da41e50e692fcce76e5e771d0457aa1d5d20
RUN python -c "import io, tarfile, urllib.request as u; tarfile.open(fileobj=io.BytesIO(u.urlopen('https://github.com/AAU-AASPIRE/mqtt_schemas/archive/9447da41e50e692fcce76e5e771d0457aa1d5d20.tar.gz').read())).extractall('/app', filter='data')" \
    && test -f "$MQTT_SCHEMAS_DIR/command.schema.json"
# PR2 first: its build is the slow step, and changes least.
COPY pddl-planner/third_party/unified-planning pddl-planner/third_party/unified-planning
RUN cd pddl-planner/third_party/unified-planning/unified_planning/engines/up_pr2/pr2 \
    && CMAKE_POLICY_VERSION_MINIMUM=3.5 python build.py release64 \
    && rm -rf builds/release64/search/CMakeFiles builds/release64/translate
COPY iec61499-mgmt-py iec61499-mgmt-py
COPY aaspire-tools aaspire-tools
RUN for r in iec61499-mgmt-py aaspire-tools; do pip install --no-cache-dir --no-deps -e "./$r" || exit 1; done
COPY pddl-planner/pddl_planner pddl-planner/pddl_planner
COPY ontologies ontologies
EXPOSE 8096
ENTRYPOINT ["python", "-m", "modorder"]
