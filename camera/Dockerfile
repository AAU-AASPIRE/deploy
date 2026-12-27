# The camera service of an inspection module (python -m modpy camera, aaspire-tools), beside FORTE on its Raspberry
# Pi. Built here for arm64 and shipped by pi.py camera; by hand, from the folder that holds the repositories side by
# side (AAU-AASPIRE):
#   docker build -f deploy/camera/Dockerfile -t camera-service .
# The packages are fetched by the computer that builds, for the one it is built for: pip under emulation takes minutes.
FROM --platform=$BUILDPLATFORM python:3.12-slim AS packages
ARG TARGETARCH
RUN cpu=$([ "$TARGETARCH" = arm64 ] && echo aarch64 || echo x86_64) && \
    pip install --no-cache-dir --target /packages --only-binary=:all: --python-version 3.12 --implementation cp \
      --platform manylinux_2_28_$cpu --platform manylinux_2_27_$cpu --platform manylinux2014_$cpu \
      "pydantic>=2.9,<3" "pyyaml>=6,<7" "pillow>=10,<13" "opencv-python-headless>=4.9,<5"

FROM python:3.12-slim
COPY --from=packages /packages /usr/local/lib/python3.12/site-packages
WORKDIR /camera
COPY aaspire-tools/modgen modgen
# modgen reads a spec's formulas with modplan's grammar.
COPY aaspire-tools/modplan modplan
COPY aaspire-tools/modpy modpy
COPY aseptic-line/cell/modules/inspection.yaml specs/
ENTRYPOINT ["python", "-m", "modpy", "camera"]
CMD ["specs/inspection.yaml", "--data", "/data"]
