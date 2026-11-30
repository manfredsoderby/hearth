ARG BUILD_FROM
FROM ${BUILD_FROM}
RUN apt-get update && apt-get install -y --no-install-recommends python3 && rm -rf /var/lib/apt/lists/*
COPY bench.py /bench.py
COPY tests.json /tests.json
COPY run.sh /run.sh
RUN chmod a+x /run.sh
ENTRYPOINT []
CMD ["/run.sh"]
