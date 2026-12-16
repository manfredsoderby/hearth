# Intent bench
Text-only benchmark of local intent matching: fuzzy words (rapidfuzz), a small English embedding model and a small multilingual embedding model (ONNX, downloaded from Hugging Face on first run into /data, about 150 MB).
It has no access to Home Assistant, never sends commands and never touches the voice path. Open the panel, then use `api/run?reps=5`, read `api/state`.
The test set (testset.tsv) is 101 phrases with names removed.
