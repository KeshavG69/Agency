"""A placeholder in ANTHROPIC_API_KEY must not send Claude models to Anthropic directly."""
import pytest

from app.settings import Settings


@pytest.mark.parametrize("value,expected", [
    ("", False), ("unused", False), ("   ", False), ("sk-or-v1-abc", False), ("sk-ant-api03-abc", True),
    (" sk-ant-api03-abc ", True),
])
def test_only_a_real_anthropic_key_counts(value, expected):
    assert Settings(ANTHROPIC_API_KEY=value).has_anthropic_key is expected
