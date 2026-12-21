"""Import megakino without network access and without CLI arguments.

megakino.src.common fetches the current domain at import time and
megakino.src.parser parses sys.argv at import time.
"""
import sys
from unittest import mock

sys.argv = [sys.argv[0]]


class _DomainResponse:
    text = "megakino.test\n"

    def raise_for_status(self):
        pass


with mock.patch("requests.get", return_value=_DomainResponse()):
    import megakino.src.common  # noqa: E402,F401
