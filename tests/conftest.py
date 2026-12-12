"""Keep every test import away from operator data and live credentials."""
import os
from pathlib import Path
import shutil
import socket
import tempfile

import pytest


_TEST_ROOT = Path(tempfile.mkdtemp(prefix='bountypilot-tests-')).resolve()
# Set before collection: importing app.__main__ opens the Store.
os.environ['DB_PATH'] = str(_TEST_ROOT / 'control.sqlite')
os.environ['PYTHON_DOTENV_DISABLED'] = '1'
os.environ['REPORTS_ROOT'] = str(_TEST_ROOT / 'reports')
for _key in ('AZURE_API_KEY', 'LOCAL_MODEL_API_KEY',
             'BURP_MCP_API_KEY', 'HEXSTRIKE_MCP_API_KEY'):
    os.environ.pop(_key, None)
os.environ.update({
    'AZURE_ENDPOINT': '', 'AZURE_CHAT_COMPLETIONS_URL': '',
    'LOCAL_MODEL_URL': 'http://127.0.0.1:1/v1/schat/completions',
    'LOCAL_MODELS_ENABLED': 'false', 'BURP_MCP_URL': '',
    'HEXSTRIKE_MCP_URL': '', 'ENABLE_KALI_TOOLS': 'false',
    'AUTO_WEB_SCREENSHOTS': 'false',
})


@pytest.fixture(autouse=True)
def offline_test_network(monkeypatch):
    """Tests use local fixtures or mocked providers, never live engagements."""
    original = socket.getaddrinfo

    def local_only(host, *args, **kwargs):
        value = host.decode() if isinstance(host, bytes) else str(host or '')
        if value not in {'localhost', '127.0.0.1', '::1', '', 'None'}:
            raise OSError('Live network disabled in BountyPilot tests; use a local fixture')
        return original(host, *args, **kwargs)

    monkeypatch.setattr(socket, 'getaddrinfo', local_only)


def pytest_sessionfinish(session, exitstatus):
    import sys
    main = sys.modules.get('app.__main__')
    if main is not None and hasattr(main, 'store'):
        main.store.db.close()
    shutil.rmtree(_TEST_ROOT, ignore_errors=True)
