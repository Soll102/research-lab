ARG BASE_IMAGE
FROM ${BASE_IMAGE}
COPY . /worker/
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN python3 -I /worker/runner.py --verify-runtime /worker/runtime.lock
RUN python3 -I /worker/runner.py --verify-imports
USER 65534:65534
WORKDIR /tmp
