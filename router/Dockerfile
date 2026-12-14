ARG BUILD_FROM
FROM ${BUILD_FROM}

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv \
 && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv /opt/router \
 && /opt/router/bin/pip install --no-cache-dir --upgrade pip==25.3 \
 && /opt/router/bin/pip install --no-cache-dir aiohttp==3.14.5

COPY router.py /opt/router/router.py
COPY agent/custom_components/allegra_router /opt/agent/allegra_router
COPY run.sh /run.sh
RUN chmod a+x /run.sh
CMD ["/run.sh"]
