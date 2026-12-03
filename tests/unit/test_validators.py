import pytest
from pydantic import TypeAdapter, ValidationError

from github.validators import Owner, Path, Ref, Repo


@pytest.mark.parametrize("value", ["octocat", "my-repo.v2", "a_b"])
def test_valid_names(value):
    assert TypeAdapter(Owner).validate_python(value) == value
    assert TypeAdapter(Repo).validate_python(value) == value


@pytest.mark.parametrize("value", ["", "..", ".", "a/b", "a b", "a?b", "a#b", "x" * 101, "a%2Fb"])
def test_invalid_names(value):
    with pytest.raises(ValidationError):
        TypeAdapter(Owner).validate_python(value)


@pytest.mark.parametrize("value", ["../etc/passwd", "a/../b", "/abs", "a\\b", "a/./b", "a\x00b"])
def test_invalid_paths(value):
    with pytest.raises(ValidationError):
        TypeAdapter(Path).validate_python(value)


def test_valid_paths():
    assert TypeAdapter(Path).validate_python("") == ""
    assert TypeAdapter(Path).validate_python("src/app/main.py") == "src/app/main.py"


@pytest.mark.parametrize("value", ["a..b", "/x", "x/", "a b", ""])
def test_invalid_refs(value):
    with pytest.raises(ValidationError):
        TypeAdapter(Ref).validate_python(value)
