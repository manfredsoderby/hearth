ARG BUILD_FROM
FROM ${BUILD_FROM}

# The official image already holds SearXNG and its Python. Our launcher writes the settings
# from the app's options, then hands over to the image's own entrypoint.
COPY launcher.py /usr/local/searxng/launcher.py
USER root
ENTRYPOINT ["/usr/local/searxng/.venv/bin/python", "/usr/local/searxng/launcher.py"]
