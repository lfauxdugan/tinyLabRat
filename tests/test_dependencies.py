from importlib.metadata import PackageNotFoundError
from types import SimpleNamespace
from unittest.mock import Mock

from scripts.dependency_setup import ensure_dependencies, ensure_install_tools, requirements_missing


def fake_distributions(packages):
    def find(name):
        if name not in packages:
            raise PackageNotFoundError(name)
        version, requires = packages[name]
        return SimpleNamespace(version=version, requires=requires)

    return find


def test_installed_compatible_dependencies_never_invoke_installer():
    runner = Mock()
    find = fake_distributions({"parent": ("2.0", ["child>=1"]), "child": ("1.2", [])})
    assert ensure_dependencies(["parent>=2,<3"], install=True, finder=find, runner=runner) == 0
    runner.assert_not_called()


def test_missing_transitive_extra_is_detected_without_network():
    find = fake_distributions({"parent": ("2.0", ['binary>=1; extra == "binary"'])})
    assert requirements_missing(["parent[binary]>=2"], find) == ["binary>=1"]
    assert requirements_missing(["parent>=2"], find) == []


def test_old_package_is_detected_and_check_only_does_not_install():
    runner = Mock()
    find = fake_distributions({"parent": ("1.0", [])})
    assert ensure_dependencies(["parent>=2"], finder=find, runner=runner) == 1
    runner.assert_not_called()


def test_install_preserves_cache_and_does_not_force_reinstall_or_upgrade():
    runner = Mock(return_value=SimpleNamespace(returncode=0))
    find = fake_distributions({})
    assert ensure_dependencies(["parent>=2"], install=True, finder=find, runner=runner) == 0
    arguments = runner.call_args.args[0]
    assert arguments[-1] == "parent>=2"
    assert "install" in arguments
    assert not {"--upgrade", "--force-reinstall", "--ignore-installed", "--no-cache-dir"}.intersection(
        arguments
    )


def test_installer_failure_is_reported():
    runner = Mock(return_value=SimpleNamespace(returncode=1))
    assert ensure_dependencies(["missing"], install=True, finder=fake_distributions({}), runner=runner) == 1


def test_bootstrap_security_tools_are_exact_and_use_only_public_wheels():
    runner = Mock(return_value=SimpleNamespace(returncode=0))
    old = fake_distributions({"pip": ("23.2.1", []), "setuptools": ("65.5.0", [])})
    safe = fake_distributions({"pip": ("26.3.1", []), "setuptools": ("84.2.1", [])})
    assert ensure_install_tools(finder=old, runner=runner) == 1
    assert ensure_install_tools(install=True, finder=safe, runner=runner) == 0
    runner.assert_not_called()
    assert ensure_install_tools(install=True, finder=old, runner=runner) == 0
    command = runner.call_args.args[0]
    assert command[-2:] == ["pip==26.3.1", "setuptools==84.2.1"]
    assert "--only-binary=:all:" in command and "--no-deps" in command
    assert "--isolated" in command and "https://pypi.org/simple" in command
