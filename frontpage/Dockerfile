ARG BUILD_FROM
FROM ${BUILD_FROM}

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv \
 && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv /opt/frontpage \
 && /opt/frontpage/bin/pip install --no-cache-dir --upgrade pip==25.3 \
 && /opt/frontpage/bin/pip install --no-cache-dir aiohttp==3.14.5

COPY frontpage.py /opt/frontpage/frontpage.py
COPY www /opt/frontpage/www
COPY run.sh /run.sh
RUN chmod a+x /run.sh
CMD ["/run.sh"]
