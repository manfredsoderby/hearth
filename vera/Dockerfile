ARG BUILD_FROM
FROM ${BUILD_FROM}

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv \
 && rm -rf /var/lib/apt/lists/*

# Exact versions: an update only happens when this file changes and is tested first
RUN python3 -m venv /opt/vera \
 && /opt/vera/bin/pip install --no-cache-dir --upgrade pip==25.3 \
 && /opt/vera/bin/pip install --no-cache-dir torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu \
 && /opt/vera/bin/pip install --no-cache-dir pocket-tts==4.0.1 tokenizers==0.23.1 wyoming==1.11.0 num2words==0.5.14

# The model and voice are baked in at build time; at runtime Vera never touches the internet
ENV HF_HOME=/opt/vera/hf
RUN /opt/vera/bin/python -c "from pocket_tts import TTSModel; m = TTSModel.load_model(language='english'); m.get_state_for_audio_prompt('vera')"
ENV HF_HUB_OFFLINE=1

COPY vera_wyoming.py normalize.py /opt/vera/
COPY voices /opt/vera/voices
COPY run.sh /run.sh
RUN chmod a+x /run.sh
CMD ["/run.sh"]
