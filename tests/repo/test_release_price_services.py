import pathlib
import subprocess
import sys

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "tools" / "ci" / "release_price_services.py"


def run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), *args], check=False, capture_output=True, text=True
    )


def test_lists_the_services_each_provider_prices() -> None:
    expected = {"aws": "AmazonEC2", "azure": "Virtual Machines", "gcp": "Compute Engine"}
    for provider, service in expected.items():
        result = run(provider)
        assert result.returncode == 0, result.stderr
        names = result.stdout.splitlines()
        assert service in names
        assert names == sorted(set(names))
        assert all(name.strip() == name and name for name in names)


def test_rejects_an_unknown_provider() -> None:
    result = run("oracle")
    assert result.returncode == 2
    assert "usage" in result.stderr
