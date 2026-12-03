import pytest


def pytest_addoption(parser):
    parser.addoption("--run-integration", action="store_true", help="Run tests that need the local Sakila MySQL container")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-integration"):
        return
    skip = pytest.mark.skip(reason="needs --run-integration and a running Sakila MySQL container")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)
