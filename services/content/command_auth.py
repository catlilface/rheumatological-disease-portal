"""Authenticate BFF command bytes before trusting any Kafka actor identifiers."""
from dataclasses import replace
import hmac
from pathlib import Path
import re
import struct

DELIVERY_HEADER = 'mis-delivery'
COMMAND_SIGNATURE_HEADER = 'mis-content-signature'
_DOMAIN = b'rheuma.content-command.v1\x00'


def validate_key(key):
    if not isinstance(key, bytes) or len(key) != 32:
        raise ValueError('Content command authentication requires a 256-bit key')
    return key


def load_command_key(path):
    try:
        text = Path(path).read_text(encoding='ascii').strip()
        if not re.fullmatch(r'[0-9a-fA-F]{64}', text):
            raise ValueError
        return validate_key(bytes.fromhex(text))
    except (OSError, ValueError, UnicodeError, TypeError):
        raise ValueError('Content command authentication key is unavailable or invalid') from None


def _signature(record, key, metadata):
    parts = (record.topic.encode('utf-8'), record.key.encode('utf-8'), record.value, metadata)
    digest = hmac.new(key, _DOMAIN, 'sha256')
    for part in parts:
        digest.update(struct.pack('>Q', len(part)))
        digest.update(part)
    return digest.digest()


def sign_record(record, key):
    validate_key(key)
    metadata = [value for name, value in record.headers if name == DELIVERY_HEADER]
    if len(metadata) != 1 or not isinstance(metadata[0], bytes):
        raise ValueError('Command requires one delivery metadata header')
    headers = [(name, value) for name, value in record.headers if name != COMMAND_SIGNATURE_HEADER]
    return replace(record, headers=[*headers, (COMMAND_SIGNATURE_HEADER, _signature(record, key, metadata[0]))])


def verify_record(record, key):
    validate_key(key)
    try:
        metadata = [value for name, value in record.headers if name == DELIVERY_HEADER]
        signatures = [value for name, value in record.headers if name == COMMAND_SIGNATURE_HEADER]
        if (len(metadata) != 1 or not isinstance(metadata[0], bytes)
                or len(signatures) != 1 or not isinstance(signatures[0], bytes) or len(signatures[0]) != 32
                or not isinstance(record.value, bytes)):
            return False
        return hmac.compare_digest(signatures[0], _signature(record, key, metadata[0]))
    except (AttributeError, TypeError, ValueError, UnicodeError):
        return False
