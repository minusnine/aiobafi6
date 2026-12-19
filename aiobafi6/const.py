"""Constants for aiobafi6."""

# The default delay between device connection attempts.
DELAY_BETWEEN_CONNECTS_SECONDS = 30

# The default timeout waiting for a response to a query before reconnecting.
QUERY_TIMEOUT_SECONDS = 15

# Delay after a property commit before sending a verification query if no push arrives.
COMMIT_VERIFY_DELAY_SECONDS = 5

# TCP keepalive parameters to detect silently dropped / half-open connections.
TCP_KEEPALIVE_IDLE_SECONDS = 30
TCP_KEEPALIVE_INTERVAL_SECONDS = 10
TCP_KEEPALIVE_COUNT = 3
TCP_USER_TIMEOUT_MS = 30000

# The minimum device API version supported by aiobafi6.
MIN_API_VERSION = 4

# The minimum device API version for occupancy support.
OCCUPANCY_MIN_API_VERSION = 5
