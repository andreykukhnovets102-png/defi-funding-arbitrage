"""Convert between exchange timestamps and UTC ISO strings."""

from datetime import UTC, datetime


def timestamp(value):
    parsed = datetime.fromisoformat(value)
    return int((parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).timestamp() * 1000)


def iso(value):
    return datetime.fromtimestamp(value / 1000, UTC).isoformat()
