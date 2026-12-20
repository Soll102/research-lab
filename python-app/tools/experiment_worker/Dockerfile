# BASE_IMAGE must be a locally cached immutable repository digest. No pulls.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
LABEL org.ailabs.runtime="experiment-v1"
COPY runner.py /worker/runner.py
USER 65534:65534
WORKDIR /tmp
ENV PYTHONUNBUFFERED=1
ENTRYPOINT ["python3", "-I", "/worker/runner.py"]
