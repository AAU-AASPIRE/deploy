# The web UI's simulation under the lab's own control: aaspire-tools' modsim, which starts bt-controller for each run on a
# simulated line. Made of two images that are built before it, bt-controller's and the services' (services.Dockerfile: the
# agents' step times and the planar controller's table):
#   docker build -t bt-controller:main bt-controller                                       (in AAU-AASPIRE)
#   docker build -f deploy/aas/scheduler.Dockerfile -t lab-scheduler-simulation .
ARG BT_CONTROLLER=bt-controller:main
ARG SERVICES=lab-services:1.0

# The controller with every library it is linked to, its loader included: its image is another Linux than the services'.
FROM ${BT_CONTROLLER} AS controller
RUN mkdir -p /opt/bt-controller/lib /opt/bt-controller/build \
    && ldd /app/build/bt_controller | awk '/=> \// {print $3}' | xargs -I{} cp -L {} /opt/bt-controller/lib/ \
    && cp -L /lib64/ld-linux-x86-64.so.2 /opt/bt-controller/lib/ \
    && cp /app/build/bt_controller /opt/bt-controller/lib/bt_controller \
    && cp -r /app/config /opt/bt-controller/config \
    && printf '#!/bin/sh\nd=/opt/bt-controller/lib\nexec $d/ld-linux-x86-64.so.2 --library-path $d $d/bt_controller "$@"\n' \
       > /opt/bt-controller/build/bt_controller \
    && chmod +x /opt/bt-controller/build/bt_controller

FROM ${SERVICES}
RUN pip install --no-cache-dir "pyoxigraph>=0.5,<0.6"
COPY --from=controller /opt/bt-controller /opt/bt-controller
COPY aaspire-tools aaspire-tools
RUN pip install --no-cache-dir --no-deps -e ./aaspire-tools
ENV BT_CONTROLLER=/opt/bt-controller/build/bt_controller
EXPOSE 8099
CMD ["python", "-m", "modsim", "--basyx", "http://aas-environment:8081", "--store", "http://state-store:7878", "--http", "8099"]
