# MinIO (servidor) e mc (cliente) compilados do código-fonte oficial (ADR-019).
#
# O projeto MinIO foi arquivado e as imagens oficiais deixaram de ser distribuídas
# (minio/minio saiu do Docker Hub; quay.io exige login). Compilar a última release
# publicada do repositório oficial evita depender de imagens recompiladas por terceiros.
# Cada tag é conferida contra o commit esperado: uma tag reescrita no GitHub quebra o build.

ARG GO_IMAGE=golang:1.24-bookworm

FROM ${GO_IMAGE} AS minio
ARG MINIO_RELEASE=RELEASE.2025-10-15T17-29-55Z
ARG MINIO_COMMIT=9e49d5e7a648f00e26f2246f4dc28e6b07f8c84a
WORKDIR /src
RUN git clone --depth 1 --branch "${MINIO_RELEASE}" https://github.com/minio/minio.git . \
    && test "$(git rev-parse HEAD)" = "${MINIO_COMMIT}"
RUN --mount=type=cache,target=/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    CGO_ENABLED=0 go build -trimpath -tags kqueue \
        -ldflags "$(go run buildscripts/gen-ldflags.go)" -o /out/minio .

FROM ${GO_IMAGE} AS mc
ARG MC_RELEASE=RELEASE.2025-08-13T08-35-41Z
ARG MC_COMMIT=7394ce0dd2a80935aded936b09fa12cbb3cb8096
WORKDIR /src
RUN git clone --depth 1 --branch "${MC_RELEASE}" https://github.com/minio/mc.git . \
    && test "$(git rev-parse HEAD)" = "${MC_COMMIT}"
RUN --mount=type=cache,target=/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    CGO_ENABLED=0 go build -trimpath \
        -ldflags "$(go run buildscripts/gen-ldflags.go)" -o /out/mc .

FROM debian:bookworm-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 1001 --home-dir /data --create-home minio
COPY --from=minio /out/minio /usr/local/bin/minio
COPY --from=mc /out/mc /usr/local/bin/mc
COPY init.sh test-object-lock.sh backup.sh /opt/veriditi/
COPY policies /opt/veriditi/policies
USER minio
ENV MC_CONFIG_DIR=/tmp/.mc
VOLUME ["/data"]
EXPOSE 9000 9001
CMD ["minio", "server", "/data", "--address", ":9000", "--console-address", ":9001"]
