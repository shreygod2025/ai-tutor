FROM livekit/livekit-server:v1.12.0
RUN apk add --no-cache python3 socat tini
COPY deploy/railway/livekit-entrypoint.py /railway-entrypoint.py
ENTRYPOINT ["/sbin/tini", "-g", "--", "python3", "/railway-entrypoint.py"]
