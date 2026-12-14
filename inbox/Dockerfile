ARG BUILD_FROM
FROM ${BUILD_FROM}

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv \
 && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv /opt/inbox \
 && /opt/inbox/bin/pip install --no-cache-dir --upgrade pip==25.3 \
 && /opt/inbox/bin/pip install --no-cache-dir aiohttp==3.14.5

COPY work.py /opt/inbox/work.py
COPY inbox.py /opt/inbox/inbox.py
COPY run.sh /run.sh
RUN chmod a+x /run.sh
CMD ["/run.sh"]
