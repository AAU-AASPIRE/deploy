# AASPIRE's Python services for the lab's AAS stack (compose.yaml here): the skill service (modreg
# serve: matching, planning and checking for the web UI, the process AAS) and the line's agents
# (aaspire-mas, python -m aaspire_mas). Built from the folder that holds the repositories side by side
# (AAU-AASPIRE); services.Dockerfile.dockerignore keeps the context to what is copied:
#   docker build -f deploy/aas/services.Dockerfile -t lab-services .     (in AAU-AASPIRE)
# The repositories are installed editable without their dependencies on each other (those name the
# GitHub repositories); the other dependencies are listed here. The tools find the ontologies, the
# line's specs beside them, and the agents modlink in aaspire-tools, as on a PC.
FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "pydantic>=2.9,<3" "defusedxml>=0.7,<1" "pyyaml>=6,<7" "rdflib>=7,<8" \
        "gtpyhop-core==2.0.2" "basyx-python-sdk>=2.1,<3" "zeroconf>=0.132,<1" "asyncua>=1.1,<3" \
        "paho-mqtt>=2,<3" "aiohttp>=3.9,<4" "eclipse-zenoh==1.10.2" "pymongo>=4.13,<5" "requests>=2.31,<3" \
        "aas-model @ https://github.com/AAU-AASPIRE/aas-model/archive/16c986011e9b6c97efe6450f52b46fa4b97abf30.zip"
# The message schemas the pinned aas-model names (its submodule MQTTSchemas). An installed aas-model has no copy and
# fetches them from the internet at import; with these the services start on a lab network without it.
ENV MQTT_SCHEMAS_DIR=/app/mqtt_schemas-9447da41e50e692fcce76e5e771d0457aa1d5d20
RUN python -c "import io, tarfile, urllib.request as u; tarfile.open(fileobj=io.BytesIO(u.urlopen('https://github.com/AAU-AASPIRE/mqtt_schemas/archive/9447da41e50e692fcce76e5e771d0457aa1d5d20.tar.gz').read())).extractall('/app', filter='data')" \
    && test -f "$MQTT_SCHEMAS_DIR/command.schema.json"
COPY iec61499-mgmt-py iec61499-mgmt-py
COPY aaspire-tools aaspire-tools
COPY aaspire-mas aaspire-mas
# Beside the agents, where they look for it: the simulated table and the planner that the simulation service runs lines on.
COPY planar-controller/planar planar-controller/planar
RUN for r in iec61499-mgmt-py aaspire-tools aaspire-mas; do \
        pip install --no-cache-dir --no-deps -e "./$r" || exit 1; done
COPY ontologies ontologies
COPY aseptic-line/cell/modules aseptic-line/cell/modules
# The skill service, the agents' orders over HTTP (POST /orders), and the simulation service.
EXPOSE 8090 8095 8097
