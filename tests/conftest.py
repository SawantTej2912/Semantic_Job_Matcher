import json
import os
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
for path in (ROOT, os.path.join(ROOT, 'backend')):
    if path not in sys.path:
        sys.path.insert(0, path)

FIXTURES = os.path.join(os.path.dirname(__file__), 'fixtures')


def load_fixture(name):
    with open(os.path.join(FIXTURES, name), encoding='utf-8') as f:
        return json.load(f)


class FakeHttp:
    """Serves fixture JSON in place of the network; records requested URLs."""

    def __init__(self, responses):
        self.responses = responses  # {url_substring: json}
        self.calls = []

    def get_json(self, url, params=None):
        self.calls.append((url, params))
        for fragment, payload in self.responses.items():
            if fragment in url:
                if callable(payload):
                    return payload(params or {})
                return payload
        raise AssertionError(f"unexpected URL {url}")


@pytest.fixture
def fixture():
    return load_fixture


@pytest.fixture(autouse=True)
def _llm_eval_mode(monkeypatch):
    """Tests exercise eval_* LLM tasks with fake HTTP; the product never sets this flag."""
    monkeypatch.setenv('LLM_EVAL_MODE', 'true')
