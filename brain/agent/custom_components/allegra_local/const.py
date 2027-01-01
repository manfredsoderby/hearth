"""Constants for the Allegra Local conversation agent."""
DOMAIN = "allegra_local"
CONF_URL = "brain_url"
CONF_FALLBACK = "fallback_agent"
DEFAULT_URL = "http://2cc80adb-brain:8080"
FIRST_TOKEN_TIMEOUT = 20    # seconds without a first word: ask Claude instead
REPLY_TIMEOUT = 90
WARM_EVERY = 600            # keep the fixed instructions read and ready
HISTORY_TURNS = 4
HA_STREAM_CHARS = 60        # Home Assistant starts speaking a streamed reply once it has more characters than this
