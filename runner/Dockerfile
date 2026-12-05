# The image every repository is installed and tested in: Python 3.11 with git (for packages
# that read their version from git) and a compiler (for packages without wheels).
FROM python:3.11-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends git build-essential \
 && rm -rf /var/lib/apt/lists/*
# Shallow clones have no tags; give setuptools-scm a version instead of failing.
ENV SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1
RUN git config --system --add safe.directory '*'
