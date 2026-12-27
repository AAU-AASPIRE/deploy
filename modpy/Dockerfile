# The modules run in Python (modpy; the aseptic line's cell/modules/python): the robots' on the research server
# (robots.compose.yaml), one on a Raspberry Pi of its own (compose.yaml, installed by pi.py modpy). Built from the folder
# that holds the repositories side by side (AAU-AASPIRE; Dockerfile.dockerignore keeps the context to what it copies):
#   docker build -f deploy/modpy/Dockerfile -t modpy .     (in AAU-AASPIRE)
#   --build-arg EXTRA="pillow opencv-python-headless"      also what a camera needs
# The packages are fetched by the computer that builds, for the one it is built for: pip under emulation takes minutes.
FROM --platform=$BUILDPLATFORM python:3.12-slim AS packages
ARG TARGETARCH
ARG EXTRA=""
RUN cpu=$([ "$TARGETARCH" = arm64 ] && echo aarch64 || echo x86_64) && \
    pip install --no-cache-dir --target /packages --only-binary=:all: --python-version 3.12 --implementation cp \
      --platform manylinux_2_28_$cpu --platform manylinux_2_27_$cpu --platform manylinux2014_$cpu --platform manylinux_2_31_$cpu \
      "pydantic>=2.9,<3" "pyyaml>=6,<7" "asyncua>=1.1,<3" "zeroconf>=0.132,<1" "paho-mqtt>=2,<3" $EXTRA

FROM python:3.12-slim
COPY --from=packages /packages /usr/local/lib/python3.12/site-packages
WORKDIR /modpy
COPY aaspire-tools/modgen modgen
# modgen reads a spec's formulas with modplan's grammar.
COPY aaspire-tools/modplan modplan
COPY aaspire-tools/modpy modpy
COPY aseptic-line/cell/modules/python specs
# OPC UA, the module's own service, and the AASX files the registration service fetches (--packages).
EXPOSE 4840 8000 8088
ENTRYPOINT ["python", "-m", "modpy", "serve"]
CMD ["specs/loading.yaml", "--announce"]
