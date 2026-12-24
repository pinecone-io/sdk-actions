# Isolation comes from the flags in scripts/sandbox.py, not from this image.
FROM python:3.13-slim-trixie@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/work/src:/work/deps
# If these were missing, a probe would exit 127, which a script can also return.
RUN ["timeout", "10", "python3", "--version"]
USER 65534:65534
