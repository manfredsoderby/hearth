# Credits

**Text-to-speech engine:** [Pocket TTS](https://github.com/kyutai-labs/pocket-tts) by Kyutai. Code under the MIT licence; model weights under CC BY 4.0. The weights are downloaded when the app is built and are not stored in this repository.

**Voice:** `vera/voices/vera.safetensors` is derived from recordings of speaker p229 in the
[CSTR VCTK Corpus 0.92](https://datashare.ed.ac.uk/handle/10283/3443) (Centre for Speech Technology Research,
University of Edinburgh), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
Clips were selected, trimmed, de-clicked and level-matched, then turned into a Pocket TTS voice state with
Kyutai's model. The name "Vera" is Kyutai's name for this speaker's preset.

The audio this app produces is synthetic speech. It is not a recording of a real person speaking, and must not
be presented as one or used to impersonate anyone.

**Other software installed at build time:** [Wyoming](https://github.com/OHF-Voice/wyoming) (MIT),
[num2words](https://github.com/savoirfairelinux/num2words) (LGPL-2.1), [PyTorch](https://pytorch.org) (BSD-3-Clause).
