"""The examples run, and print the digests the Rust crate's and the Elixir
package's examples print for the same values."""

import pathlib
import subprocess
import sys

import pytest

EXAMPLES = pathlib.Path(__file__).resolve().parents[1] / "examples"


def run(*args: str) -> str:
    return subprocess.run(
        [sys.executable, *args], cwd=EXAMPLES.parent, capture_output=True, text=True, check=True
    ).stdout


def test_values() -> None:
    out = run("examples/values.py")
    # As the Elixir package's examples/values.exs.
    assert "sha256:fad911ecab7d6c7c681fea6c604041936ab6b853a19522db118a327fac4be56a" in out
    assert "False" not in out.replace("lists:          False", "")


def test_dynamic_identity() -> None:
    out = run("examples/dynamic_identity.py")
    # As the Rust crate's examples/dynamic_identity.rs and the Elixir
    # package's examples/dynamic_identity.exs.
    assert "sha256:584c65aec251868bb8f1c45ed30a700c00746d0bdc5b03e4d2a09d17b587644b" in out
    assert "sha256:2360a4fd061a55030437956ad72b5bcfec71e9626e2f1fec738d0701710e578d" in out
    assert "sha256:6d9061e8728bfdb97ba98d9de64cfda2191ef5c9a3ba7b8315244ce42df0a966" in out
    assert "False" not in out


def test_declared() -> None:
    out = run("examples/declared.py")
    # As the Elixir package's examples/structs.exs.
    assert "sha256:9b4cb711f2e04e90b25ae6a1c4736c9de4d354d1ba489a53d10a2f5dc4066ec3" in out
    assert "sha256:c27d271ca5d9596eeba8a85a4480ca64297c015287601782d7bfe12c4b11cd36" in out
    assert "False" not in out


def test_digest_json() -> None:
    data = "examples/data/"
    out = run("examples/digest_json.py", data + "book.identity.json", data + "book.json")
    # As the Rust crate's and the Elixir package's examples/digest_json.
    assert "sha256:6231e3732f6ef3dd5281a80a737f26d653e96bd60d987ddc9ec0b4fb4b0c4db2" in out
    assert "sha256:4cd9463b52ffd60997a76f2ac8cc1a66d0aaff7af031a503c37570cd96a5fb26" in out


@pytest.mark.parametrize("name", ["pydantic_models.py"])
def test_others(name: str) -> None:
    if (EXAMPLES / name).exists():
        assert "False" not in run(f"examples/{name}")
