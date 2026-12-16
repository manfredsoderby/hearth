ARG BUILD_FROM
FROM ${BUILD_FROM}

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv \
 && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv /opt/ib \
 && /opt/ib/bin/pip install --no-cache-dir --upgrade pip \
 && /opt/ib/bin/pip install --no-cache-dir aiohttp numpy onnxruntime tokenizers==0.22.1 rapidfuzz huggingface_hub

COPY bench.py testset.tsv /opt/ib/
COPY run.sh /run.sh
RUN chmod a+x /run.sh
CMD ["/run.sh"]
