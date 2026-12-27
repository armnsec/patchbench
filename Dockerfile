# The sandbox in which generated code is tested. Build: docker build -t patchbench-sandbox .
FROM python:3.12-slim
RUN pip install --no-cache-dir pytest==9.2.0
COPY patchbench/runner.py /runner.py
ENTRYPOINT ["python", "-I", "/runner.py"]
