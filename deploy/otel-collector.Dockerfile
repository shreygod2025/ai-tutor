# A collector image that can answer a Docker healthcheck.
#
# Why this file exists at all: the official `otel/opentelemetry-collector` image
# is built `FROM scratch`. It contains one binary, `/otelcol`, and no shell, no
# wget and no curl — so BOTH forms of a compose `healthcheck:` (CMD and
# CMD-SHELL) are unrunnable in it, and `docker compose ps` can only ever report
# that container as `running`. The `-contrib` variant has the same base and does
# not help.
#
# W2-T05's done-condition is the word "healthy", and the honest options were
# (a) publish 13133 and probe from the host, leaving one container with no
# health state, or (b) put the same static binary on a base that has a probe.
# This is (b): busybox `wget` from alpine, against the collector's own
# health_check extension. Nothing about the collector itself changes — the
# binary, the entrypoint and the default config path are copied as they ship.
#
# Pin the collector version in ONE place: the build arg below and the
# `otel-collector` service in docker-compose.yml pass it together.

ARG OTELCOL_VERSION=0.160.0

FROM otel/opentelemetry-collector:${OTELCOL_VERSION} AS upstream

FROM alpine:3.22
# busybox already provides wget; ca-certificates lets the OTLP/HTTP exporter
# reach a TLS Langfuse when the Client terminates TLS in front of it (W4).
RUN apk add --no-cache ca-certificates

COPY --from=upstream /otelcol /otelcol

# Same runtime identity the upstream image uses, so a bind-mounted config with
# upstream's expected permissions keeps working.
USER 10001:10001

EXPOSE 4317 4318 13133

ENTRYPOINT ["/otelcol"]
CMD ["--config", "/etc/otelcol/config.yaml"]
