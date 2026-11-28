"""Shared EDCMDR publishing core: protocol, keys, sharing settings and the publisher, for any host app.

Hosts (EDCMDR-client, EDLD) supply commanders through Publisher's hooks and their own name, version and build key.
"""

from importlib import metadata

try:
    __version__ = metadata.version('edcmdr-core')
except metadata.PackageNotFoundError:
    __version__ = ''
