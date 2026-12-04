import pytest

from repo_embed_orchestrator.paths import canonicalize, is_within


def test_canonicalize_accepts_normal_paths():
    assert canonicalize("src/app/main.py") == "src/app/main.py"
    assert canonicalize("src") == "src"


@pytest.mark.parametrize(
    "bad",
    ["", "   ", "/abs/path", "src//app", "src/./app", "src/../app", "..", "a\\b"],
)
def test_canonicalize_rejects_malformed(bad):
    with pytest.raises(ValueError):
        canonicalize(bad)


def test_is_within_matches_complete_segments_only():
    assert is_within("src", "src")
    assert is_within("src/app/main.py", "src")
    assert not is_within("src/toolshed/x.py", "src/tools")
    assert not is_within("src", "src/app")
    assert not is_within("other", "src")
