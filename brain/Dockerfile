ARG BUILD_FROM
FROM ${BUILD_FROM} AS build
# Pinned llama.cpp commit (the one the models were tried with); built for the hub's CPU (AVX2, no AVX-512)
ARG LLAMA_COMMIT=e805ea6e42950253a1e01e3eb66f7fb147d5648b
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential cmake git ca-certificates \
 && git init -q /src && git -C /src fetch -q --depth 1 https://github.com/ggml-org/llama.cpp ${LLAMA_COMMIT} \
 && git -C /src checkout -q FETCH_HEAD \
 && cmake -S /src -B /src/build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF \
      -DGGML_AVX=ON -DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON -DGGML_BMI2=ON \
      -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_OPENSSL=OFF \
 && cmake --build /src/build --target llama-server -j 4

FROM ${BUILD_FROM}
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv libgomp1 ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && mkdir -p /opt/brain
COPY --from=build /src/build/bin/llama-server /usr/local/bin/llama-server
COPY serve.py /opt/brain/serve.py
COPY agent/custom_components/allegra_local /opt/agent/allegra_local
COPY run.sh /run.sh
RUN chmod a+x /run.sh
CMD ["/run.sh"]
