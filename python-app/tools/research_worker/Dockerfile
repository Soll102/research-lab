ARG BASE_IMAGE
FROM ${BASE_IMAGE}
COPY runner.py /worker/runner.py
COPY runtime.lock /worker/runtime.lock
COPY assets /worker/assets
RUN ["python3", "-I", "/worker/runner.py", "--verify-runtime", "/worker/runtime.lock"]
USER 65534:65534
WORKDIR /tmp
ENV PYTHONUNBUFFERED=1
