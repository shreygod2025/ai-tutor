"""Map Railway's public ICE/TCP port onto its container port, without UDP."""
import json
import os
import socket
import subprocess
from pathlib import Path

proxy_host = os.environ["RAILWAY_TCP_PROXY_DOMAIN"]
public_port = int(os.environ["RAILWAY_TCP_PROXY_PORT"])
application_port = int(os.environ["RAILWAY_TCP_APPLICATION_PORT"])
public_ip = socket.gethostbyname(proxy_host)
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
    sock.connect((public_ip, public_port))
    local_ip = sock.getsockname()[0]

config = {
    "port": int(os.environ["PORT"]),
    "keys": {os.environ["LIVEKIT_API_KEY"]: os.environ["LIVEKIT_API_SECRET"]},
    "rtc": {
        "tcp_port": public_port,
        "force_tcp": True,
        "use_external_ip": False,
        "node_ip": public_ip,
    },
    "logging": {"level": "info"},
}
config_path = Path("/tmp/livekit-railway.json")
config_path.touch(mode=0o600)
config_path.write_text(json.dumps(config))
if application_port != public_port:
    # Use the interface address: a loopback target misses Pion's ICE mux lookup.
    subprocess.Popen([
        "socat", f"TCP-LISTEN:{application_port},fork,reuseaddr",
        f"TCP:{local_ip}:{public_port}",
    ])
os.execv("/livekit-server", ["/livekit-server", "--config", str(config_path)])
