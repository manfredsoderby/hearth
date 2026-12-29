ARG BUILD_FROM
FROM ${BUILD_FROM}

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*

# Tailscale's static build, pinned and checked
RUN curl -fsSL -o /tmp/ts.tgz https://pkgs.tailscale.com/stable/tailscale_1.106.6_amd64.tgz \
 && echo "c5913f5e0ffe507759df6bdc318c6668b808dd798dd48ccdb085403c3b702eb7  /tmp/ts.tgz" | sha256sum -c - \
 && mkdir -p /opt/tailscale && tar -xzf /tmp/ts.tgz -C /opt/tailscale --strip-components=1 && rm /tmp/ts.tgz

RUN python3 -m venv /opt/clubhouse \
 && /opt/clubhouse/bin/pip install --no-cache-dir --upgrade pip==25.3 \
 && /opt/clubhouse/bin/pip install --no-cache-dir aiohttp==3.14.5

COPY app.py login.py tunnel.py shim.js import.html login.html outside.html /opt/clubhouse/
COPY run.sh /run.sh
RUN chmod a+x /run.sh
CMD ["/run.sh"]
