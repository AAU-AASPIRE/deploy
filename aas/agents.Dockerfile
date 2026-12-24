# The line's agents where they may drive the real planar table (--driver pmc): the services' image, which has the agents,
# with Planar Motor's library. That is a .NET library Python calls, so mono with it, as in planar-controller's own image.
# Built after the services' (services.Dockerfile):
#   docker build -f deploy/aas/agents.Dockerfile -t lab-agents:1.0 .     (in AAU-AASPIRE)
ARG SERVICES=lab-services:1.0
FROM ${SERVICES}
RUN apt-get update && apt-get install -y --no-install-recommends mono-complete && rm -rf /var/lib/apt/lists/*
COPY planar-controller/dependencies /tmp/dependencies
RUN pip install --no-cache-dir /tmp/dependencies/pmclib-*.whl && rm -r /tmp/dependencies
