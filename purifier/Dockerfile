ARG BUILD_FROM
FROM ${BUILD_FROM}

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv \
 && rm -rf /var/lib/apt/lists/*

# Exact versions; philips-airctrl 1.5.0 was read through and vetted on 29 Nov 2026 before use.
# Only its protocol client is used, so only the client's own dependencies are installed.
RUN python3 -m venv /opt/purifier \
 && /opt/purifier/bin/pip install --no-cache-dir --upgrade pip==25.3 \
 && /opt/purifier/bin/pip install --no-cache-dir --no-deps philips-airctrl==1.5.0 \
 && /opt/purifier/bin/pip install --no-cache-dir aiocoap==0.4.17 pycryptodomex==3.24.2 aiomqtt==2.4.0 paho-mqtt==2.2.0

COPY purifier.py /opt/purifier/purifier.py
COPY run.sh /run.sh
RUN chmod a+x /run.sh
CMD ["/run.sh"]
