# The modules run in Python (modpy) on a Raspberry Pi: the robot modules (the aseptic line's
# cell/modules/python). Built from the folder that holds the repositories side by side (AAU-AASPIRE;
# Dockerfile.dockerignore keeps the context to what it copies):
#   docker build -f deploy/modpy/Dockerfile -t modpy .     (in AAU-AASPIRE)
FROM python:3.12-slim
RUN pip install --no-cache-dir "pydantic>=2.9,<3" "pyyaml>=6,<7" "asyncua>=1.1,<3" "zeroconf>=0.132,<1" "paho-mqtt>=2,<3"
WORKDIR /modpy
COPY aaspire-tools/modgen modgen
# modgen reads a spec's formulas with modplan's grammar.
COPY aaspire-tools/modplan modplan
COPY aaspire-tools/modpy modpy
COPY aseptic-line/cell/modules/python specs
# OPC UA, and the AASX files the registration service fetches (--packages).
EXPOSE 4840 8088
ENTRYPOINT ["python", "-m", "modpy", "serve"]
CMD ["specs/loading.yaml", "--announce"]
