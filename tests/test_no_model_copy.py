from pathlib import Path


def test_no_model_copy_in_src():
    src = Path(__file__).parent.parent / "src"
    offenders = [str(p) for p in src.rglob("*.py") if "model_copy(" in p.read_text(encoding="utf-8")]
    assert offenders == [], f"model_copy() skips validation, use evolve(): {offenders}"
