ARG BUILD_FROM
FROM ${BUILD_FROM}

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv \
 && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv /opt/voiceid \
 && /opt/voiceid/bin/pip install --no-cache-dir --upgrade pip==25.3 \
 && /opt/voiceid/bin/pip install --no-cache-dir torch==2.6.0+cpu torchaudio==2.6.0+cpu --index-url https://download.pytorch.org/whl/cpu \
 && /opt/voiceid/bin/pip install --no-cache-dir wyoming==1.8.0 speechbrain==1.0.3 "huggingface_hub<0.27" "numpy<2.3"

COPY voiceid.py /opt/voiceid/voiceid.py
COPY run.sh /run.sh
RUN chmod a+x /run.sh
CMD ["/run.sh"]
