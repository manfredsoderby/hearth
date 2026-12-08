ARG BUILD_FROM
FROM ${BUILD_FROM}

# Standard library only: no pip packages.
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 \
 && rm -rf /var/lib/apt/lists/*

COPY newsfeeds.py /opt/newsfeeds.py
CMD ["/usr/bin/python3", "-u", "/opt/newsfeeds.py"]
