"""Which configuration entries are secrets: never shown in the support bundle or
answered by the REST API. The address of a webhook is one: who knows it can use it."""

import re

from epiframe.config.base import ConfigBase
from epiframe.config.property import PropertyType

HIDDEN = "<hidden>"  # shown instead of the value of a secret
SECRET_NAME = re.compile(r"key|token|password|passw|secret|webhook_url", re.IGNORECASE)
SECRET_TYPES = (PropertyType.STRING, PropertyType.PASSWORD)


def is_secret(config: ConfigBase, name: str) -> bool:
    """A password entry, or a text entry named like a key, token, ..."""
    kind = config.get_property(name).type
    if kind == PropertyType.PASSWORD:
        return True
    return kind in SECRET_TYPES and SECRET_NAME.search(name) is not None


def shown_value(config: ConfigBase, name: str) -> str:
    """The value of ``name``, :data:`HIDDEN` for a secret that is set."""
    value = config.get(name)
    return HIDDEN if value and is_secret(config, name) else value
