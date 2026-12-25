from flightsearch.cli import app


def test_package_imports() -> None:
    assert callable(app)
