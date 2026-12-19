"""Constants for aiobafi6."""

# The default delay between device connection attempts.
DELAY_BETWEEN_CONNECTS_SECONDS = 30

# TCP keepalive parameters to detect silently dropped / half-open connections.
TCP_KEEPALIVE_IDLE_SECONDS = 30
TCP_KEEPALIVE_INTERVAL_SECONDS = 10
TCP_KEEPALIVE_COUNT = 3
TCP_USER_TIMEOUT_MS = 30000

# The minimum device API version supported by aiobafi6.
MIN_API_VERSION = 4

# The minimum device API version for occupancy support.
OCCUPANCY_MIN_API_VERSION = 5
