# Sounds

Puts Allegra's sounds into Home Assistant's media folder (`/media/allegra/`), so that announcements can use them without the Mac.

- `reminder-chime.mp3`: grandfather clock, 3 strikes and the natural ring (6.4 s). Source: BigSoundBank.com, "Grandfather clock, hour 1" (ID 1569).

It copies the files at each start and then stops. It changes nothing else.
Media path for Home Assistant: `media-source://media_source/local/allegra/reminder-chime.mp3`.

Undo: uninstall the app and delete the folder `allegra` in Media.
