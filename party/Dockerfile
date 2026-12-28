ARG BUILD_FROM
FROM ${BUILD_FROM}

# Standard library only: no pip packages.
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY party.py base.py games.py duo.py judge.py colour.py content.py colours.csv COLOUR-NAMES-LICENSE.txt quiz.json puzzles.json /opt/
COPY www /opt/www
COPY run.sh /run.sh
RUN chmod a+x /run.sh
CMD ["/run.sh"]
