ARG PYTHON_BUILDER_IMAGE=python:3.14.10-trixie@sha256:ad2c638e3933dac3a94f03543b45b9b3b8d5fb4580d94b8b2291ac95c2d0797b
ARG PYTHON_RUNTIME_IMAGE=python:3.14.10-slim-trixie@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604
ARG TARGETARCH

# BuildKit selects the matching, individually pinned manylinux image.
FROM --platform=linux/amd64 quay.io/pypa/manylinux_2_28_x86_64@sha256:4131ddd7acb9c6c966af02fe7e71edc51e078c2d41f475966697676430bfa2ae AS pillow-amd64
FROM --platform=linux/arm64 quay.io/pypa/manylinux_2_28_aarch64@sha256:abd1230aa9e4058a74b89d27cd14ba18c0db036d7bfe6e6f219a29ea63c24eb6 AS pillow-arm64
FROM pillow-${TARGETARCH} AS pillow-builder

ENV PATH="/opt/python/cp314-cp314/bin:${PATH}"
RUN --mount=type=bind,source=deploy/app-image,target=/recipe \
    set -eu; \
    mkdir -p /pillow-inputs; \
    cd /pillow-inputs; \
    while read -r checksum name url; do \
        mkdir -p "$(dirname "$name")"; \
        curl --fail --location --retry 2 --silent --show-error "$url" --output "$name"; \
        printf '%s  %s\n' "$checksum" "$name" | sha256sum --check --strict; \
    done < /recipe/pillow-sources.lock; \
    mkdir avif; \
    while read -r commit tree name url; do \
        checkout="$(mktemp -d)"; \
        git -C "$checkout" init -q; \
        git -C "$checkout" fetch --depth=1 --no-tags "$url" "$commit"; \
        test "$(git -C "$checkout" rev-parse 'FETCH_HEAD^{commit}')" = "$commit"; \
        test "$(git -C "$checkout" rev-parse 'FETCH_HEAD^{tree}')" = "$tree"; \
        git -C "$checkout" archive --format=tar --output="/pillow-inputs/avif/$name.tar" "$commit"; \
        rm -rf "$checkout"; \
    done < /recipe/pillow-git-sources.lock; \
    python -m pip install --no-cache-dir --require-hashes --only-binary=:all: \
        -r /recipe/pillow-build-requirements.lock
RUN --network=none --mount=type=bind,source=deploy/app-image,target=/recipe \
    bash /recipe/build-pillow.sh

FROM ${PYTHON_BUILDER_IMAGE} AS builder

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV VIRTUAL_ENV=/opt/venv
ENV PATH="${VIRTUAL_ENV}/bin:${PATH}"

ARG PYTORCH_INDEX_URL=https://download.pytorch.org/whl/cpu

COPY requirements.txt .

RUN python -m venv "${VIRTUAL_ENV}" \
    && pip install --no-cache-dir --upgrade pip==26.3 \
    && pip install --no-cache-dir --no-deps \
        --index-url "${PYTORCH_INDEX_URL}" \
        torch==2.13.0 torchvision==0.28.0

RUN --mount=type=bind,from=pillow-builder,source=/wheelhouse,target=/wheelhouse \
    (cd /wheelhouse && sha256sum --check --strict SHA256SUMS) \
    && pip install --no-cache-dir --no-deps --no-index /wheelhouse/pillow-13.0.0-*.whl \
    && pip install --no-cache-dir -r requirements.txt \
    && pip check

FROM ${PYTHON_RUNTIME_IMAGE} AS runtime

RUN set -eu; \
    snapshot=20261205T000000Z; \
    openssl_version='3.5.10-1~deb13u1'; \
    libzstd_version='1.5.7+dfsg-1+deb13u1'; \
    debian_keyring=/usr/share/keyrings/debian-archive-keyring.gpg; \
    printf 'deb [check-valid-until=no signed-by=%s] https://snapshot.debian.org/archive/debian/%s/ trixie main\n' "$debian_keyring" "$snapshot" > /tmp/vddai-snapshot.list; \
    printf 'deb [check-valid-until=no signed-by=%s] https://snapshot.debian.org/archive/debian-security/%s/ trixie-security main\n' "$debian_keyring" "$snapshot" >> /tmp/vddai-snapshot.list; \
    apt-get -o Dir::Etc::sourcelist=/tmp/vddai-snapshot.list -o Dir::Etc::sourceparts=- update; \
    apt-get -o Dir::Etc::sourcelist=/tmp/vddai-snapshot.list -o Dir::Etc::sourceparts=- install -y --no-install-recommends \
        "libssl3t64=$openssl_version" "openssl=$openssl_version" "openssl-provider-legacy=$openssl_version" \
        "libzstd1=$libzstd_version"; \
    rm -f /tmp/vddai-snapshot.list; \
    rm -rf /var/lib/apt/lists/*; \
    /usr/local/bin/python -m pip uninstall --yes pip; \
    rm -f /usr/local/lib/python3.14/ensurepip/_bundled/pip-*.whl

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV VIRTUAL_ENV=/opt/venv
ENV PATH="${VIRTUAL_ENV}/bin:${PATH}"

ARG SOURCE_REPOSITORY
ARG SOURCE_REVISION
ARG IMAGE_VERSION

LABEL org.opencontainers.image.source="${SOURCE_REPOSITORY}" \
      org.opencontainers.image.revision="${SOURCE_REVISION}" \
      org.opencontainers.image.version="${IMAGE_VERSION}"

COPY --from=builder /opt/venv /opt/venv
COPY --from=pillow-builder /wheelhouse/SHA256SUMS /usr/local/share/vddai/pillow-wheel.sha256
COPY scripts/registry_maintenance.py ./scripts/registry_maintenance.py
COPY app ./app
COPY ml ./ml
COPY alembic ./alembic
COPY alembic.ini ./

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
