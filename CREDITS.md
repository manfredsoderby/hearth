# Credits

**Text-to-speech engine:** [Pocket TTS](https://github.com/kyutai-labs/pocket-tts) by Kyutai. Code under the MIT licence; model weights under CC BY 4.0. The weights are downloaded when the app is built and are not stored in this repository.

**Voice:** `vera/voices/vera.safetensors` is derived from recordings of speaker p229 in the CSTR VCTK Corpus:

> Yamagishi, Junichi; Veaux, Christophe; MacDonald, Kirsten (2019). *CSTR VCTK Corpus: English Multi-speaker Corpus
> for CSTR Voice Cloning Toolkit (version 0.92)*. University of Edinburgh, The Centre for Speech Technology Research
> (CSTR). https://doi.org/10.7488/ds/2645

Copyright © The University of Edinburgh. Licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/);
the full licence text is in [`vera/voices/LICENSE-CC-BY-4.0.md`](vera/voices/LICENSE-CC-BY-4.0.md).
The recordings and this derived voice are provided as-is, without warranties of any kind; see section 5 of the licence.
Clips were selected, trimmed, de-clicked and level-matched, then turned into a Pocket TTS voice state with
Kyutai's model. The name "Vera" is Kyutai's name for this speaker's preset.

The audio this app produces is synthetic speech. It is not a recording of a real person speaking, and must not
be presented as one or used to impersonate anyone.

**QR codes (Party games):** `party/www/qrcode.js` is [qrcode-generator](https://github.com/kazuhikoarase/qrcode-generator) by Kazuhiko Arase, MIT licence (notice kept in the file). "QR Code" is a registered trademark of DENSO WAVE.

**Purifier protocol:** the Philips purifier app uses the protocol client from [philips-airctrl](https://github.com/tinkerologie/philips-airctrl) (Apache 2.0, by Ruaan Deysel, building on work by betaboon), installed at build time.

**Other software installed at build time:** [Wyoming](https://github.com/OHF-Voice/wyoming) (MIT),
[num2words](https://github.com/savoirfairelinux/num2words) (LGPL-2.1), [PyTorch](https://pytorch.org) (BSD-3-Clause), [aiocoap](https://github.com/chrysn/aiocoap) (MIT), [pycryptodomex](https://www.pycryptodome.org) (BSD/public domain), [aiomqtt](https://github.com/empicano/aiomqtt) (BSD-3-Clause), [paho-mqtt](https://github.com/eclipse-paho/paho.mqtt.python) (EPL-2.0/EDL-1.0).

**Reminder chime:** `sounds/sounds/reminder-chime.mp3` is cut from "Grandfather clock, hour 1" (ID 1569) by Joseph SARDIN, [BigSoundBank.com](https://bigsoundbank.com) (royalty free; sharing and distribution allowed, attribution optional). Trimmed to three strikes with the clock's own ring after the last strike.

**Fonts and paintings (Front page):** Cormorant Garamond by Christian Thalmann and the Cormorant project authors, SIL Open Font License 1.1 (`frontpage/www/fonts/OFL-Cormorant.txt`). The paintings in `frontpage/www/art` were made for this household.
