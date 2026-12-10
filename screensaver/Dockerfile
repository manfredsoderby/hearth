ARG BUILD_FROM
FROM ${BUILD_FROM}

# Standard library only: no pip packages.
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY screensaver.py /opt/screensaver.py
COPY www /opt/www
COPY run.sh /run.sh
RUN chmod a+x /run.sh
CMD ["/run.sh"]
