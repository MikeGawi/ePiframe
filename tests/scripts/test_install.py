"""Tests of install.sh: its functions run in bash (the script is sourced).

Nothing here needs root, apt or the network: commands that would are replaced by
shell functions defined before the call (e.g. ``function as_user { "$@"; }``), and
git repositories are local.
"""

import getpass
import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from epiframe.core import system
from epiframe.core import wifi as core_wifi
from epiframe.display import hdmi

ROOT = Path(__file__).resolve().parents[2]
INSTALL = ROOT / "install.sh"
GIT = (
    "git",
    "-c",
    "user.name=Test",
    "-c",
    "user.email=test@example.com",
    "-c",
    "init.defaultBranch=main",
    "-c",
    "advice.detachedHead=false",
)
# run as the current user instead of sudo -u (no braces: the scripts are formatted)
AS_USER = 'as_user() ( "$@" ); EPI_USER=$(id -un);'
NO_SERVICE = "function installed_service_dir { :; };"

Bash = Callable[..., subprocess.CompletedProcess[str]]


def run_bash(
    script: str, stdin: str = "", env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        # $0 must not be install.sh, otherwise the sourced script runs main
        ["bash", "-c", f'source "$1"\n{script}', "bash", str(INSTALL)],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env={**os.environ, **(env or {})},
    )


@pytest.fixture
def bash() -> Bash:
    return run_bash


def git(*arguments: str | Path) -> str:
    return subprocess.run(
        [*GIT, *map(str, arguments)],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    ).stdout.strip()


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    """A repository with release tags and a v2 branch."""
    repository = tmp_path / "origin"
    repository.mkdir()
    git("-C", repository, "init", "-q")
    (repository / "src" / "epiframe").mkdir(parents=True)
    (repository / "src" / "epiframe" / "__init__.py").write_text("")
    for tag in ("v1.9.6", "v2.0.0-alpha.3", "v2.0.0", "v2.1.0", "v2.2.0-beta.1"):
        (repository / "version").write_text(tag)
        git("-C", repository, "add", "-A")
        git("-C", repository, "commit", "-qm", tag)
        git("-C", repository, "tag", tag)
    git("-C", repository, "branch", "v2")
    return repository


@pytest.fixture
def checkout(tmp_path: Path, origin: Path) -> Path:
    folder = tmp_path / "ePiframe"
    git("clone", "-q", origin, folder)
    git("-C", folder, "checkout", "-q", "v2.0.0")
    return folder


def test_help_and_next_steps_run_without_root() -> None:
    for option, text in (("--help", "--update"), ("--next-steps", "check-config")):
        result = subprocess.run(
            ["bash", str(INSTALL), option],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

        assert result.returncode == 0
        assert text in result.stdout


def test_parse_arguments(bash: Bash) -> None:
    result = bash(
        "parse_arguments --update --path /opt/frame --user frame --branch v2"
        " --repo /tmp/repo --yes --no-hardware\n"
        'echo "$ACTION|$INSTALL_DIR|$EPI_USER|$REF|$REPO_URL|$ASSUME_YES|$HARDWARE"'
    )

    assert result.stdout == "update|/opt/frame|frame|v2|/tmp/repo|1|0\n"


def test_parse_arguments_defaults(bash: Bash) -> None:
    result = bash(
        'parse_arguments; echo "$ACTION|$INSTALL_DIR|$REF|$ASSUME_YES|$HARDWARE"'
    )

    assert result.stdout == "install|||0|1\n"


@pytest.mark.parametrize(
    ("arguments", "message"),
    [("--what", "Unknown option --what"), ("--path", "--path needs a value")],
)
def test_parse_arguments_errors(bash: Bash, arguments: str, message: str) -> None:
    result = bash(f"parse_arguments {arguments}; echo continued")

    assert result.returncode == 1
    assert message in result.stderr
    assert "continued" not in result.stdout


@pytest.mark.parametrize(
    ("machine", "target"),
    [
        ("armv6l", "arm-unknown-linux-musleabihf"),
        ("armv7l", "armv7-unknown-linux-gnueabihf"),
        ("aarch64", "aarch64-unknown-linux-gnu"),
        ("x86_64", "x86_64-unknown-linux-gnu"),
    ],
)
def test_uv_target(bash: Bash, machine: str, target: str) -> None:
    assert bash(f"uv_target {machine}").stdout == f"{target}\n"


def test_uv_target_unknown(bash: Bash) -> None:
    assert bash("uv_target mips").returncode == 1


@pytest.mark.parametrize(
    ("version", "minimum", "result"),
    [
        ("0.11.19", "0.11.19", 0),
        ("0.11.20", "0.11.19", 0),
        ("0.12.0", "0.11.19", 0),
        ("0.11.9", "0.11.19", 1),
        ("0.9.30", "0.11.19", 1),
    ],
)
def test_version_at_least(bash: Bash, version: str, minimum: str, result: int) -> None:
    assert bash(f"version_at_least {version} {minimum}").returncode == result


def test_find_uv(bash: Bash, tmp_path: Path) -> None:
    uv = tmp_path / "uv"
    uv.write_text('#!/bin/sh\necho "uv $VERSION (x)"\n')
    uv.chmod(0o755)

    found = bash(f"BIN_DIR={tmp_path}; find_uv", env={"VERSION": "0.12.1"})
    old = bash(
        f"BIN_DIR={tmp_path}; PATH=/usr/bin:/bin; find_uv", env={"VERSION": "0.1.0"}
    )

    assert found.stdout == f"{uv}\n"
    assert old.returncode == 1


def test_latest_tag_skips_pre_releases_and_1x(bash: Bash, origin: Path) -> None:
    assert bash(f"latest_tag {origin}").stdout == "v2.1.0\n"


def test_latest_tag_without_releases(bash: Bash, origin: Path) -> None:
    for tag in ("v2.0.0", "v2.1.0"):
        git("-C", origin, "tag", "-d", tag)

    assert bash(f"latest_tag {origin}").stdout == ""
    assert bash(f"latest_tag {origin.parent / 'missing'}").stdout == ""


@pytest.mark.parametrize("folder", ["/home/pi/ePiframe", "/opt/e-Pi_frame.2"])
def test_check_install_dir_accepts(bash: Bash, folder: str) -> None:
    assert bash(f"check_install_dir {folder}").returncode == 0


@pytest.mark.parametrize(
    "folder", ["relative/ePiframe", "'/home/pi/my frame'", "'/a|b'"]
)
def test_check_install_dir_refuses(bash: Bash, folder: str) -> None:
    result = bash(f"check_install_dir {folder}")

    assert result.returncode == 1
    assert "must be an absolute path" in result.stderr


def test_check_user(bash: Bash) -> None:
    assert "Run the installer with sudo" in bash("EPI_USER=; check_user").stderr
    assert "There is no user" in bash("EPI_USER=no-such-user-x; check_user").stderr
    assert bash(f"EPI_USER={getpass.getuser()}; check_user").returncode == 0


@pytest.mark.parametrize(
    ("machine", "hardware", "message"),
    [
        ("x86_64", 1, "This is not a Raspberry Pi (x86_64)"),
        ("mips", 0, "Unsupported architecture mips"),
    ],
)
def test_check_machine_refuses(
    bash: Bash, machine: str, hardware: int, message: str
) -> None:
    result = bash(
        f"function machine {{ echo {machine}; }}; HARDWARE={hardware}; check_machine"
    )

    assert result.returncode == 1
    assert message in result.stderr


@pytest.mark.parametrize("machine", ["x86_64", "armv6l", "aarch64"])
def test_check_machine_without_hardware(bash: Bash, machine: str) -> None:
    result = bash(f"function machine {{ echo {machine}; }}; HARDWARE=0; check_machine")

    assert result.returncode == 0


def test_check_python(bash: Bash) -> None:
    assert bash(f"SYSTEM_PYTHON={sys.executable}; check_python").returncode == 0
    missing = bash("SYSTEM_PYTHON=/no/python; check_python")
    assert "There is no /no/python" in missing.stderr


def test_check_python_too_old(bash: Bash, tmp_path: Path) -> None:
    python = tmp_path / "python3"
    python.write_text('#!/bin/sh\n[ "$1" = -V ] && echo "Python 3.9.2"\nexit 1\n')
    python.chmod(0o755)

    result = bash(f"SYSTEM_PYTHON={python}; check_python")

    assert result.returncode == 1
    assert "needs Python 3.11 or newer (Python 3.9.2)" in result.stderr


@pytest.mark.parametrize(
    ("machine", "hardware", "pi", "build"),
    [
        ("armv6l", 1, True, False),
        ("aarch64", 1, True, True),
        ("aarch64", 0, False, False),
        ("x86_64", 0, False, False),
    ],
)
def test_apt_packages(
    bash: Bash, machine: str, hardware: int, pi: bool, build: bool
) -> None:
    packages = bash(
        f"function machine {{ echo {machine}; }}; HARDWARE={hardware}; apt_packages"
    ).stdout.split()

    assert packages[:3] == ["git", "ca-certificates", "curl"]
    assert {"imagemagick", "fbi", "dcraw", "webp", "python3"} <= set(packages)
    assert ("liblgpio1" in packages) is pi
    assert ("swig" in packages) is build
    assert ("liblgpio-dev" in packages) is build


def test_apt_get_retries_downloads(bash: Bash) -> None:
    result = bash(
        'function apt-get { echo "$DEBIAN_FRONTEND $*"; };'
        " apt_get update -q; apt_install git curl"
    )

    assert result.stdout.splitlines() == [
        "noninteractive -o Acquire::Retries=3 update -q",
        "noninteractive -o Acquire::Retries=3 install -y -q git curl",
    ]


# apt-get install fails FAILURES times (counted in the file $COUNT), sleep is recorded
FLAKY_APT = (
    'function apt-get { [[ " $* " == *" update "* ]] && return 0; echo x >> "$COUNT";'
    ' (( $(wc -l < "$COUNT") > FAILURES )); };'
    ' function sleep { echo "slept $1"; };'
)


@pytest.mark.parametrize(("failures", "code", "attempts"), [(0, 0, 1), (2, 0, 3)])
def test_apt_install_is_tried_again(
    bash: Bash, tmp_path: Path, failures: int, code: int, attempts: int
) -> None:
    count = tmp_path / "count"
    count.touch()

    result = bash(
        f"COUNT={count}; FAILURES={failures}; {FLAKY_APT}"
        ' apt_install_retry git; echo "rc=$?"'
    )

    assert result.stdout.splitlines()[-1] == f"rc={code}"
    assert len(count.read_text().splitlines()) == attempts
    for attempt in range(1, attempts):
        assert (
            f"Attempt {attempt} of 3 failed, trying again in 30 seconds"
            in result.stdout
        )
    assert result.stdout.count("slept 30") == attempts - 1


# prints its calls; no package is found, apt-get update ends with UPDATE_CODE
BROKEN_APT = (
    'function apt-get { echo "apt $3"; [[ $3 == install ]] && return 100;'
    ' return "$UPDATE_CODE"; }; function sleep { :; };'
)


@pytest.mark.parametrize("update_code", [0, 100])
def test_package_lists_are_updated_before_another_attempt(
    bash: Bash, update_code: int
) -> None:
    result = bash(
        f"UPDATE_CODE={update_code}; {BROKEN_APT} apt_install_retry git || echo failed"
    )

    calls = [line for line in result.stdout.splitlines() if "Attempt" not in line]
    assert calls == [
        "apt install",
        "apt update",
        "apt install",
        "apt update",
        "apt install",
        "failed",
    ]


def test_failed_packages_show_the_mirror_hint(bash: Bash, tmp_path: Path) -> None:
    count, log = tmp_path / "count", tmp_path / "install.log"
    count.touch()

    result = bash(
        f"COUNT={count}; FAILURES=9; LOG={log}; HARDWARE=0; {FLAKY_APT}"
        " function check_python { :; }; install_system_packages; echo after"
    )

    assert result.returncode == 1
    assert "after" not in result.stdout
    # all attempts, no pause after the last one
    assert len(count.read_text().splitlines()) == 3
    assert result.stdout.count("slept") == 0  # the sleeps go to the log
    assert log.read_text().count("slept 30") == 2
    assert f"Installing 8 packages failed, the full output is in {log}" in result.stderr
    assert "Acquire::ForceIPv4" in result.stderr
    assert "/etc/apt/sources.list" in result.stderr


def test_step_failed_without_a_hint(bash: Bash) -> None:
    result = bash("LOG=/nonexistent/log; step_failed 'Copying'")

    assert result.returncode == 1
    assert result.stderr.strip().endswith("Error: Copying failed")


def test_python_modules(bash: Bash) -> None:
    assert "lgpio" in bash("HARDWARE=1; python_modules").stdout.split()
    modules = bash("HARDWARE=0; python_modules").stdout.split()
    assert "epiframe.cli" in modules
    assert "lgpio" not in modules


@pytest.mark.parametrize("code", [0, 3])
def test_check_python_modules_runs_in_an_empty_folder(
    bash: Bash, tmp_path: Path, code: int
) -> None:
    # like lgpio: a file in the current folder (fails where it can't write)
    python = tmp_path / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text(
        f"#!/bin/sh\npwd > {tmp_path}/folder\nls -A >> {tmp_path}/folder\n"
        f'touch .lgd-nfy0\necho "$@" > {tmp_path}/arguments\nexit {code}\n'
    )
    python.chmod(0o755)

    result = bash(f"{AS_USER} HARDWARE=1; INSTALL_DIR={tmp_path}; check_python_modules")

    folder, *content = (tmp_path / "folder").read_text().splitlines()
    assert result.returncode == code
    assert content == []
    assert not Path(folder).exists()
    assert Path(folder) != Path.cwd()
    assert "lgpio" in (tmp_path / "arguments").read_text().split()


def test_python_modules_are_importable_in_the_dev_environment() -> None:
    modules = run_bash("HARDWARE=0; python_modules").stdout.split()

    subprocess.run(
        [
            sys.executable,
            "-c",
            "import importlib, sys; [importlib.import_module(m) for m in sys.argv[1:]]",
            *modules,
        ],
        check=True,
        timeout=60,
    )


def test_confirm(bash: Bash) -> None:
    script = 'confirm "Go?" {default} && echo yes || echo no'

    assert bash(script.format(default="Y"), stdin="\n").stdout.endswith("yes\n")
    assert bash(script.format(default="N"), stdin="\n").stdout.endswith("no\n")
    assert bash(script.format(default="N"), stdin="y\n").stdout.endswith("yes\n")
    assert bash(script.format(default="Y"), stdin="no\n").stdout.endswith("no\n")
    # end of the input
    assert bash(script.format(default="Y")).stdout.endswith("yes\n")
    assert bash("ASSUME_YES=1; " + script.format(default="N"), stdin="y\n").stdout == (
        "no\n"
    )


def test_step_success(bash: Bash, tmp_path: Path) -> None:
    log = tmp_path / "install.log"

    result = bash(f"LOG={log}; step 'Saying hello' echo hello; echo after")

    assert result.stdout.startswith("Saying hello:")
    assert "check!" in result.stdout
    assert result.stdout.endswith("after\n")
    assert log.read_text() == "hello\n"


def test_step_failure_shows_the_log(bash: Bash, tmp_path: Path) -> None:
    log = tmp_path / "install.log"

    result = bash(
        f"LOG={log}; step 'Failing' sh -c 'echo broken output; exit 3'; echo after"
    )

    assert result.returncode == 1
    assert "error!" in result.stdout
    assert "after" not in result.stdout
    assert "broken output" in result.stderr
    assert f"Failing failed, the full output is in {log}" in result.stderr


def test_render_unit(bash: Bash) -> None:
    unit = bash(
        f"render_unit {ROOT / 'misc/ePiframe.service.org'} pi /home/pi/ePiframe"
    ).stdout

    assert "\nUser=pi\n" in unit
    assert "\nExecStart=/home/pi/ePiframe/.venv/bin/epiframe service\n" in unit
    assert "\nWorkingDirectory=/home/pi/ePiframe\n" in unit
    assert "@" not in unit


@pytest.mark.parametrize(("hardware", "options"), [("1", ""), ("0", " --no-hardware")])
def test_render_the_update_unit(bash: Bash, hardware: str, options: str) -> None:
    unit = bash(
        f"HARDWARE={hardware}; render_unit {ROOT / 'misc/epiframe-update.service.org'}"
        ' pi /home/pi/ePiframe "$(updater_options)"'
    ).stdout

    assert (
        "\nExecStart=/bin/bash /home/pi/ePiframe/install.sh --update --yes"
        f" --path /home/pi/ePiframe --user pi{options}\n" in unit
    )
    assert "@" not in unit


@pytest.mark.parametrize(
    "unit",
    ["misc/epiframe-update.service.org", "packaging/deb/epiframe-update.service"],
)
def test_update_units(unit: str) -> None:
    lines = (ROOT / unit).read_text().splitlines()

    assert "Type=oneshot" in lines
    assert "User=" not in "\n".join(lines)  # root: it installs packages
    # root-owned /var/log: no link of the service user can be followed
    assert "StandardOutput=truncate:/var/log/epiframe-update.log" in lines
    assert "TimeoutStartSec=2h" in lines


def test_install_unit_with_the_updater(bash: Bash, tmp_path: Path) -> None:
    unit, updater = tmp_path / "ePiframe.service", tmp_path / "update.service"

    result = bash(
        f"UNIT_FILE={unit}; UPDATER_FILE={updater}; INSTALL_DIR={ROOT};"
        " EPI_USER=pi; HARDWARE=1; function systemctl { :; }; install_unit"
    )

    assert result.returncode == 0, result.stderr
    assert f"WorkingDirectory={ROOT}\n" in unit.read_text()
    assert f"--path {ROOT} --user pi\n" in updater.read_text()


@pytest.mark.parametrize(
    "unit", ["misc/ePiframe.service.org", "packaging/deb/ePiframe.service"]
)
def test_units_stop_with_a_stack(unit: str) -> None:
    lines = (ROOT / unit).read_text().splitlines()

    assert "TimeoutStopSec=30" in lines
    # a stop that hangs gets SIGABRT: faulthandler writes the stacks to the journal
    assert "TimeoutStopFailureMode=abort" in lines


def test_sudoers_rules_match_the_service_commands(bash: Bash) -> None:
    rules = bash(
        "function systemctl_path { echo /usr/bin/systemctl; };"
        " function fbi_path { echo /usr/bin/fbi; };"
        " function pkill_path { echo /usr/bin/pkill; };"
        " function nmcli_path { echo /usr/bin/nmcli; }; sudoers_rules pi"
    ).stdout

    lines = [line for line in rules.splitlines() if not line.startswith("#")]
    assert lines == [
        "pi ALL=(root) NOPASSWD: /usr/bin/systemctl reboot,"
        " /usr/bin/systemctl poweroff,"
        " /usr/bin/systemctl --no-block restart ePiframe.service",
        # no wildcards in the arguments (sudo-rs refuses them)
        "pi ALL=(root) NOPASSWD: /usr/bin/fbi, /usr/bin/pkill -KILL -x fbi",
        "pi ALL=(root) NOPASSWD: /usr/bin/nmcli radio wifi off,"
        " /usr/bin/nmcli radio wifi on",
        # only the start of the update unit: no arguments
        "pi ALL=(root) NOPASSWD: /usr/bin/systemctl --no-block start"
        " epiframe-update.service",
    ]


def test_sudoers_rules_follow_epiframe_core_system() -> None:
    # the exact argument lists epiframe.core.system runs with sudo -n
    assert system.SERVICE == "ePiframe.service"
    assert system.SYSTEMCTL == "systemctl"
    source = Path(system.__file__).read_text()
    for command in (
        '[SYSTEMCTL, "reboot"]',
        '[SYSTEMCTL, "poweroff"]',
        '[SYSTEMCTL, "--no-block", "restart", service]',
    ):
        assert command in source
    # and the HDMI viewer: fbi (the default fbi_bin_path), pkill -KILL -x fbi
    assert hdmi.SUDO_VIEWER == "fbi"
    assert '["pkill", "-KILL", "-x",' in Path(hdmi.__file__).read_text()
    # and the Wi-Fi restart of the network recovery
    assert core_wifi.WIFI_OFF == ["nmcli", "radio", "wifi", "off"]
    assert core_wifi.WIFI_ON == ["nmcli", "radio", "wifi", "on"]


def test_command_script_runs_epiframe_in_its_folder(bash: Bash, tmp_path: Path) -> None:
    frame = tmp_path / "frame"
    (frame / ".venv" / "bin").mkdir(parents=True)
    epiframe = frame / ".venv" / "bin" / "epiframe"
    epiframe.write_text('#!/bin/sh\necho "$(pwd) $EPIFRAME_CALLER_DIR $*"\n')
    epiframe.chmod(0o755)
    command = tmp_path / "epiframe"
    command.write_text(bash(f"command_script {getpass.getuser()} {frame}").stdout)
    command.chmod(0o755)

    result = subprocess.run(
        [str(command), "test", "--no-skip"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
        cwd=tmp_path,
    )

    # file arguments are resolved against the folder the command started in
    assert result.stdout == f"{frame} {tmp_path} test --no-skip\n"


def test_user_groups_only_existing(bash: Bash) -> None:
    script = (
        "USER_GROUPS=(root no-such-group-x); USER_PI_GROUPS=(root); HARDWARE={};"
        " user_groups"
    )

    assert bash(script.format(0)).stdout == "root\n"
    assert bash(script.format(1)).stdout == "root,root\n"


def test_check_new_install_dir(bash: Bash, tmp_path: Path, checkout: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    full = tmp_path / "full"
    full.mkdir()
    (full / "file").touch()

    assert (
        bash(f"INSTALL_DIR={tmp_path / 'new'}; check_new_install_dir").returncode == 0
    )
    assert bash(f"INSTALL_DIR={empty}; check_new_install_dir").returncode == 0
    assert (
        "use --update" in bash(f"INSTALL_DIR={checkout}; check_new_install_dir").stderr
    )
    assert "is not empty" in bash(f"INSTALL_DIR={full}; check_new_install_dir").stderr


def test_find_install_dir(bash: Bash, checkout: Path) -> None:
    script = (
        "function installed_service_dir {{ echo {service}; }}; INSTALL_DIR={path};"
        ' EPI_USER=; find_install_dir; echo "$INSTALL_DIR|$EPI_USER"'
    )

    from_service = bash(script.format(service=checkout, path=""))
    from_option = bash(script.format(service="", path=checkout))

    assert from_service.stdout == f"{checkout}|{getpass.getuser()}\n"
    assert from_option.stdout == from_service.stdout


def test_find_install_dir_refuses_1x(bash: Bash, tmp_path: Path) -> None:
    (tmp_path / "misc").mkdir()
    (tmp_path / "misc" / "constants.py").touch()

    result = bash(f"{NO_SERVICE} INSTALL_DIR={tmp_path}; find_install_dir")

    assert result.returncode == 1
    assert "is ePiframe 1.x" in result.stderr


def test_find_install_dir_without_installation(bash: Bash, tmp_path: Path) -> None:
    result = bash(f"{NO_SERVICE} INSTALL_DIR={tmp_path}; find_install_dir")

    assert result.returncode == 1
    assert f"There is no ePiframe installation in {tmp_path}" in result.stderr


def test_update_target(bash: Bash, checkout: Path) -> None:
    script = f"{AS_USER} INSTALL_DIR={checkout}; REF={{}}; update_target"

    assert bash(script.format("")).stdout == "v2.1.0\n"
    assert bash(script.format("v2.0.0")).stdout == "v2.0.0\n"
    git("-C", checkout, "checkout", "-q", "v2")
    assert bash(script.format("")).stdout == "v2\n"


@pytest.mark.parametrize(
    ("installed", "target"),
    [
        # a pre-release follows the pre-releases and the releases
        ("v2.0.0-alpha.3", "v2.2.0-beta.1"),
        ("v2.2.0-beta.1", "v2.2.0-beta.1"),
        # a release follows the releases only
        ("v2.0.0", "v2.1.0"),
        ("v2.1.0", "v2.1.0"),
    ],
)
def test_update_target_of_a_tag(
    bash: Bash, checkout: Path, installed: str, target: str
) -> None:
    git("-C", checkout, "checkout", "-q", installed)

    result = bash(f"{AS_USER} INSTALL_DIR={checkout}; REF=; update_target")

    assert result.stdout == f"{target}\n"


def test_update_target_without_v2_tags(bash: Bash, tmp_path: Path) -> None:
    repository = tmp_path / "frame"
    repository.mkdir()
    git("-C", repository, "init", "-q")
    git("-C", repository, "commit", "-q", "--allow-empty", "-m", "one")
    git("-C", repository, "tag", "v1.9.6")
    git("-C", repository, "checkout", "-q", "--detach")

    result = bash(f"{AS_USER} INSTALL_DIR={repository}; REF=; update_target")

    # empty: --update stops with "No ePiframe 2 release found"
    assert result.stdout.strip() == ""


def test_target_commit(bash: Bash, checkout: Path, origin: Path) -> None:
    script = f"{AS_USER} INSTALL_DIR={checkout}; target_commit {{}}"

    assert bash(script.format("v2")).stdout.strip() == git(
        "-C", origin, "rev-parse", "v2"
    )
    assert bash(script.format("v2.0.0")).stdout.strip() == git(
        "-C", origin, "rev-parse", "v2.0.0^{commit}"
    )
    assert bash(script.format("v9.9.9")).returncode != 0


def test_checkout_target_tag_and_branch(
    bash: Bash, checkout: Path, origin: Path
) -> None:
    script = f"{AS_USER} INSTALL_DIR={checkout}; checkout_target {{}}"

    assert bash(script.format("v2.1.0")).returncode == 0
    assert git("-C", checkout, "describe", "--tags") == "v2.1.0"

    assert bash(script.format("v2")).returncode == 0
    assert git("-C", checkout, "symbolic-ref", "--short", "HEAD") == "v2"
    # the branch moves on: --update fast-forwards it
    git("-C", origin, "checkout", "-q", "v2")
    (origin / "new").write_text("new")
    git("-C", origin, "add", "-A")
    git("-C", origin, "commit", "-qm", "new")
    git("-C", checkout, "fetch", "-q", "origin")
    assert bash(script.format("v2")).returncode == 0
    assert (checkout / "new").read_text() == "new"


def test_download_uv_retries_on_any_error(bash: Bash, tmp_path: Path) -> None:
    calls = tmp_path / "curl"

    result = bash(
        "function machine { echo aarch64; };"
        f' function curl {{ echo "$*" >> {calls}; return 22; }};'
        " download_uv"
    )

    assert result.returncode != 0
    # the first download fails: the checksum is not fetched
    (call,) = calls.read_text().splitlines()
    assert "--retry 3 --retry-delay 5 --retry-all-errors" in call
    assert call.endswith("/uv-aarch64-unknown-linux-gnu.tar.gz")


def test_check_clean_checkout(bash: Bash, checkout: Path) -> None:
    script = f"{AS_USER} INSTALL_DIR={checkout}; check_clean_checkout"
    (checkout / "config.cfg").write_text("untracked files are fine")

    assert bash(script).returncode == 0
    (checkout / "version").write_text("changed")
    result = bash(script)
    assert result.returncode == 1
    assert "M version" in result.stderr


def test_backup_and_restore_config(bash: Bash, checkout: Path) -> None:
    (checkout / "config.cfg").write_text("[x]\n")
    (checkout / "misc").mkdir()
    (checkout / "misc" / "users.db").write_text("users")

    backup = Path(
        bash(f"{AS_USER} INSTALL_DIR={checkout}; backup_files").stdout.strip()
    )

    assert backup.parent == checkout / "backup"
    assert sorted(path.name for path in backup.iterdir()) == [
        "commit",
        "config.cfg",
        "users.db",
    ]
    # the version to go back to
    assert (backup / "commit").read_text().strip() == git(
        "-C", checkout, "rev-parse", "v2.0.0^{commit}"
    )
    (checkout / "config.cfg").unlink()
    assert (
        bash(f"{AS_USER} INSTALL_DIR={checkout}; restore_config {backup}").returncode
        == 0
    )
    assert (checkout / "config.cfg").read_text() == "[x]\n"
    # an existing configuration is never replaced
    (checkout / "config.cfg").write_text("[new]\n")
    bash(f"{AS_USER} INSTALL_DIR={checkout}; restore_config {backup}")
    assert (checkout / "config.cfg").read_text() == "[new]\n"


STOPPED_HINT = "its service is stopped"
# update_code without root and systemd
UPDATE = "function stop_service { echo stopped; };"


@pytest.mark.parametrize("ref", ["v2.1.0", ""])
def test_update_failing_after_the_stop_shows_how_to_go_on(
    bash: Bash, checkout: Path, tmp_path: Path, ref: str
) -> None:
    result = bash(
        f"{AS_USER} {UPDATE} LOG={tmp_path / 'log'}; INSTALL_DIR={checkout};"
        f" REF={ref}; function checkout_target {{ return 1; }}; update_code"
    )

    assert result.returncode == 1
    assert "stopped\n" in result.stdout
    assert "Switching to v2.1.0 failed" in result.stderr
    assert STOPPED_HINT in result.stderr
    # the checkout stayed at v2.0.0: the hint names the target of the update
    assert (
        f"sudo {checkout}/install.sh --update --path {checkout} --branch v2.1.0\n"
        in result.stderr
    )
    assert f"{checkout}/backup/" in result.stderr
    assert "sudo systemctl start ePiframe.service" in result.stderr


@pytest.mark.parametrize(
    ("script", "returncode"),
    [
        # nothing to do, the service was not stopped
        ("REF=v2.0.0; update_code < /dev/null", 0),
        # a changed checkout stops the update before the service
        ("REF=v2.1.0; echo changed > version; update_code", 1),
    ],
)
def test_update_ending_before_the_stop_shows_no_hint(
    bash: Bash, checkout: Path, tmp_path: Path, script: str, returncode: int
) -> None:
    result = bash(
        f"{AS_USER} {UPDATE} LOG={tmp_path / 'log'}; INSTALL_DIR={checkout};"
        f" cd {checkout}; {script}"
    )

    assert result.returncode == returncode
    assert "stopped" not in result.stdout
    assert STOPPED_HINT not in result.stderr


def test_successful_update_code_keeps_the_hint_armed(
    bash: Bash, checkout: Path, tmp_path: Path
) -> None:
    # the service starts in --resume-update (after exec, which runs no EXIT trap)
    result = bash(
        f"{AS_USER} {UPDATE} LOG={tmp_path / 'log'}; INSTALL_DIR={checkout};"
        " REF=v2; update_code; trap -p EXIT; disarm_stopped_service_hint"
    )

    assert result.returncode == 0
    assert "stopped\n" in result.stdout
    assert "trap -- 'show_stopped_service_hint' EXIT" in result.stdout
    assert STOPPED_HINT not in result.stderr


# run_resume_update without root, apt and the installation steps
RESUME = (
    "function check_user { :; }; function check_install_dir { :; };"
    " function install_system_packages { :; }; function install_frame { :; };"
    " STABLE_SECONDS=0;"
)


@pytest.mark.parametrize(("start", "hint"), [("true", False), ("false", True)])
def test_resume_update_hint_until_the_service_starts(
    bash: Bash, checkout: Path, tmp_path: Path, start: str, hint: bool
) -> None:
    git("-C", checkout, "checkout", "-q", "v2")

    result = bash(
        f"{AS_USER} {RESUME} LOG={tmp_path / 'log'}; INSTALL_DIR={checkout};"
        f" function systemctl {{ {start}; }}; run_resume_update"
    )

    assert result.returncode == (1 if hint else 0)
    assert (STOPPED_HINT in result.stderr) is hint
    if hint:
        assert "Starting ePiframe.service failed" in result.stderr
        assert f"--path {checkout} --branch v2\n" in result.stderr


def test_resume_update_hint_after_a_failing_step(
    bash: Bash, checkout: Path, tmp_path: Path
) -> None:
    result = bash(
        f"{AS_USER} {RESUME} LOG={tmp_path / 'log'}; INSTALL_DIR={checkout};"
        " function install_frame { step 'Installing uv' false; }; run_resume_update"
    )

    assert result.returncode == 1
    assert "Installing uv failed" in result.stderr
    assert STOPPED_HINT in result.stderr


def test_current_ref(bash: Bash, checkout: Path) -> None:
    script = f"{AS_USER} INSTALL_DIR={checkout}; current_ref"

    assert bash(script).stdout == "v2.0.0\n"
    git("-C", checkout, "checkout", "-q", "v2")
    assert bash(script).stdout == "v2\n"
    git("-C", checkout, "checkout", "-q", "v2.0.0^")
    assert bash(script).stdout == "v2.0.0-alpha.3\n"
    (checkout / "x").write_text("x")
    git("-C", checkout, "add", "-A")
    git("-C", checkout, "commit", "-qm", "x")
    assert (
        bash(script).stdout
        == git("-C", checkout, "rev-parse", "--short", "HEAD") + "\n"
    )


def test_fetch_library(bash: Bash, tmp_path: Path) -> None:
    vendor = tmp_path / "vendor"
    (vendor / "python" / "lib" / "driver").mkdir(parents=True)
    (vendor / "python" / "lib" / "driver" / "epd.py").write_text("one")
    (vendor / "other.txt").write_text("not copied")
    git("-C", vendor, "init", "-q")
    git("-C", vendor, "add", "-A")
    git("-C", vendor, "commit", "-qm", "one")
    first = git("-C", vendor, "rev-parse", "HEAD")
    (vendor / "python" / "lib" / "driver" / "epd.py").write_text("two")
    git("-C", vendor, "commit", "-qam", "two")
    frame = tmp_path / "frame"
    frame.mkdir()
    script = (
        f"{AS_USER} INSTALL_DIR={frame};"
        f" fetch_library file://{vendor} {{}} python/lib/driver waveshare_epd"
    )

    assert bash(script.format(first)).returncode == 0
    assert (frame / "lib" / "waveshare_epd" / "epd.py").read_text() == "one"
    assert sorted(path.name for path in (frame / "lib").iterdir()) == [
        ".waveshare_epd.commit",
        "waveshare_epd",
    ]
    # the same commit again: nothing is downloaded
    assert (
        bash(script.format(first).replace("file://", "file:///missing")).returncode == 0
    )
    assert bash(script.format(git("-C", vendor, "rev-parse", "HEAD"))).returncode == 0
    assert (frame / "lib" / "waveshare_epd" / "epd.py").read_text() == "two"
    assert bash(script.format("0" * 40)).returncode != 0


def test_show_next_steps(bash: Bash) -> None:
    steps = bash("INSTALL_DIR=/home/pi/ePiframe; show_next_steps").stdout
    reboot = bash("INSTALL_DIR=/x; REBOOT_NEEDED=1; show_next_steps").stdout

    assert "1. Connect the display\n" in steps
    assert "Copy its config.cfg and misc/users.db into /home/pi/ePiframe" in steps
    assert "and reboot (SPI/I2C were enabled)" in reboot


def test_show_next_steps_of_the_web_setup(bash: Bash) -> None:
    host = 'function hostname { echo "10.0.0.5 fe80::1 "; };'
    steps = bash(f"{host} WEB_SETUP=1; show_next_steps").stdout
    reboot = bash(f"{host} WEB_SETUP=1; REBOOT_NEEDED=1; show_next_steps").stdout
    unknown = bash("function hostname { :; }; web_address").stdout

    assert "2. Open http://10.0.0.5/ in a browser" in steps
    assert "check-config" not in steps
    assert "2. After the reboot open http://10.0.0.5/" in reboot
    assert unknown == "http://<address of the frame>/\n"


@pytest.fixture
def frame_python(tmp_path: Path) -> Path:
    """An installation folder whose environment is this Python (it has segno)."""
    venv = tmp_path / "frame" / ".venv" / "bin"
    venv.mkdir(parents=True)
    # a script, not a link: a link outside the environment loses its packages
    python = venv / "python"
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    python.chmod(0o755)
    return tmp_path / "frame"


QR = 'function as_user { "$@"; }; function on_terminal { true; };'


def test_qr_code_on_a_terminal(bash: Bash, frame_python: Path) -> None:
    host = 'function hostname { echo "10.0.0.5"; };'

    steps = bash(
        f"{QR} {host} INSTALL_DIR={frame_python}; WEB_SETUP=1; show_next_steps"
    )

    lines = steps.stdout.splitlines()
    start = lines.index("2. Open http://10.0.0.5/ in a browser and set the frame up")
    code = lines[
        start + 1 : lines.index(
            "   The display shows the address and the code too, when it works already"
        )
    ]
    assert len(code) > 10  # the rows of the code
    assert all(set(row) <= set("█▀▄ ") for row in code)


@pytest.mark.parametrize(
    "setup",
    [
        "function on_terminal { false; };",  # a log or a pipe
        "function hostname { :; };",  # no address
        "INSTALL_DIR=/nowhere;",  # no environment
        'QR_SCRIPT="raise SystemExit(3)";',  # can't draw it
    ],
)
def test_no_qr_code(bash: Bash, frame_python: Path, setup: str) -> None:
    host = 'function hostname { echo "10.0.0.5"; };'

    steps = bash(
        f'{QR} {host} INSTALL_DIR={frame_python}; {setup} show_qr_code "$(web_address)"'
    )

    assert steps.returncode == 0
    assert steps.stdout == ""


def test_create_config(bash: Bash, checkout: Path) -> None:
    (checkout / "misc").mkdir()
    default = checkout / "src" / "epiframe" / "config" / "config.default"
    default.parent.mkdir(parents=True, exist_ok=True)
    default.write_text("use_web=0\n")
    script = f'{AS_USER} INSTALL_DIR={checkout}; create_config; echo "$? $NEW_CONFIG"'

    assert bash(script).stdout == "0 1\n"
    assert (checkout / "config.cfg").read_text() == "use_web=0\n"
    marker = checkout / "misc" / "setup.pending"
    assert marker.read_text() == ""
    # not for a frame that has its configuration
    marker.unlink()
    assert bash(script).stdout == "0 0\n"
    assert not marker.exists()


TERMINAL = "function has_terminal { :; };"


@pytest.mark.parametrize(
    ("setting", "answer", "on"),
    [
        (f"{TERMINAL} NEW_CONFIG=1;", "y", True),
        (f"{TERMINAL} NEW_CONFIG=1;", "", True),  # Enter
        (f"{TERMINAL} NEW_CONFIG=1;", "n", False),
        (f"{TERMINAL} NEW_CONFIG=1; ASSUME_YES=1;", "y", False),
        (f"{TERMINAL} NEW_CONFIG=0;", "y", False),
        ("NEW_CONFIG=1;", "y", False),  # the input is not a terminal
    ],
)
def test_offer_web_setup(
    bash: Bash, tmp_path: Path, setting: str, answer: str, on: bool
) -> None:
    config = tmp_path / "config.cfg"
    config.write_text("# use_web=1\nuse_web=0\nweb_port=80\n")
    config.chmod(0o600)

    result = bash(
        f'{setting} offer_web_setup {config} <<< "{answer}"; echo "$? $WEB_SETUP"'
    )

    assert result.stdout.splitlines()[-1] == f"0 {int(on)}"
    assert config.read_text() == f"# use_web=1\nuse_web={int(on)}\nweb_port=80\n"
    assert config.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    ("setting", "started"),
    [("WEB_SETUP=1;", True), ("WEB_SETUP=1; REBOOT_NEEDED=1;", False), ("", False)],
)
def test_start_web_setup(
    bash: Bash, tmp_path: Path, setting: str, started: bool
) -> None:
    calls = tmp_path / "calls"

    result = bash(
        f'function systemctl {{ echo "$*" >> {calls}; }};'
        f" LOG={tmp_path}/log; {setting} start_web_setup"
    )

    assert result.returncode == 0
    assert calls.exists() is started


def test_pinned_display_libraries_are_full_commits(bash: Bash) -> None:
    commits = bash('echo "$WAVESHARE_COMMIT $INKY_COMMIT"').stdout.split()

    assert [len(commit) for commit in commits] == [40, 40]


def test_parse_arguments_plugins(bash: Bash) -> None:
    assert bash('parse_arguments --plugins; echo "$ACTION"').stdout == "plugins\n"


def test_try_step_returns_the_result(bash: Bash, tmp_path: Path) -> None:
    log = tmp_path / "install.log"

    result = bash(
        f"LOG={log}; try_step 'Failing' false; echo \"rc=$?\";"
        " try_step 'Setting' eval 'VALUE=set'; echo \"$VALUE\""
    )

    assert result.returncode == 0
    assert "error!" in result.stdout
    assert "rc=1" in result.stdout
    # the command runs in this shell (enable_interface sets REBOOT_NEEDED)
    assert result.stdout.endswith("check!\nset\n")


@pytest.fixture
def frame(tmp_path: Path) -> Path:
    """An installation folder with two plugins, one of them with requirements."""
    folder = tmp_path / "frame"
    (folder / "plugins" / "weather_extra").mkdir(parents=True)
    (folder / "plugins" / "weather_extra" / "requirements.txt").write_text("six\n")
    (folder / "plugins" / "plain").mkdir()
    (folder / "plugins" / "README.md").write_text("plugins")
    return folder


def test_plugin_requirements(bash: Bash, frame: Path, tmp_path: Path) -> None:
    assert bash(f"INSTALL_DIR={frame}; plugin_requirements").stdout == (
        f"{frame}/plugins/weather_extra/requirements.txt\n"
    )
    assert bash(f"INSTALL_DIR={tmp_path / 'none'}; plugin_requirements").stdout == ""


@pytest.mark.parametrize(
    ("machine", "piwheels"),
    [("armv6l", True), ("armv7l", True), ("aarch64", False), ("x86_64", False)],
)
def test_plugin_index_options(bash: Bash, machine: str, piwheels: bool) -> None:
    options = bash(f"function machine {{ echo {machine}; }}; plugin_index_options")

    assert options.returncode == 0
    assert ("--extra-index-url https://www.piwheels.org/simple" in options.stdout) is (
        piwheels
    )


FAKE_UV = """#!/bin/sh
# records its arguments; export writes a constraint, pip shows it
echo "$*" >> "$CALLS"
for argument; do
    case $previous in
        --output-file)
            echo "pillow==13.0.0" > "$argument"
            echo "$argument" > "$CALLS.path"
            ;;
        --constraint) cat "$argument" >> "$CALLS" ;;
    esac
    previous=$argument
done
exit "${FAIL:-0}"
"""


@pytest.fixture
def fake_uv(tmp_path: Path) -> Path:
    uv = tmp_path / "uv"
    uv.write_text(FAKE_UV)
    uv.chmod(0o755)
    return uv


def test_install_plugin_packages(bash: Bash, frame: Path, fake_uv: Path) -> None:
    calls = frame / "calls"

    result = bash(
        f"{AS_USER} function machine {{ echo armv6l; }}; INSTALL_DIR={frame};"
        f" UV={fake_uv}; install_plugin_packages",
        env={"CALLS": str(calls)},
    )

    assert result.returncode == 0
    export, install, constraint = calls.read_text().splitlines()
    assert export.startswith(f"export --directory {frame} --frozen --no-dev")
    assert install.startswith(f"pip install --python {frame}/.venv/bin/python")
    assert "--extra-index-url https://www.piwheels.org/simple" in install
    assert install.endswith(
        f"--requirement {frame}/plugins/weather_extra/requirements.txt"
    )
    assert constraint == "pillow==13.0.0"


def test_install_plugin_packages_failure(
    bash: Bash, frame: Path, fake_uv: Path, tmp_path: Path
) -> None:
    result = bash(
        f"{AS_USER} function machine {{ echo x86_64; }}; INSTALL_DIR={frame};"
        f" UV={fake_uv}; install_plugin_packages",
        env={"CALLS": str(tmp_path / "calls"), "FAIL": "1"},
    )

    assert result.returncode == 1
    assert "--extra-index-url" not in (tmp_path / "calls").read_text()
    constraints = Path((tmp_path / "calls.path").read_text().strip())
    assert constraints.name.startswith("tmp")
    assert not constraints.exists()


def test_install_plugin_packages_without_requirements(
    bash: Bash, tmp_path: Path, fake_uv: Path
) -> None:
    result = bash(
        f"{AS_USER} INSTALL_DIR={tmp_path}; UV={fake_uv}; install_plugin_packages",
        env={"CALLS": str(tmp_path / "calls")},
    )

    assert result.returncode == 0
    assert not (tmp_path / "calls").exists()


def test_run_plugins_without_requirements(bash: Bash, checkout: Path) -> None:
    result = bash(f"{NO_SERVICE} INSTALL_DIR={checkout}; run_plugins")

    assert result.returncode == 0
    assert "No plugin has a requirements.txt" in result.stdout


def test_plugin_requirements_in_another_folder(bash: Bash, frame: Path) -> None:
    # the DEB package keeps the plugins in its data folder
    result = bash(
        f"INSTALL_DIR=/opt/epiframe; PLUGINS_DIR={frame}/plugins; plugin_requirements"
    )

    assert result.stdout == f"{frame}/plugins/weather_extra/requirements.txt\n"


def test_install_plugin_packages_with_extra_options(
    bash: Bash, frame: Path, fake_uv: Path
) -> None:
    calls = frame / "calls"

    result = bash(
        f"{AS_USER} function machine {{ echo aarch64; }}; INSTALL_DIR={frame};"
        f" PLUGIN_UV_OPTIONS=(--no-build); UV={fake_uv}; install_plugin_packages",
        env={"CALLS": str(calls)},
    )

    assert result.returncode == 0
    install = calls.read_text().splitlines()[1]
    assert install.endswith(
        f"--no-build --requirement {frame}/plugins/weather_extra/requirements.txt"
    )


# ------------------------------------------------------------ Wi-Fi power saving


@pytest.fixture
def wifi(tmp_path: Path) -> dict[str, Path]:
    """NetworkManager's folder, network interfaces (wlan0 has Wi-Fi) and a log of
    the nmcli / iw calls."""
    network = tmp_path / "net"
    (network / "wlan0" / "wireless").mkdir(parents=True)
    (network / "eth0").mkdir()
    (network / "lo").mkdir()
    manager = tmp_path / "NetworkManager"
    manager.mkdir()
    return {
        "network": network,
        "manager": manager,
        "file": manager / "conf.d" / "99-epiframe-wifi-powersave.conf",
        "calls": tmp_path / "calls",
        "log": tmp_path / "log",
    }


def wifi_script(wifi: dict[str, Path], script: str) -> str:
    return (
        f"NM_DIR={wifi['manager']}; WIFI_POWERSAVE_FILE={wifi['file']};"
        f" NET_CLASS_DIR={wifi['network']}; LOG={wifi['log']};"
        f' function nmcli {{ echo "nmcli $*" >> {wifi["calls"]}; }};'
        f' function iw {{ echo "iw $*" >> {wifi["calls"]}; }}; {script}'
    )


def wifi_calls(wifi: dict[str, Path]) -> list[str]:
    return wifi["calls"].read_text().splitlines() if wifi["calls"].exists() else []


def test_wifi_interfaces(bash: Bash, wifi: dict[str, Path], tmp_path: Path) -> None:
    (wifi["network"] / "wlan1" / "wireless").mkdir(parents=True)

    assert bash(wifi_script(wifi, "wifi_interfaces")).stdout == "wlan0\nwlan1\n"
    assert bash(f"NET_CLASS_DIR={tmp_path}/none; wifi_interfaces").stdout == ""


def test_disable_wifi_powersave(bash: Bash, wifi: dict[str, Path]) -> None:
    result = bash(wifi_script(wifi, "disable_wifi_powersave"))

    assert result.returncode == 0, result.stderr
    assert "Turning Wi-Fi power saving off" in result.stdout
    assert result.stdout.count("check!") == 2
    assert wifi["file"].read_text().endswith("[connection]\nwifi.powersave = 2\n")
    assert wifi["file"].stat().st_mode & 0o777 == 0o644
    # now, without reconnecting
    assert wifi_calls(wifi) == [
        "nmcli general reload conf",
        "iw dev wlan0 set power_save off",
    ]


def test_disable_wifi_powersave_keeps_an_existing_file(
    bash: Bash, wifi: dict[str, Path]
) -> None:
    wifi["file"].parent.mkdir()
    wifi["file"].write_text("[connection]\nwifi.powersave = 3\n")

    result = bash(wifi_script(wifi, "disable_wifi_powersave"))

    assert result.returncode == 0
    assert result.stdout == ""
    assert wifi["file"].read_text() == "[connection]\nwifi.powersave = 3\n"
    assert wifi_calls(wifi) == []


@pytest.mark.parametrize("setup", ["HARDWARE=0", "no NetworkManager", "no Wi-Fi"])
def test_disable_wifi_powersave_skipped(
    bash: Bash, wifi: dict[str, Path], setup: str
) -> None:
    script = "disable_wifi_powersave"
    if setup == "HARDWARE=0":
        script = f"HARDWARE=0; {script}"
    elif setup == "no NetworkManager":
        wifi["manager"].rmdir()
    else:
        (wifi["network"] / "wlan0" / "wireless").rmdir()

    result = bash(wifi_script(wifi, script))

    assert result.returncode == 0
    assert result.stdout == ""
    assert not wifi["file"].exists()
    assert wifi_calls(wifi) == []


def test_disable_wifi_powersave_failures_only_warn(
    bash: Bash, wifi: dict[str, Path]
) -> None:
    failing_iw = "function iw { return 1; }; function nmcli { return 1; };"

    result = bash(wifi_script(wifi, f"{failing_iw} disable_wifi_powersave"))

    assert result.returncode == 0
    assert wifi["file"].exists()
    assert "Wi-Fi power saving goes off after a reboot" in result.stderr
    # a file where the conf.d folder should be: nothing is written
    wifi["file"].unlink()
    wifi["file"].parent.rmdir()
    wifi["file"].parent.write_text("not a folder")
    result = bash(wifi_script(wifi, "disable_wifi_powersave"))
    assert result.returncode == 0
    assert "Wi-Fi power saving stays on" in result.stderr
    assert wifi_calls(wifi) == []


def test_install_frame_turns_wifi_powersave_off(bash: Bash) -> None:
    steps = (
        "install_uv",
        "install_python_environment",
        "install_display_libraries",
        "enable_interfaces",
        "disable_wifi_powersave",
        "enable_hardware_watchdog",
        "install_service",
    )
    record = "".join(f"function {name} {{ echo {name}; }};" for name in steps)

    assert bash(f"{record} install_frame").stdout.split() == list(steps)


def test_uninstall_removes_the_system_settings(
    bash: Bash, wifi: dict[str, Path], tmp_path: Path
) -> None:
    wifi["file"].parent.mkdir()
    wifi["file"].write_text("[connection]\nwifi.powersave = 2\n")
    others = [
        tmp_path / name
        for name in ("unit", "sudoers", "command", "watchdog", "updater")
    ]
    for path in others:
        path.write_text("x")

    result = bash(
        wifi_script(
            wifi,
            f"UNIT_FILE={others[0]}; SUDOERS_FILE={others[1]};"
            f" COMMAND_FILE={others[2]}; WATCHDOG_FILE={others[3]}; INSTALL_DIR=/x;"
            f" UPDATER_FILE={others[4]};"
            " function service_enabled { false; }; function systemctl { :; };"
            " run_uninstall",
        )
    )

    assert result.returncode == 0, result.stderr
    assert not wifi["file"].exists()
    assert not any(path.exists() for path in others)
    assert "the Wi-Fi power saving and hardware watchdog settings were removed" in (
        result.stdout
    )


# ------------------------------------------------------------- hardware watchdog


@pytest.fixture
def watchdog(tmp_path: Path) -> dict[str, Path]:
    """systemd's runtime folder, a watchdog device and the file to write."""
    run = tmp_path / "run" / "systemd" / "system"
    run.mkdir(parents=True)
    device = tmp_path / "watchdog"
    device.write_text("")
    return {
        "run": run,
        "device": device,
        "file": tmp_path / "system.conf.d" / "99-epiframe-watchdog.conf",
        "calls": tmp_path / "calls",
        "log": tmp_path / "log",
    }


def watchdog_script(watchdog: dict[str, Path], script: str, runtime: str = "0") -> str:
    return (
        f"SYSTEMD_RUN_DIR={watchdog['run']}; WATCHDOG_DEVICE={watchdog['device']};"
        f" WATCHDOG_FILE={watchdog['file']}; LOG={watchdog['log']};"
        f' function systemctl {{ echo "systemctl $*" >> {watchdog["calls"]};'
        f" [[ $1 != show ]] || echo {runtime}; }}; {script}"
    )


def watchdog_calls(watchdog: dict[str, Path]) -> list[str]:
    path = watchdog["calls"]
    return path.read_text().splitlines() if path.exists() else []


def test_enable_hardware_watchdog(bash: Bash, watchdog: dict[str, Path]) -> None:
    result = bash(watchdog_script(watchdog, "enable_hardware_watchdog"))

    assert result.returncode == 0, result.stderr
    assert "Turning the hardware watchdog on" in result.stdout
    assert result.stdout.count("check!") == 2
    assert (
        watchdog["file"]
        .read_text()
        .endswith("[Manager]\nRuntimeWatchdogSec=15\nRebootWatchdogSec=10min\n")
    )
    assert watchdog["file"].stat().st_mode & 0o777 == 0o644
    # systemd reads system.conf.d again
    assert watchdog_calls(watchdog) == [
        "systemctl show -P RuntimeWatchdogUSec",
        "systemctl daemon-reexec",
    ]


@pytest.mark.parametrize("setup", ["HARDWARE=0", "no systemd", "no watchdog"])
def test_enable_hardware_watchdog_skipped(
    bash: Bash, watchdog: dict[str, Path], setup: str
) -> None:
    if setup == "no systemd":
        watchdog["run"].rmdir()
    elif setup == "no watchdog":
        watchdog["device"].unlink()
    hardware = "0" if setup == "HARDWARE=0" else "1"
    script = f"HARDWARE={hardware}; enable_hardware_watchdog"

    result = bash(watchdog_script(watchdog, script))

    assert result.returncode == 0
    assert result.stdout == ""  # nothing to say where it doesn't apply
    assert not watchdog["file"].exists()
    assert watchdog_calls(watchdog) == []


def test_enable_hardware_watchdog_set_up_by_the_user(
    bash: Bash, watchdog: dict[str, Path]
) -> None:
    script = "HARDWARE=1; enable_hardware_watchdog"

    result = bash(watchdog_script(watchdog, script, "1min"))

    assert result.returncode == 0
    assert "Turning the hardware watchdog on" in result.stdout
    assert "On already (1min, set up before ePiframe): left as it is" in result.stdout
    assert "check!" not in result.stdout
    assert not watchdog["file"].exists()
    assert "systemctl daemon-reexec" not in watchdog_calls(watchdog)


def test_enable_hardware_watchdog_keeps_an_existing_file(
    bash: Bash, watchdog: dict[str, Path]
) -> None:
    watchdog["file"].parent.mkdir()
    watchdog["file"].write_text("# RuntimeWatchdogSec=15\n")

    result = bash(watchdog_script(watchdog, "enable_hardware_watchdog"))

    assert result.returncode == 0
    assert f"Kept {watchdog['file']} (the installer never replaces it)" in (
        result.stdout
    )
    assert "check!" not in result.stdout
    assert watchdog["file"].read_text() == "# RuntimeWatchdogSec=15\n"
    assert watchdog_calls(watchdog) == []


def test_enable_hardware_watchdog_failures_only_warn(
    bash: Bash, watchdog: dict[str, Path]
) -> None:
    failing = "function systemctl { [[ $1 == show ]] && echo 0 || return 1; };"

    result = bash(watchdog_script(watchdog, f"{failing} enable_hardware_watchdog"))

    assert result.returncode == 0
    assert watchdog["file"].exists()
    assert "The hardware watchdog goes on after a reboot" in result.stderr
    watchdog["file"].unlink()
    watchdog["file"].parent.rmdir()
    watchdog["file"].parent.write_text("not a folder")
    result = bash(watchdog_script(watchdog, "enable_hardware_watchdog"))
    assert result.returncode == 0
    assert "the hardware watchdog stays off" in result.stderr


@pytest.mark.parametrize(
    ("value", "enabled"), [("0", False), ("15s", True), ("", False)]
)
def test_runtime_watchdog_enabled(bash: Bash, value: str, enabled: bool) -> None:
    result = bash(f"function systemctl {{ echo '{value}'; }}; runtime_watchdog_enabled")

    assert (result.returncode == 0) is enabled
    assert bash("function systemctl { return 1; }; runtime_watchdog_enabled").returncode


# -------------------------------------------------------------- going back


@pytest.fixture
def frame_dirs(tmp_path: Path) -> dict[str, Path]:
    """The folders of a frame with its files (the 1.x layout of install.sh)."""
    folders = {
        name: tmp_path / "frame" / name
        for name in ("config", "data", "work", "plugins")
    }
    files = {
        "config/config.cfg": "settings",
        "config/notes.txt": "not saved",
        "data/users.db": "users",
        "data/users.db-wal": "journal",
        "data/schedule.json": "{}",
        "data/secret.key": "key",
        "data/display.lock": "not saved",
        "work/photos.db": "photos",
        "work/photo.bmp": "not saved",
        "plugins/tiles.cfg": "tiles",
        "plugins/calendar/config.cfg": "calendar",
        "plugins/calendar/calendar.py": "not saved",
    }
    for name, text in files.items():
        path = tmp_path / "frame" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return folders


def frame_folders(frame_dirs: dict[str, Path]) -> str:
    return " ".join(
        str(frame_dirs[name]) for name in ("config", "data", "work", "plugins")
    )


def test_frame_files(bash: Bash, frame_dirs: dict[str, Path], tmp_path: Path) -> None:
    result = bash(f"frame_files {frame_folders(frame_dirs)} {tmp_path}/missing")

    base = f"{tmp_path}/frame/"
    assert result.stdout.replace(base, "").splitlines() == [
        "config/config.cfg",
        "data/schedule.json",
        "data/secret.key",
        "data/users.db",
        "data/users.db-wal",
        "plugins/calendar/config.cfg",
        "plugins/tiles.cfg",
        "work/photos.db",
    ]


def test_saved_files_come_back(
    bash: Bash, frame_dirs: dict[str, Path], tmp_path: Path
) -> None:
    archive = tmp_path / "frame.tar"
    assert (
        bash(f"save_frame_files {archive} {frame_folders(frame_dirs)}").returncode == 0
    )
    assert oct(archive.stat().st_mode & 0o777) == "0o600"
    # the new version changed them
    (frame_dirs["data"] / "users.db").write_text("migrated")
    (frame_dirs["data"] / "users.db-wal").unlink()
    (frame_dirs["work"] / "photos.db").write_text("migrated")
    (frame_dirs["work"] / "photos.db-wal").write_text("new journal")
    (frame_dirs["work"] / "photos.db-shm").write_text("new index")
    (frame_dirs["config"] / "config.cfg").write_text("new entries")

    assert bash(f"restore_frame_files {archive}").returncode == 0

    assert (frame_dirs["data"] / "users.db").read_text() == "users"
    assert (frame_dirs["data"] / "users.db-wal").read_text() == "journal"
    assert (frame_dirs["work"] / "photos.db").read_text() == "photos"
    assert not (frame_dirs["work"] / "photos.db-wal").exists()
    assert not (frame_dirs["work"] / "photos.db-shm").exists()
    assert (frame_dirs["config"] / "config.cfg").read_text() == "settings"


@pytest.mark.parametrize(
    ("active", "restarts", "kept"),
    [("true", "0 0", True), ("false", "0 0", False), ("true", "0 1", False)],
)
def test_service_keeps_running(
    bash: Bash, tmp_path: Path, active: str, restarts: str, kept: bool
) -> None:
    (tmp_path / "restarts").write_text(restarts.replace(" ", "\n") + "\n")
    systemctl = (
        "function systemctl { case $1 in"
        f" show) head -n 1 {tmp_path}/restarts; sed -i 1d {tmp_path}/restarts ;;"
        f" is-active) {active} ;; esac; }};"
    )

    result = bash(f"{systemctl} STABLE_SECONDS=0; service_keeps_running")

    assert (result.returncode == 0) is kept


def test_previous_commit(bash: Bash, checkout: Path, tmp_path: Path) -> None:
    script = f"{AS_USER} INSTALL_DIR={checkout}; previous_commit {tmp_path}/backup"
    before = git("-C", checkout, "rev-parse", "HEAD")
    (tmp_path / "backup").mkdir()
    git("-C", checkout, "checkout", "-q", "v2.1.0")
    # an older installer saved no commit: the last place of the checkout
    assert bash(script).stdout == f"{before}\n"
    (tmp_path / "backup" / "commit").write_text(f"{before}\n")
    assert bash(script).stdout == f"{before}\n"
    (tmp_path / "backup" / "commit").write_text(
        git("-C", checkout, "rev-parse", "HEAD")
    )
    assert bash(script).stdout == ""  # the same version: nothing to go back to


def test_last_backup(bash: Bash, checkout: Path) -> None:
    script = f"{AS_USER} INSTALL_DIR={checkout}; last_backup"

    first = Path(bash(script).stdout.strip())  # none: a new one
    assert first.parent == checkout / "backup"
    assert (first / "commit").is_file()
    (checkout / "backup" / "20000101-000000").mkdir()
    (checkout / "backup" / "99990101-000000").mkdir()
    assert bash(script).stdout == f"{checkout}/backup/99990101-000000\n"


ROLLBACK = (
    'function stop_service { echo "stopped"; };'
    " function journalctl { echo journal; };"
    ' function exec { echo "exec $* $EPIFRAME_ROLLBACK"; };'
)


def updated_checkout(checkout: Path) -> Path:
    """The checkout after update_code: v2.0.0 -> v2.1.0, its backup made."""
    (checkout / "misc").mkdir()
    (checkout / "misc" / "users.db").write_text("users")
    (checkout / "config.cfg").write_text("settings")
    backup = checkout / "backup" / "20260101-000000"
    backup.mkdir(parents=True)
    (backup / "commit").write_text(git("-C", checkout, "rev-parse", "HEAD"))
    git("-C", checkout, "checkout", "-q", "v2.1.0")
    return backup


def test_failed_update_goes_back(bash: Bash, checkout: Path, tmp_path: Path) -> None:
    backup = updated_checkout(checkout)
    failing = (
        "function install_frame {"
        f" echo migrated > {checkout}/misc/users.db; step 'Installing uv' false; }};"
    )

    result = bash(
        f"{AS_USER} {RESUME} {ROLLBACK} {failing} LOG={tmp_path / 'log'};"
        f" INSTALL_DIR={checkout}; HARDWARE=0; run_resume_update"
    )

    assert result.returncode == 0, result.stderr
    assert "ePiframe v2.1.0 doesn't work, going back" in result.stderr
    assert git("-C", checkout, "describe", "--tags") == "v2.0.0"
    assert (checkout / "misc" / "users.db").read_text() == "users"
    assert (backup / "update.log").read_text().endswith("journal\n")
    assert json.loads((checkout / "misc" / "update-failed.json").read_text()) == {
        "failed": "v2.1.0",
        "version": "v2.0.0",
        "log": f"{backup}/update.log",
    }
    # the installer of v2.0.0 finishes, without going back again
    user = getpass.getuser()
    assert result.stdout.strip().endswith(
        f"exec /bin/bash {checkout}/install.sh --resume-update --path {checkout}"
        f" --user {user} --no-hardware done"
    )


def test_no_going_back_twice(bash: Bash, checkout: Path, tmp_path: Path) -> None:
    updated_checkout(checkout)

    result = bash(
        f"{AS_USER} {RESUME} {ROLLBACK} LOG={tmp_path / 'log'}; INSTALL_DIR={checkout};"
        " function install_frame { false; }; run_resume_update",
        env={"EPIFRAME_ROLLBACK": "done"},
    )

    assert result.returncode == 1
    assert STOPPED_HINT in result.stderr
    assert git("-C", checkout, "describe", "--tags") == "v2.1.0"


def test_successful_update_keeps_the_new_version(
    bash: Bash, checkout: Path, tmp_path: Path
) -> None:
    backup = updated_checkout(checkout)

    result = bash(
        f"{AS_USER} {RESUME} {ROLLBACK} LOG={tmp_path / 'log'}; INSTALL_DIR={checkout};"
        " function systemctl { :; }; run_resume_update"
    )

    assert result.returncode == 0, result.stderr
    assert "ePiframe was updated to v2.1.0" in result.stdout
    assert (backup / "frame.tar").is_file()  # saved before the new version ran
    assert not (checkout / "misc" / "update-failed.json").exists()


# --------------------------------------------------------------- DEB package


@pytest.fixture
def package(tmp_path: Path) -> str:
    """The package update with its system commands replaced; calls go to calls."""
    log = tmp_path / "calls"
    for name in ("etc", "data/plugins", "backups"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "etc" / "config.cfg").write_text("settings")
    (tmp_path / "data" / "users.db").write_text("users")
    return (
        f"{AS_USER} LOG={tmp_path}/log; ASSUME_YES=1;"
        f" PACKAGE_CONFIG_DIR={tmp_path}/etc; PACKAGE_DATA_DIR={tmp_path}/data;"
        f" PACKAGE_CACHE_DIR={tmp_path}/cache; PACKAGE_BACKUP_DIR={tmp_path}/backups;"
        " STABLE_SECONDS=0; function check_os { :; };"
        " function dpkg { echo armhf; };"
        " function installed_package_version { echo 2.5.0; };"
        f' function stop_service {{ echo "stop" >> {log}; }};'
        f' function systemctl {{ echo "systemctl $1" >> {log}; }};'
        " function journalctl { echo journal; };"
        f" function package_backup {{ mkdir -p {tmp_path}/backups/1;"
        f" echo {tmp_path}/backups/1; }};"
        f' function prune {{ echo "prune $*" >> {log}; }};'
        " function fetch_package { case $* in"
        f" *--version*) echo 2.5.0 {tmp_path}/cache/old.deb ;;"
        f" *) echo 2.6.0 {tmp_path}/cache/new.deb ;; esac; }};"
    )


def package_calls(tmp_path: Path) -> list[str]:
    return (tmp_path / "calls").read_text().splitlines()


def test_package_update(bash: Bash, package: str, tmp_path: Path) -> None:
    result = bash(
        f"{package} function install_package"
        f' {{ echo "install $1" >> {tmp_path}/calls; }}; run_package_update'
    )

    assert result.returncode == 0, result.stderr
    assert "ePiframe was updated to 2.6.0" in result.stdout
    assert package_calls(tmp_path) == [
        "stop",
        f"install {tmp_path}/cache/new.deb",
        "systemctl start",
        "systemctl show",
        "systemctl is-active",
        "systemctl show",
        f"prune 2 {tmp_path}/cache epiframe_*.deb",
        f"prune 3 {tmp_path}/backups *",
    ]
    assert (tmp_path / "backups" / "1" / "frame.tar").is_file()


def test_failed_package_update_goes_back(
    bash: Bash, package: str, tmp_path: Path
) -> None:
    install = (
        "function install_package {"
        f' echo "install $1" >> {tmp_path}/calls;'
        f" echo migrated > {tmp_path}/data/users.db; [[ $1 == *old.deb ]]; }};"
    )

    result = bash(f"{package} {install} run_package_update")

    assert result.returncode == 1
    assert "ePiframe 2.6.0 doesn't work, going back to 2.5.0" in result.stderr
    assert "The update to 2.6.0 failed, ePiframe 2.5.0 runs again" in result.stderr
    assert STOPPED_HINT not in result.stderr
    assert package_calls(tmp_path) == [
        "stop",
        f"install {tmp_path}/cache/new.deb",
        "stop",
        f"install {tmp_path}/cache/old.deb",
        "systemctl start",
    ]
    assert (tmp_path / "data" / "users.db").read_text() == "users"
    failed = json.loads((tmp_path / "data" / "update-failed.json").read_text())
    assert failed["failed"] == "2.6.0"
    assert failed["version"] == "2.5.0"


def test_package_update_without_the_old_package(
    bash: Bash, package: str, tmp_path: Path
) -> None:
    result = bash(
        f"{package} function fetch_package {{ [[ $* != *--version* ]]"
        f" && echo 2.6.0 {tmp_path}/new.deb; }};"
        " function install_package { false; }; run_package_update"
    )

    assert result.returncode == 1
    assert "a failed update can't go back" in result.stderr
    assert "sudo /opt/epiframe/install.sh --update" in result.stderr
    assert STOPPED_HINT in result.stderr


@pytest.mark.parametrize(
    ("fetch", "returncode", "message"),
    [
        ("echo 2.5.0 /x.deb", 0, "ePiframe is up to date (2.5.0)"),
        ("false", 1, "No checked package of the new version"),
    ],
)
def test_package_update_stops_early(
    bash: Bash, package: str, fetch: str, returncode: int, message: str
) -> None:
    result = bash(
        f"{package} ASSUME_YES=0; function fetch_package {{ {fetch}; }};"
        " run_package_update < /dev/null"
    )

    assert result.returncode == returncode
    assert message in result.stdout + result.stderr
    assert STOPPED_HINT not in result.stderr


@pytest.mark.parametrize(
    ("ref", "version", "option"),
    [("v2.6.0", "2.5.0", "--tag v2.6.0"), ("", "2.6.0~a1", "--pre"), ("", "2.5.0", "")],
)
def test_new_package(bash: Bash, ref: str, version: str, option: str) -> None:
    result = bash(
        f"REF={ref}; function installed_package_version {{ echo {version}; }};"
        ' function fetch_package { echo "$*"; }; new_package armhf'
    )

    assert result.stdout == f"armhf {option}".rstrip() + "\n"


def test_fetch_package_uses_the_system_python(bash: Bash, tmp_path: Path) -> None:
    result = bash(f"SYSTEM_PYTHON=echo; LOG={tmp_path}/log; fetch_package armhf --pre")

    assert result.stdout == (
        "/opt/epiframe/scripts/fetch_release.py /var/cache/epiframe/packages armhf"
        " --pre\n"
    )


def test_is_package_installation(bash: Bash, tmp_path: Path) -> None:
    script = (
        f"PACKAGE_CODE_DIR={tmp_path}; function package_installed {{ true; }};"
        " INSTALL_DIR=@; is_package_installation"
    )

    assert bash(script.replace("@", "")).returncode == 0
    assert bash(script.replace("@", "/home/pi/ePiframe")).returncode == 1  # --path
    (tmp_path / ".git").mkdir()
    assert bash(script.replace("@", "")).returncode == 1  # a checkout in /opt


def test_package_installed(bash: Bash) -> None:
    script = "function dpkg-query { echo @; }; package_installed epiframe"

    assert bash(script.replace("@", "installed")).returncode == 0
    assert bash(script.replace("@", "config-files")).returncode == 1


def test_prune(bash: Bash, tmp_path: Path) -> None:
    for number in range(4):
        path = tmp_path / f"epiframe_2.{number}.0_armhf.deb"
        path.write_text("x")
        os.utime(path, (1000 + number, 1000 + number))
    (tmp_path / "other").write_text("x")

    assert bash(f"prune 2 {tmp_path} 'epiframe_*.deb'").returncode == 0

    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "epiframe_2.2.0_armhf.deb",
        "epiframe_2.3.0_armhf.deb",
        "other",
    ]


def test_package_backup(bash: Bash, tmp_path: Path) -> None:
    folder = Path(bash(f"PACKAGE_BACKUP_DIR={tmp_path}; package_backup").stdout.strip())

    assert folder.parent == tmp_path
    assert oct(folder.stat().st_mode & 0o777) == "0o700"


def test_install_package_allows_going_back(bash: Bash) -> None:
    result = bash('function apt_get { echo "$*"; }; install_package /x.deb')

    assert result.stdout == "install -y -q --allow-downgrades /x.deb\n"
