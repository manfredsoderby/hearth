ARG BUILD_FROM
FROM ${BUILD_FROM} AS build
# Pinned llama.cpp release; built for the hub's CPU (AVX2, no AVX-512)
ARG LLAMA_TAG=b13753
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential cmake git ca-certificates \
 && git clone --depth 1 --branch ${LLAMA_TAG} https://github.com/ggml-org/llama.cpp /src \
 && cmake -S /src -B /src/build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF \
      -DGGML_AVX=ON -DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON -DGGML_BMI2=ON \
      -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_OPENSSL=OFF \
 && cmake --build /src/build --target llama-server -j 4

FROM ${BUILD_FROM}
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv libgomp1 ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && python3 -m venv /opt/bb \
 && /opt/bb/bin/pip install --no-cache-dir wyoming==1.8.0
COPY --from=build /src/build/bin/llama-server /usr/local/bin/llama-server
COPY bench.py testset.tsv /opt/bb/
COPY run.sh /run.sh
RUN chmod a+x /run.sh
CMD ["/run.sh"]
