# The camera service of an inspection module (python -m modpy camera, aaspire-tools), beside FORTE on its Raspberry
# Pi. Built here for arm64 and shipped by pi.py camera; by hand, from the folder that holds the repositories side by
# side (AAU-AASPIRE):
#   docker build -f deploy/camera/Dockerfile -t camera-service .
FROM python:3.12-slim
RUN pip install --no-cache-dir "pydantic>=2.9,<3" "pyyaml>=6,<7" "pillow>=10,<13" "opencv-python-headless>=4.9,<5"
WORKDIR /camera
COPY aaspire-tools/modgen modgen
# modgen reads a spec's formulas with modplan's grammar.
COPY aaspire-tools/modplan modplan
COPY aaspire-tools/modpy modpy
COPY aseptic-line/cell/modules/inspection.yaml specs/
ENTRYPOINT ["python", "-m", "modpy", "camera"]
CMD ["specs/inspection.yaml", "--data", "/data"]
