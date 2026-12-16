FROM docker.io/library/python:3.15-slim-trixie@sha256:41ffdbb4535cfbbf0217721cee1e491b961b3e72f2bd53b5504317a11f3ad381 AS python-base

USER 0
# Remove pip and its bootstrap module from the runtime, and stage libgcc_s (needed by
# pydantic-core's compiled extension) at a fixed path; distroless base-debian13 lacks it.
RUN ["/usr/local/bin/python", "-c", "import glob, shutil, sysconfig; [shutil.rmtree(p, ignore_errors=True) for p in glob.glob(sysconfig.get_path('platlib') + '/pip*') + glob.glob('/usr/local/bin/pip*')]; shutil.rmtree(sysconfig.get_path('stdlib') + '/ensurepip'); shutil.copy(glob.glob('/usr/lib/*-linux-gnu/libgcc_s.so.1')[0], '/usr/local/lib/libgcc_s.so.1')"]
# Strip stdlib parts the app never uses to keep the runtime small.
RUN rm -rf /usr/local/lib/python3.15/idlelib /usr/local/lib/python3.15/tkinter /usr/local/lib/python3.15/turtledemo /usr/local/lib/python3.15/test \
 && find /usr/local/lib/python3.15 -name '__pycache__' -type d -prune -exec rm -rf {} + \
 && rm -f /usr/local/bin/pydoc* /usr/local/bin/idle*

FROM python-base AS build

COPY --from=ghcr.io/astral-sh/uv:0.13.6@sha256:af22a52f5eafef3d78e551599d405c02df61919d18028f0cea8eda93bc9986d0 /uv /uv
ENV UV_LINK_MODE=copy
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src/ ./src/
RUN ["/uv", "sync", "--locked", "--no-dev", "--no-editable", "--no-cache", "--no-compile", "--python", "/usr/local/bin/python", "--no-managed-python"]

FROM gcr.io/distroless/base-debian13:nonroot@sha256:b829eafe301110cc1d4e506c54a34d3bec972934911e26c10cbd2900f85ab252

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LD_LIBRARY_PATH=/usr/local/lib
COPY --from=python-base /usr/local /usr/local
WORKDIR /app
USER 65532:65532
COPY --from=build /app/.venv /app/.venv
# Fail the build if the distroless runtime is missing a library Python needs.
RUN ["/app/.venv/bin/python", "-c", "import ssl, httpx, fastapi, uvicorn"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["/app/.venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).close()"]
ENTRYPOINT ["/app/.venv/bin/python", "-m", "uvicorn"]
CMD ["fitxtracker.api:app", "--host", "0.0.0.0", "--port", "8000"]
