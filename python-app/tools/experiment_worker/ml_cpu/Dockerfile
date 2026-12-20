# Build offline using the prepared minimal context. No runtime pip install.
FROM python@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df AS deps
COPY wheelhouse /bundle/wheelhouse
COPY requirements.lock /bundle/requirements.lock
RUN python -I -m pip --isolated install --disable-pip-version-check --no-cache-dir --no-compile --no-index --find-links=/bundle/wheelhouse --only-binary=:all: --require-hashes --prefix=/opt/python -r /bundle/requirements.lock

FROM python@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
LABEL org.ailabs.runtime="experiment-v1" org.ailabs.profile="ml-cpu-py312-v1"
COPY --from=deps /opt/python/lib/python3.12/site-packages/ /usr/local/lib/python3.12/site-packages/
COPY runner.py /worker/runner.py
RUN python -I -m pip check
USER 65534:65534
WORKDIR /tmp
ENV PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
ENTRYPOINT ["python3", "-I", "/worker/runner.py"]
