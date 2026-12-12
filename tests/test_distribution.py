from pathlib import Path


def test_v11_distribution_has_no_forge_runtime():
    root = Path(__file__).resolve().parents[1]
    assert not (root / "forge").exists()
    assert not (root / "run_forge.sh").exists()


def test_v11_docs_are_present():
    root = Path(__file__).resolve().parents[1]
    for rel in ("README.md", "docs/V11-ARCHITECTURE.md", "docs/V11-BUILD.md", "docs/MIGRATION-10.35.4-TO-11.md"):
        assert (root / rel).is_file()
