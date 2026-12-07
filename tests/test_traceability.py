import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_traceability.py"


def test_specifications_and_tests_are_linked():
    spec = importlib.util.spec_from_file_location("check_traceability", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    tests = module.collect_tests()
    requirements, problems = module.parse_specs()
    problems += module.check(requirements, tests)
    assert problems == []
    matrix = module.MATRIX.read_text(encoding="utf-8")
    assert matrix == module.render_matrix(requirements, tests), "run python scripts/check_traceability.py"
