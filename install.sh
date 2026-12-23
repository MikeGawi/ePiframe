#!/bin/bash
# ePiframe installer for Raspberry Pi OS Bookworm / Trixie (and other Debian based
# systems with --no-hardware).
#
#   sudo ./install.sh [--path DIR] [--branch REF] ...   install
#   sudo ./install.sh --update [--path DIR]             update to the latest release
#   sudo /opt/epiframe/install.sh --update              the same for the DEB package
#   sudo ./install.sh --uninstall                       remove the service
#
# The code is a git checkout (latest v2 release tag, or --branch), the Python
# environment is a uv venv (.venv in the checkout, system Python, uv.lock) and the
# service runs as the user who installed ePiframe. See ./install.sh --help.
#
# The script can be sourced (tests call its functions); it only runs main when executed.

set -o nounset -o pipefail

REPO_URL="https://github.com/MikeGawi/ePiframe.git"
SERVICE="ePiframe.service"
UNIT_FILE="/etc/systemd/system/$SERVICE"
UNIT_TEMPLATE="misc/ePiframe.service.org"
# the update the frame starts itself (WebUI, bot, Home Assistant, REST API)
UPDATER="epiframe-update.service"
UPDATER_FILE="/etc/systemd/system/$UPDATER"
UPDATER_TEMPLATE="misc/epiframe-update.service.org"
SUDOERS_FILE="/etc/sudoers.d/epiframe"
COMMAND_FILE="/usr/local/bin/epiframe"
# NetworkManager (Raspberry Pi OS Bookworm and newer) and the network interfaces
NM_DIR="/etc/NetworkManager"
WIFI_POWERSAVE_FILE="$NM_DIR/conf.d/99-epiframe-wifi-powersave.conf"
NET_CLASS_DIR="/sys/class/net"
# the hardware watchdog: systemd resets it, the Raspberry Pi restarts when the
# system hangs; the Raspberry Pi's watchdog allows 15 seconds at most
SYSTEMD_RUN_DIR="/run/systemd/system"
WATCHDOG_DEVICE="/dev/watchdog"
WATCHDOG_FILE="/etc/systemd/system.conf.d/99-epiframe-watchdog.conf"
WATCHDOG_SECONDS=15
BIN_DIR="/usr/local/bin"
SYSTEM_PYTHON="/usr/bin/python3"
DEFAULT_CONFIG="src/epiframe/config/config.default"

# a failed update goes back to the version before it: the service must start and
# keep running this long (seconds); the service tells about it at its next start
STABLE_SECONDS=90
FAILED_UPDATE_FILE="update-failed.json"
# set to done for the installer of the version the frame went back to: it doesn't
# go back again
ROLLBACK_ENV="EPIFRAME_ROLLBACK"
# the DEB package: its code, the checked packages (the installed one is kept for
# going back) and the saved settings and databases
DEB_PACKAGE="epiframe"
PACKAGE_CODE_DIR="/opt/epiframe"
PACKAGE_USER="epiframe"
PACKAGE_CONFIG_DIR="/etc/epiframe"
PACKAGE_DATA_DIR="/var/lib/epiframe"
PACKAGE_CACHE_DIR="/var/cache/epiframe/packages"
PACKAGE_BACKUP_DIR="/var/backups/epiframe"
BACKUPS_KEPT=3

# uv (Python package and project manager) release used when no recent uv is installed
UV_VERSION="0.11.19"
UV_RELEASES="https://github.com/astral-sh/uv/releases/download"
# downloads from GitHub are tried again on any error: its release CDN sometimes
# answers with odd HTTP codes (e.g. 618) for a few minutes, which --retry alone
# doesn't retry (curl >= 7.71: Bookworm has 7.88)
CURL_RETRY=(--retry 3 --retry-delay 5 --retry-all-errors)
PIWHEELS_INDEX="https://www.piwheels.org/simple"

# vendor display libraries, pinned to the versions ePiframe was checked against
WAVESHARE_REPO="https://github.com/waveshareteam/e-Paper.git"
WAVESHARE_COMMIT="d28b3c4cfc78eef1c6cd6e6e3013654e449d2864"
WAVESHARE_PATH="RaspberryPi_JetsonNano/python/lib/waveshare_epd"
INKY_REPO="https://github.com/pimoroni/inky.git"
# v2.7.1
INKY_COMMIT="43b3dfc0de2597dde01d22bc13f58bddb079bb9c"
INKY_PATH="inky"

# system packages: tools used by ePiframe, then the Raspberry Pi only ones (lgpio
# library of the piwheels lgpio wheel) and the build tools for the packages without
# 64-bit ARM wheels (spidev, lgpio on Python 3.13)
APT_PACKAGES=(git ca-certificates curl imagemagick webp dcraw fbi python3)
APT_PI_PACKAGES=(liblgpio1)
APT_BUILD_PACKAGES=(gcc python3-dev swig liblgpio-dev)
# installing the packages is tried again after a failed download (a mirror that
# refuses connections for a while): attempts and seconds between them
APT_ATTEMPTS=3
APT_PAUSE=30
APT_HINT="A package mirror may not answer (\"Failed to fetch\"): run the installer again
later, or let apt use IPv4 only (no IPv6 route):
  echo 'Acquire::ForceIPv4 \"true\";' | sudo tee /etc/apt/apt.conf.d/99force-ipv4
or choose another mirror in /etc/apt/sources.list (then sudo apt update)"
# HDMI (fbi, vcgencmd) and the e-Paper interfaces (SPI, GPIO, I2C for the Inky EEPROM)
USER_GROUPS=(video tty)
USER_PI_GROUPS=(spi gpio i2c)
# Python modules checked after the installation
PYTHON_MODULES=(epiframe.cli numpy PIL.Image cryptography.hazmat.primitives.hashes)
PYTHON_PI_MODULES=(spidev gpiozero lgpio smbus2 gpiod)

ACTION="install"
INSTALL_DIR=""
EPI_USER=""
REF=""
ASSUME_YES=0
NEW_CONFIG=0
WEB_SETUP=0
HARDWARE=1
REBOOT_NEEDED=0
LOG="/dev/null"
UV=""
# the plugins folder (default: plugins in the installation folder) and extra options
# of the plugin packages' uv pip install (the DEB package sets both)
PLUGINS_DIR=""
PLUGIN_UV_OPTIONS=()

if [[ -t 1 ]]; then
	BOLD=$'\033[1;37m'
	DIM=$'\033[0;37m'
	GREEN=$'\033[1;32m'
	RED=$'\033[0;31m'
	RESET=$'\033[0m'
else
	BOLD="" DIM="" GREEN="" RED="" RESET=""
fi

function show_logo {
	[[ -t 1 ]] || return 0
	# the backticks are part of the picture
	# shellcheck disable=SC2016
	echo -e '
\033[0;37m MMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMM
\033[0;37m M\033[1;30mMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMM\033[0;30mM
\033[0;37m M\033[1;30mM\033[0;30mN^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\033[0;37mN\033[1;30mM\033[0;30mM
\033[0;37m M\033[1;30mM\033[0;30mN                                  \033[0;37mN\033[1;30mM\033[0;30mM
\033[0;37m M\033[1;30mM\033[0;30mN               \033[0;37m`MMMMMMMMMMMMMMm\033[1;30m   \033[0;37mN\033[1;30mM\033[0;30mM
\033[0;37m M\033[1;30mM\033[0;30mN     \033[0;37m.+yhhy+.   \033[0;37m.-M\033[1;30mM\033[0;30ms`````hMN..   \033[0;37mN\033[1;30mM\033[0;30mM
\033[0;37m M\033[1;30mM\033[0;30mN   \033[0;37m.h\033[1;30mMMmyshNM\033[0;30mh.  \033[0;37m`M\033[1;30mM\033[0;30mo     \033[0;37mh\033[1;30mM\033[0;30mN     \033[0;37mN\033[1;30mM\033[0;30mM
\033[0;37m M\033[1;30mM\033[0;30mN  \033[0;37m`m\033[1;30mMM\033[0;30my\033[0;30m````\033[1;30m.m\033[0;30mMm` \033[0;37m`M\033[1;30mM\033[0;30mo     \033[0;37mh\033[1;30mM\033[0;30mN     \033[0;37mN\033[1;30mM\033[0;30mM
\033[0;37m M\033[1;30mM\033[0;30mN  \033[0;37m:M\033[1;30mMMM\033[0;37mMMMM\033[1;30mMM\033[0;30mMM: \033[0;37m`M\033[1;30mM\033[0;30mo     \033[0;37mh\033[1;30mM\033[0;30mN     \033[0;37mN\033[1;30mM\033[0;30mM
\033[0;37m M\033[1;30mM\033[0;30mN  \033[0;37m`N\033[1;30mMM\033[0;30md:         \033[0;37m`M\033[1;30mM\033[0;30mo     \033[0;37mh\033[1;30mM\033[0;30mN     \033[0;37mN\033[1;30mM\033[0;30mM
\033[0;37m M\033[1;30mM\033[0;30mN   \033[0;37m-m\033[1;30mMMdsos\033[0;37mdMMo\033[1;30m  \033[0;37m`M\033[1;30mM\033[0;30mo     \033[0;37my\033[1;30mM\033[0;30mN`    \033[0;37mN\033[1;30mM\033[0;30mM
\033[0;37m M\033[1;30mM\033[0;30mN    \033[0;37m`m\033[1;30mymNN\033[0;30mNdy+`  \033[0;37m`N\033[0;30mNo     \033[0;37m`\033[0;30mNMMN:  \033[0;37mN\033[1;30mM\033[0;30mM
\033[0;37m M\033[1;30mM\033[0;30mN                                  \033[0;37mN\033[1;30mM\033[0;30mM
\033[0;37m M\033[1;30mM\033[0;30mN\033[0;37m..................................N\033[1;30mM\033[0;30mM
\033[0;37m M\033[1;30mMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMM\033[0;30mM
\033[0;37m M\033[0;30mMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMM\033[0m

\033[1;37mePiframe - e-Paper Raspberry Pi Photo Frame\033[0m\n'
}

# ------------------------------------------------------------------------- output

function header {
	printf '\n%s%s%s\n' "$DIM" "$1" "$RESET"
}

function info {
	printf '%s%s%s\n' "$BOLD" "$1" "$RESET"
}

function warn {
	printf '%sWarning: %s%s\n' "$RED" "$1" "$RESET" >&2
}

function die {
	printf '%sError: %s%s\n' "$RED" "$1" "$RESET" >&2
	exit 1
}

# try_step LABEL COMMAND...: run COMMAND (in this shell) with its output in the log,
# return its result
function try_step {
	local label=$1
	shift
	# a space after the label even when it is longer than the column
	printf '%s%-35s%s ' "$BOLD" "$label:" "$RESET"
	if "$@" >> "$LOG" 2>&1; then
		printf '%scheck!%s\n' "$GREEN" "$RESET"
		return 0
	fi
	printf '%serror!%s\n' "$RED" "$RESET"
	return 1
}

# step LABEL COMMAND...: try_step, stop on failure
function step {
	try_step "$@" || step_failed "$1"
}

# step_failed LABEL [HINT]: show the end of the log and stop (HINT on the next lines)
function step_failed {
	local message="$1 failed"
	if [[ -f $LOG ]]; then
		tail -n 20 "$LOG" >&2
		message+=", the full output is in $LOG"
	fi
	die "$message${2:+
$2}"
}

# confirm QUESTION DEFAULT(Y|N): ask a yes/no question; --yes, an empty answer and
# the end of the input take the default
function confirm {
	local question=$1 default=$2 answer="" hint="[y/N]"
	[[ $default == Y ]] && hint="[Y/n]"
	if (( ASSUME_YES )); then
		answer=$default
	elif ! read -r -p "${BOLD}${question} ${hint} ${RESET}" answer; then
		echo
	fi
	answer=${answer:-$default}
	[[ $answer == [Yy]* ]]
}

# --------------------------------------------------------------------- arguments

function show_help {
	cat << EOF
ePiframe - e-Paper Raspberry Pi Photo Frame installer

Usage: sudo ./install.sh [option]...

  (no action)       install ePiframe
  --update          update an installation to the latest release (or its branch)
  --uninstall       remove the service (the ePiframe folder stays)
  --plugins         install the Python packages of the plugins (requirements.txt
                    in a plugin folder), e.g. after adding a plugin
  --next-steps      show the steps after the installation
  --help            this help

Options:
  --path DIR        installation folder (default: ~/ePiframe of the user;
                    --update: the folder of the installed service)
  --user NAME       user who owns the files and runs the service
                    (default: the user who ran sudo)
  --branch REF      release tag or branch to install (default: the latest release)
  --repo URL        git repository (default: $REPO_URL)
  --yes             don't ask, take the default answers
  --no-hardware     not a Raspberry Pi: skip the Raspberry Pi checks, SPI/I2C and
                    the GPIO packages (development machines, CI)
EOF
}

function parse_arguments {
	while (( $# )); do
		case $1 in
			--update) ACTION="update" ;;
			--uninstall) ACTION="uninstall" ;;
			--plugins) ACTION="plugins" ;;
			--next-steps) ACTION="next-steps" ;;
			--help | -h) ACTION="help" ;;
			# internal: the second half of --update, run by the updated script
			--resume-update) ACTION="resume-update" ;;
			--yes | -y) ASSUME_YES=1 ;;
			--no-hardware) HARDWARE=0 ;;
			--path | --user | --branch | --repo)
				(( $# > 1 )) || die "$1 needs a value"
				case $1 in
					--path) INSTALL_DIR=$2 ;;
					--user) EPI_USER=$2 ;;
					--branch) REF=$2 ;;
					--repo) REPO_URL=$2 ;;
				esac
				shift
				;;
			*) die "Unknown option $1 (see --help)" ;;
		esac
		shift
	done
}

# ------------------------------------------------------------------------ checks

function check_install_dir {
	[[ $1 =~ ^/[A-Za-z0-9._/-]+$ ]] \
		|| die "The installation folder must be an absolute path of letters, digits and ._-/ ($1)"
}

function user_home {
	getent passwd "$1" | cut -d: -f6
}

function check_user {
	[[ -n $EPI_USER ]] || die "Run the installer with sudo as the user who will own ePiframe, or pass --user NAME"
	id -u "$EPI_USER" > /dev/null 2>&1 || die "There is no user $EPI_USER"
	[[ $EPI_USER != root ]] || warn "ePiframe will run as root"
}

function check_os {
	command -v apt-get > /dev/null || die "ePiframe needs Raspberry Pi OS (or another Debian based system with apt)"
	local codename=""
	if [[ -f /etc/os-release ]]; then
		codename=$(sed -n 's/^VERSION_CODENAME=//p' /etc/os-release | tr -d '"')
	fi
	case $codename in
		stretch | buster | bullseye)
			die "Raspberry Pi OS $codename is too old: ePiframe needs Bookworm or newer (Python 3.11). Install a fresh OS (copy config.cfg and misc/users.db of ePiframe 1.x first)"
			;;
	esac
}

function machine {
	uname -m
}

function check_machine {
	local arch
	arch=$(machine)
	case $arch in
		armv6l | armv7l | aarch64) ;;
		x86_64) (( ! HARDWARE )) || die "This is not a Raspberry Pi ($arch), use --no-hardware to install anyway" ;;
		*) die "Unsupported architecture $arch" ;;
	esac
	if (( HARDWARE )); then
		local model=""
		[[ -r /proc/device-tree/model ]] && model=$(tr -d '\0' < /proc/device-tree/model)
		[[ $model == *"Raspberry Pi"* ]] \
			|| die "This is not a Raspberry Pi (${model:-unknown model}), use --no-hardware to install anyway"
	fi
}

function check_python {
	[[ -x $SYSTEM_PYTHON ]] || die "There is no $SYSTEM_PYTHON"
	"$SYSTEM_PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
		|| die "ePiframe needs Python 3.11 or newer ($("$SYSTEM_PYTHON" -V 2>&1)), install Raspberry Pi OS Bookworm or newer"
	"$SYSTEM_PYTHON" -c 'import sqlite3, sys; sys.exit(sqlite3.sqlite_version_info < (3, 35))' \
		|| die "ePiframe needs SQLite 3.35 or newer, install Raspberry Pi OS Bookworm or newer"
}

# ----------------------------------------------------------------- system packages

# apt-get that retries failed downloads (a mirror that doesn't answer for a while)
function apt_get {
	DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=3 "$@"
}

function apt_install {
	apt_get install -y -q "$@"
}

# apt_install_retry PACKAGE...: apt_install, tried APT_ATTEMPTS times APT_PAUSE
# seconds apart (the downloaded packages stay in apt's cache: each attempt gets
# the rest). The package lists are updated again before another attempt: apt-get
# update succeeds also when a mirror didn't answer, its packages are not found then
function apt_install_retry {
	local attempt
	for (( attempt = 1; attempt <= APT_ATTEMPTS; attempt++ )); do
		apt_install "$@" && return 0
		(( attempt < APT_ATTEMPTS )) || break
		echo "Attempt $attempt of $APT_ATTEMPTS failed, trying again in $APT_PAUSE seconds"
		sleep "$APT_PAUSE"
		apt_get update -q || true
	done
	return 1
}

function apt_packages {
	local packages=("${APT_PACKAGES[@]}")
	if (( HARDWARE )); then
		packages+=("${APT_PI_PACKAGES[@]}")
		[[ $(machine) == aarch64 ]] && packages+=("${APT_BUILD_PACKAGES[@]}")
	fi
	echo "${packages[@]}"
}

function install_system_packages {
	header "Installing system packages"
	local packages
	read -r -a packages <<< "$(apt_packages)"
	step "Updating the package lists" apt_get update -q
	local label="Installing ${#packages[@]} packages"
	try_step "$label" apt_install_retry "${packages[@]}" || step_failed "$label" "$APT_HINT"
	step "Checking Python and SQLite" check_python
}

# ---------------------------------------------------------------------------- uv

function uv_target {
	case $1 in
		armv6l) echo "arm-unknown-linux-musleabihf" ;;
		armv7l) echo "armv7-unknown-linux-gnueabihf" ;;
		aarch64) echo "aarch64-unknown-linux-gnu" ;;
		x86_64) echo "x86_64-unknown-linux-gnu" ;;
		*) return 1 ;;
	esac
}

# version_at_least VERSION MINIMUM
function version_at_least {
	[[ $(printf '%s\n%s\n' "$2" "$1" | sort -V | head -n 1) == "$2" ]]
}

# print the path of an installed uv that is recent enough
function find_uv {
	local uv version
	for uv in "$BIN_DIR/uv" "$(command -v uv 2> /dev/null)"; do
		[[ -n $uv && -x $uv ]] || continue
		version=$("$uv" --version 2> /dev/null | cut -d' ' -f2)
		if [[ -n $version ]] && version_at_least "$version" "$UV_VERSION"; then
			echo "$uv"
			return 0
		fi
	done
	return 1
}

function download_uv {
	local target archive folder
	target=$(uv_target "$(machine)") || return 1
	archive="uv-$target.tar.gz"
	folder=$(mktemp -d)
	curl -fsSL "${CURL_RETRY[@]}" -o "$folder/$archive" "$UV_RELEASES/$UV_VERSION/$archive" \
		&& curl -fsSL "${CURL_RETRY[@]}" -o "$folder/$archive.sha256" "$UV_RELEASES/$UV_VERSION/$archive.sha256" \
		&& (cd "$folder" && sha256sum -c "$archive.sha256") \
		&& tar -xzf "$folder/$archive" -C "$folder" \
		&& install -m 0755 "$folder/uv-$target/uv" "$folder/uv-$target/uvx" "$BIN_DIR/"
	local result=$?
	rm -rf "$folder"
	return $result
}

function install_uv {
	header "Installing uv (Python package manager)"
	if UV=$(find_uv); then
		info "Found $("$UV" --version)"
		return 0
	fi
	step "Downloading uv $UV_VERSION" download_uv
	UV="$BIN_DIR/uv"
}

# --------------------------------------------------------------------------- code

function as_user {
	sudo -u "$EPI_USER" -H -- "$@"
}

# latest_tag REPOSITORY: the newest v2+ release tag (no pre-releases)
function latest_tag {
	{ git -c versionsort.suffix=- ls-remote --tags --refs --sort=-version:refname "$1" 'v[2-9]*' || true; } \
		| sed 's|.*refs/tags/||' | { grep -v -- - || true; } | head -n 1
}

function check_new_install_dir {
	if [[ -d $INSTALL_DIR/.git && -d $INSTALL_DIR/src/epiframe ]]; then
		die "ePiframe is installed in $INSTALL_DIR already, use --update"
	fi
	if [[ -e $INSTALL_DIR ]] && [[ -n $(ls -A "$INSTALL_DIR" 2> /dev/null) ]]; then
		die "$INSTALL_DIR is not empty, choose another folder with --path"
	fi
	return 0
}

function clone_code {
	install -d -o "$EPI_USER" -g "$(id -gn "$EPI_USER")" "$INSTALL_DIR" \
		&& as_user git clone --quiet --branch "$REF" "$REPO_URL" "$INSTALL_DIR"
}

function install_code {
	header "Downloading ePiframe"
	if [[ -z $REF ]]; then
		REF=$(latest_tag "$REPO_URL")
		[[ -n $REF ]] || die "No ePiframe 2 release found in $REPO_URL, choose a branch or tag with --branch (e.g. --branch master)"
	fi
	step "Cloning $REF" clone_code
}

# -------------------------------------------------------------------- Python venv

function sync_venv {
	as_user env UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 \
		"$UV" sync --directory "$INSTALL_DIR" --locked --no-dev --python "$SYSTEM_PYTHON"
}

# apt packages needed by the piwheels wheels (system libraries they link to)
function install_wheel_libraries {
	local packages
	if ! packages=$(as_user "$INSTALL_DIR/.venv/bin/python" "$INSTALL_DIR/scripts/piwheels_apt.py" 2>> "$LOG"); then
		warn "Can't read the system libraries the piwheels packages need, the check below will tell if one is missing"
		return 0
	fi
	local list
	read -r -d '' -a list <<< "$packages"
	(( ${#list[@]} )) || return 0
	step "Installing libraries for piwheels" apt_install "${list[@]}"
}

# the requirements.txt files of the installed plugins
function plugin_requirements {
	local file
	for file in "${PLUGINS_DIR:-$INSTALL_DIR/plugins}"/*/requirements.txt; do
		[[ -f $file ]] && echo "$file"
	done
	return 0
}

# piwheels next to PyPI on 32-bit ARM (the best wheel of both wins)
function plugin_index_options {
	case $(machine) in
		armv6l | armv7l) echo "--extra-index-url $PIWHEELS_INDEX --index-strategy unsafe-best-match" ;;
	esac
	return 0
}

# the plugins' Python packages, constrained to the versions of uv.lock so that a
# plugin can't change the packages ePiframe was tested with; uv sync removes them,
# so they are installed again after every sync
function install_plugin_packages {
	local requirements=() file options constraints
	while IFS= read -r file; do
		requirements+=(--requirement "$file")
	done < <(plugin_requirements)
	(( ${#requirements[@]} )) || return 0
	read -r -a options <<< "$(plugin_index_options)"
	constraints=$(as_user mktemp) || return 1
	as_user "$UV" export --directory "$INSTALL_DIR" --frozen --no-dev --no-hashes \
		--no-emit-project --quiet --output-file "$constraints" \
		&& as_user env UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 \
			"$UV" pip install --python "$INSTALL_DIR/.venv/bin/python" \
			--constraint "$constraints" "${options[@]}" "${PLUGIN_UV_OPTIONS[@]}" \
			"${requirements[@]}"
	local result=$?
	rm -f "$constraints"
	return $result
}

function install_wheel_libraries_on_arm32 {
	case $(machine) in
		armv6l | armv7l) install_wheel_libraries ;;
	esac
	return 0
}

function python_modules {
	local modules=("${PYTHON_MODULES[@]}")
	(( HARDWARE )) && modules+=("${PYTHON_PI_MODULES[@]}")
	echo "${modules[@]}"
}

# the import of lgpio creates its notification pipe (.lgd-nfy*) in the current
# folder, so the check runs in an empty folder of the user (the installer may be
# started anywhere, dpkg runs postinst in /)
function check_python_modules {
	local modules folder
	read -r -a modules <<< "$(python_modules)"
	folder=$(as_user mktemp -d) || return 1
	(cd "$folder" && as_user "$INSTALL_DIR/.venv/bin/python" -c \
		'import importlib, sys; [importlib.import_module(name) for name in sys.argv[1:]]' \
		"${modules[@]}")
	local result=$?
	rm -rf "$folder"
	return $result
}

function install_python_environment {
	header "Installing the Python environment (this takes a while on a Pi Zero)"
	step "Installing Python packages" sync_venv
	if [[ -n $(plugin_requirements) ]]; then
		try_step "Installing plugin packages" install_plugin_packages \
			|| warn "The Python packages of the plugins can't be installed (see $LOG), ePiframe will skip the plugins that need them"
	fi
	install_wheel_libraries_on_arm32
	step "Checking Python packages" check_python_modules
}

# ------------------------------------------------------------- display libraries

# fetch_library REPOSITORY COMMIT PATH NAME: copy PATH of COMMIT to lib/NAME
function fetch_library {
	local repository=$1 commit=$2 path=$3 name=$4
	local library="$INSTALL_DIR/lib" stamp="$INSTALL_DIR/lib/.$4.commit"
	if [[ -d $library/$name && -f $stamp && $(< "$stamp") == "$commit" ]]; then
		return 0
	fi
	local folder
	folder=$(mktemp -d)
	git -C "$folder" init -q \
		&& git -C "$folder" remote add origin "$repository" \
		&& git -C "$folder" sparse-checkout set --no-cone "/$path/" \
		&& git -C "$folder" fetch -q --depth 1 --filter=blob:none origin "$commit" \
		&& git -C "$folder" -c advice.detachedHead=false checkout -q FETCH_HEAD \
		&& rm -rf "${library:?}/$name" \
		&& install -d "$library" \
		&& cp -r "$folder/$path" "$library/$name" \
		&& echo "$commit" > "$stamp" \
		&& chown -R "$EPI_USER:$(id -gn "$EPI_USER")" "$library"
	local result=$?
	rm -rf "$folder"
	return $result
}

function install_display_libraries {
	header "Installing display libraries"
	step "Waveshare (${WAVESHARE_COMMIT:0:7})" fetch_library "$WAVESHARE_REPO" "$WAVESHARE_COMMIT" "$WAVESHARE_PATH" waveshare_epd
	step "Pimoroni Inky (${INKY_COMMIT:0:7})" fetch_library "$INKY_REPO" "$INKY_COMMIT" "$INKY_PATH" inky
}

# ---------------------------------------------------------------------- hardware

function enable_interface {
	local name=$1
	[[ $(raspi-config nonint "get_$name") == 0 ]] && return 0
	raspi-config nonint "do_$name" 0 || return 1
	REBOOT_NEEDED=1
}

function enable_interfaces {
	(( HARDWARE )) || return 0
	header "Enabling the display interfaces"
	if ! command -v raspi-config > /dev/null; then
		warn "There is no raspi-config, enable SPI (and I2C for Pimoroni Inky) by hand"
		return 0
	fi
	local name
	for name in spi i2c; do
		try_step "Enabling ${name^^}" enable_interface "$name" \
			|| warn "Can't enable ${name^^}, enable it in raspi-config by hand"
	done
}

# wifi_interfaces: the wireless network interfaces (wlan0 on a Raspberry Pi)
function wifi_interfaces {
	local interface
	for interface in "$NET_CLASS_DIR"/*; do
		[[ -d $interface/wireless ]] && echo "${interface##*/}"
	done
	return 0
}

function wifi_powersave_config {
	cat << EOF
# ePiframe (install.sh): Wi-Fi power saving off. The frame runs on mains power all
# the time, and with power saving the Wi-Fi of some Raspberry Pis (brcmfmac, e.g.
# the Zero W) may drop the connection until a reboot.
# The installer never replaces this file: change the value to keep your own choice
# (3 = power saving on). Uninstalling ePiframe removes it.
[connection]
wifi.powersave = 2
EOF
}

# write_config_file FILE FUNCTION: write the output of FUNCTION to the system
# configuration FILE (its folder is created)
function write_config_file {
	install -d -m 0755 "${1%/*}" && "$2" > "$1" && chmod 0644 "$1"
}

# wifi_powersave_off INTERFACE...: turn power saving off now, without reconnecting
# (the installation may run over SSH); NetworkManager reads the new file for the
# next connections
function wifi_powersave_off {
	if command -v nmcli > /dev/null; then
		nmcli general reload conf || true
	fi
	command -v iw > /dev/null || return 0
	local interface
	for interface in "$@"; do
		iw dev "$interface" set power_save off || return 1
	done
}

# disable_wifi_powersave: Wi-Fi power saving off for good (a NetworkManager
# configuration file) on a Raspberry Pi whose Wi-Fi NetworkManager manages; an
# existing file is kept (the user's choice)
function disable_wifi_powersave {
	(( HARDWARE )) || return 0
	[[ -d $NM_DIR && ! -e $WIFI_POWERSAVE_FILE ]] || return 0
	local interfaces
	mapfile -t interfaces < <(wifi_interfaces)
	(( ${#interfaces[@]} )) || return 0
	header "Turning Wi-Fi power saving off"
	if ! try_step "Writing ${WIFI_POWERSAVE_FILE##*/}" \
		write_config_file "$WIFI_POWERSAVE_FILE" wifi_powersave_config; then
		warn "Can't write $WIFI_POWERSAVE_FILE, Wi-Fi power saving stays on"
		return 0
	fi
	try_step "Turning it off now" wifi_powersave_off "${interfaces[@]}" \
		|| warn "Wi-Fi power saving goes off after a reboot"
}

function watchdog_config {
	cat << EOF
# ePiframe (install.sh): the hardware watchdog restarts the Raspberry Pi when the
# whole system hangs (systemd stops resetting it), so the frame comes back without
# a power cycle. RebootWatchdogSec: the longest a hanging reboot may take.
# The installer never replaces this file: comment the lines out to keep the
# watchdog off (after a reboot). Uninstalling ePiframe removes it.
[Manager]
RuntimeWatchdogSec=$WATCHDOG_SECONDS
RebootWatchdogSec=10min
EOF
}

# runtime_watchdog_enabled: whether systemd already resets a hardware watchdog
# (set up by the user: nothing to do); RUNTIME_WATCHDOG is then its time
function runtime_watchdog_enabled {
	local value
	value=$(systemctl show -P RuntimeWatchdogUSec 2> /dev/null) || return 1
	[[ -n $value && $value != 0 ]] || return 1
	RUNTIME_WATCHDOG=$value
}

# enable_hardware_watchdog: systemd resets the hardware watchdog (a systemd
# configuration file) on a Raspberry Pi that has one; an existing file is kept
# (the user's choice), as is a watchdog the user set up (both are said)
function enable_hardware_watchdog {
	(( HARDWARE )) || return 0
	[[ -d $SYSTEMD_RUN_DIR && -e $WATCHDOG_DEVICE ]] || return 0
	header "Turning the hardware watchdog on"
	if [[ -e $WATCHDOG_FILE ]]; then
		info "Kept $WATCHDOG_FILE (the installer never replaces it)"
		return 0
	fi
	if runtime_watchdog_enabled; then
		info "On already ($RUNTIME_WATCHDOG, set up before ePiframe): left as it is"
		return 0
	fi
	if ! try_step "Writing ${WATCHDOG_FILE##*/}" write_config_file "$WATCHDOG_FILE" watchdog_config; then
		warn "Can't write $WATCHDOG_FILE, the hardware watchdog stays off"
		return 0
	fi
	# systemd reads its own configuration when it starts again
	try_step "Turning it on now" systemctl daemon-reexec \
		|| warn "The hardware watchdog goes on after a reboot"
}

function user_groups {
	local groups=("${USER_GROUPS[@]}") group existing=()
	(( HARDWARE )) && groups+=("${USER_PI_GROUPS[@]}")
	for group in "${groups[@]}"; do
		getent group "$group" > /dev/null && existing+=("$group")
	done
	local IFS=,
	echo "${existing[*]}"
}

function add_user_groups {
	local groups
	groups=$(user_groups)
	[[ -z $groups ]] || usermod -a -G "$groups" "$EPI_USER"
}

# ------------------------------------------------------------------------ service

function systemctl_path {
	command -v systemctl || echo /usr/bin/systemctl
}

# the HDMI viewer and pkill, as sudo finds them (type -P: no alias or function)
function fbi_path {
	type -P fbi || echo /usr/bin/fbi
}

function pkill_path {
	type -P pkill || echo /usr/bin/pkill
}

function nmcli_path {
	type -P nmcli || echo /usr/bin/nmcli
}

# sudoers_rules USER: what the service user may run as root without a password
# (epiframe.core.system, epiframe.core.wifi and epiframe.display.hdmi run them
# with sudo -n)
function sudoers_rules {
	local systemctl fbi pkill nmcli
	systemctl=$(systemctl_path)
	fbi=$(fbi_path)
	pkill=$(pkill_path)
	nmcli=$(nmcli_path)
	cat << EOF
# ePiframe (install.sh): the service user may reboot, power off and restart ePiframe
$1 ALL=(root) NOPASSWD: $systemctl reboot, $systemctl poweroff, $systemctl --no-block restart $SERVICE
# and show photos on an HDMI screen: fbi takes over a console, which needs root
# (no wildcards in arguments: sudo-rs refuses them; fbi only shows images)
$1 ALL=(root) NOPASSWD: $fbi, $pkill -KILL -x fbi
# and restart the Wi-Fi when the frame lost its connection (network_recovery)
$1 ALL=(root) NOPASSWD: $nmcli radio wifi off, $nmcli radio wifi on
# and start the update (admins of the WebUI, the bot, Home Assistant): its unit has a
# fixed command, nothing of the frame is passed to it
$1 ALL=(root) NOPASSWD: $systemctl --no-block start $UPDATER
EOF
}

function install_sudoers {
	local file
	file=$(mktemp)
	sudoers_rules "$EPI_USER" > "$file" \
		&& visudo -c -q -f "$file" \
		&& install -m 0440 "$file" "$SUDOERS_FILE"
	local result=$?
	rm -f "$file"
	return $result
}

# render_unit TEMPLATE USER DIR [OPTIONS]
function render_unit {
	sed -e "s|@USER@|$2|g" -e "s|@DIR@|$3|g" -e "s| @OPTIONS@|${4:+ $4}|g" "$1"
}

# updater_options: what the update started by the frame needs of this installation
function updater_options {
	(( HARDWARE )) || echo --no-hardware
	return 0
}

function install_unit {
	local file
	file=$(mktemp)
	render_unit "$INSTALL_DIR/$UNIT_TEMPLATE" "$EPI_USER" "$INSTALL_DIR" > "$file" \
		&& rm -f "$UNIT_FILE" \
		&& install -m 0644 "$file" "$UNIT_FILE" \
		&& render_unit "$INSTALL_DIR/$UPDATER_TEMPLATE" "$EPI_USER" "$INSTALL_DIR" "$(updater_options)" > "$file" \
		&& install -m 0644 "$file" "$UPDATER_FILE" \
		&& systemctl daemon-reload \
		&& systemctl enable --quiet "$SERVICE"
	local result=$?
	rm -f "$file"
	return $result
}

# command_script USER DIR: the epiframe command on the PATH
function command_script {
	cat << EOF
#!/bin/sh
# ePiframe (install.sh): runs the frame's epiframe command in its folder (the paths
# in config.cfg are relative to it) and as its user (files created by root would
# lock the service out); file arguments stay relative to the current folder
if [ "\$(id -u)" -eq 0 ] && [ "$1" != root ]; then
	exec runuser -u '$1' -- "\$0" "\$@"
fi
export EPIFRAME_CALLER_DIR="\$PWD"
cd '$2' || exit 1
exec '$2/.venv/bin/epiframe' "\$@"
EOF
}

function install_command {
	command_script "$EPI_USER" "$INSTALL_DIR" > "$COMMAND_FILE" && chmod 0755 "$COMMAND_FILE"
}

function install_service {
	header "Installing the ePiframe service"
	step "Adding $EPI_USER to the device groups" add_user_groups
	step "Allowing reboot, restart, HDMI, Wi-Fi restart and the update" install_sudoers
	step "Installing $SERVICE" install_unit
	step "Installing the epiframe command" install_command
}

function installed_service_dir {
	systemctl show -P WorkingDirectory "$SERVICE" 2> /dev/null || true
}

function service_enabled {
	systemctl is-enabled --quiet "$SERVICE" 2> /dev/null
}

function stop_service {
	systemctl stop "$SERVICE" 2> /dev/null || true
}

function replace_existing_service {
	service_enabled || return 0
	local folder
	folder=$(installed_service_dir)
	confirm "An ePiframe service is installed already (${folder:-unknown folder}), replace it?" Y \
		|| die "The installation stopped"
	stop_service
	step "Disabling the old service" systemctl disable --quiet "$SERVICE"
}

# ------------------------------------------------------------------------- config

function create_config {
	[[ -f $INSTALL_DIR/config.cfg ]] && return 0
	NEW_CONFIG=1
	install -o "$EPI_USER" -g "$(id -gn "$EPI_USER")" -m 0600 \
		"$INSTALL_DIR/$DEFAULT_CONFIG" "$INSTALL_DIR/config.cfg" \
		&& mark_new_frame "$INSTALL_DIR/misc"
}

# mark_new_frame DATA_FOLDER: the WebUI starts with the setup of the frame
function mark_new_frame {
	install -o "$EPI_USER" -g "$(id -gn "$EPI_USER")" -m 0644 /dev/null "$1/setup.pending"
}

function has_terminal {
	[[ -t 0 ]]
}

# offer_web_setup CONFIG: turn the WebUI of a new installation on. It opens a port in
# the network, so only for an answer: never with --yes or without a terminal
function offer_web_setup {
	(( NEW_CONFIG )) && (( ! ASSUME_YES )) && has_terminal || return 0
	confirm "Set the frame up in a browser (turns on the WebUI for your network)?" Y || return 0
	# the file keeps its owner and mode
	sed -i --follow-symlinks 's/^use_web=.*/use_web=1/' "$1" || die "Can't change $1"
	WEB_SETUP=1
}

function start_web_setup {
	(( WEB_SETUP )) || return 0
	(( REBOOT_NEEDED )) || step "Starting $SERVICE" systemctl start "$SERVICE"
}

# prints the QR code of argv[1] with block characters, two rows of it a line
QR_SCRIPT='import sys, segno; sys.stdout.reconfigure(encoding="utf-8"); segno.make(sys.argv[1], micro=False).terminal(compact=True, border=2)'

function web_address {
	local address
	address=$(hostname -I 2> /dev/null | awk '{print $1}')
	echo "http://${address:-<address of the frame>}/"
}

# the last step of "Next steps" after offer_web_setup
function show_web_setup {
	local address
	address=$(web_address)
	if (( REBOOT_NEEDED )); then
		info "2. After the reboot open $address in a browser and set the frame up"
	else
		info "2. Open $address in a browser and set the frame up"
	fi
	show_qr_code "$address"
	info "   The display shows the address and the code too, when it works already"
}

function on_terminal {
	[[ -t 1 ]]
}

# show_qr_code ADDRESS: the address as a QR code for a phone, drawn by segno of the
# frame's Python environment; only on a terminal (not into a log or a pipe), and
# nothing when it can't be drawn (the address is written above it anyway)
function show_qr_code {
	[[ $1 != *"<"* ]] || return 0 # no address found
	on_terminal || return 0
	local python="$INSTALL_DIR/.venv/bin/python"
	[[ -x $python ]] || return 0
	as_user "$python" -c "$QR_SCRIPT" "$1" 2> /dev/null || true
}

function offer_drive_setup {
	confirm "Set up the Google Drive photo source now?" N || return 0
	local mode=()
	# the browser of another computer: the key file is uploaded from there
	confirm "Do it in a browser on another computer (upload the key file there)?" Y \
		&& mode=(--web)
	(cd "$INSTALL_DIR" && as_user "$INSTALL_DIR/.venv/bin/epiframe" setup-drive "${mode[@]}") \
		|| warn "The Google Drive setup didn't finish, run 'epiframe setup-drive' later"
}

# ------------------------------------------------------------------------ update

function is_checkout {
	[[ -d $1/.git && -d $1/src/epiframe ]]
}

function find_install_dir {
	if [[ -z $INSTALL_DIR ]]; then
		INSTALL_DIR=$(installed_service_dir)
	fi
	if [[ -z $INSTALL_DIR || $INSTALL_DIR == / ]]; then
		INSTALL_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
	fi
	if [[ -f $INSTALL_DIR/misc/constants.py && ! -d $INSTALL_DIR/.git ]]; then
		die "$INSTALL_DIR is ePiframe 1.x: install ePiframe 2 into a new folder and copy config.cfg and misc/users.db into it"
	fi
	is_checkout "$INSTALL_DIR" || die "There is no ePiframe installation in $INSTALL_DIR, pass it with --path"
	[[ -n $EPI_USER ]] || EPI_USER=$(stat -c %U "$INSTALL_DIR")
}

function git_user {
	as_user git -C "$INSTALL_DIR" "$@"
}

# update_target: what --update checks out: --branch, the current branch or the
# newest release tag (needs fetched tags). A checkout of a pre-release tag (with
# a "-", e.g. v2.0.0-alpha.4) follows the pre-releases too: the newest tag, where
# a release sorts after its pre-releases (v2.0.0 after v2.0.0-rc.1)
function update_target {
	if [[ -n $REF ]]; then
		echo "$REF"
	elif ! git_user symbolic-ref -q --short HEAD; then
		local tags
		tags=$(git_user -c versionsort.suffix=- tag --list 'v[2-9]*' --sort=-version:refname)
		if [[ $(git_user describe --tags --exact-match 2> /dev/null) != *-* ]]; then
			tags=$(grep -v -- - <<< "$tags" || true)
		fi
		head -n 1 <<< "$tags"
	fi
}

# target_commit TARGET: a branch means its fetched origin branch
function target_commit {
	git_user rev-parse -q --verify "origin/$1^{commit}" 2> /dev/null \
		|| git_user rev-parse -q --verify "$1^{commit}"
}

function check_clean_checkout {
	local changed
	changed=$(git_user status --porcelain --untracked-files=no)
	[[ -z $changed ]] || die "Files of the ePiframe code were changed, the update would overwrite them:
$changed
Save them elsewhere and undo the changes (git -C $INSTALL_DIR checkout -- FILE)"
}

function backup_files {
	local folder file
	folder="$INSTALL_DIR/backup/$(date +%Y%m%d-%H%M%S)"
	as_user mkdir -p "$folder" || return 1
	for file in config.cfg misc/users.db misc/secret.key; do
		[[ -f $INSTALL_DIR/$file ]] && as_user cp -p "$INSTALL_DIR/$file" "$folder/"
	done
	# the version to go back to
	git_user rev-parse HEAD | as_user tee "$folder/commit" > /dev/null || return 1
	echo "$folder"
}

function checkout_target {
	local target=$1
	if git_user show-ref -q --verify "refs/remotes/origin/$target"; then
		git_user checkout -q "$target" && git_user merge -q --ff-only "origin/$target"
	else
		git_user -c advice.detachedHead=false checkout -q "$target"
	fi
}

function restore_config {
	local backup=$1
	if [[ ! -f $INSTALL_DIR/config.cfg && -f $backup/config.cfg ]]; then
		as_user cp -p "$backup/config.cfg" "$INSTALL_DIR/config.cfg"
	fi
	return 0
}

# --update stops the service before it changes anything and starts it at the end
# (in --resume-update): when it stops before that, show how to go on. Nothing is
# started or undone automatically.
function arm_stopped_service_hint {
	trap show_stopped_service_hint EXIT
}

function disarm_stopped_service_hint {
	trap - EXIT
}

# current_ref: the branch, the tag or the commit of the checkout
function current_ref {
	git_user symbolic-ref -q --short HEAD \
		|| git_user describe --tags --exact-match 2> /dev/null \
		|| git_user rev-parse --short HEAD
}

# show_stopped_service_hint: REF is the target of --update (empty in --resume-update,
# which runs after the switch: the checkout is the target then)
function show_stopped_service_hint {
	if [[ $INSTALL_DIR == "$PACKAGE_CODE_DIR" ]]; then
		show_stopped_package_hint
		return
	fi
	local ref=$REF
	[[ -n $ref ]] || ref=$(current_ref 2> /dev/null) || ref="<branch or tag>"
	printf '\n%sePiframe was not updated completely and its service is stopped.%s\n' \
		"$RED" "$RESET" >&2
	cat >&2 << EOF
Fix the cause shown above, then run the update again
(if it asks "Reinstall it anyway?", answer y):
  sudo $INSTALL_DIR/install.sh --update --path $INSTALL_DIR --branch $ref
The configuration saved before the update is in $INSTALL_DIR/backup/
To start the service without finishing the update (it may not work):
  sudo systemctl start $SERVICE
EOF
}

function show_stopped_package_hint {
	printf '\n%sePiframe was not updated completely and its service is stopped.%s\n' \
		"$RED" "$RESET" >&2
	cat >&2 << EOF
Fix the cause shown above, then run the update again:
  sudo $PACKAGE_CODE_DIR/install.sh --update
The settings and databases saved before the update are in $PACKAGE_BACKUP_DIR/
To start the service without finishing the update (it may not work):
  sudo systemctl start $SERVICE
EOF
}

function update_code {
	header "Updating ePiframe in $INSTALL_DIR"
	check_clean_checkout
	step "Fetching the latest code" git_user fetch -q --tags --force origin
	local target current wanted
	target=$(update_target)
	[[ -n $target ]] || die "No ePiframe 2 release found, choose a branch or tag with --branch"
	REF=$target
	wanted=$(target_commit "$target") || die "There is no $target in the repository"
	current=$(git_user rev-parse HEAD)
	if [[ $wanted == "$current" ]]; then
		info "ePiframe is up to date ($target)"
		confirm "Reinstall it anyway?" N || exit 0
	fi
	arm_stopped_service_hint
	stop_service
	local backup
	backup=$(backup_files) || die "Can't save the configuration"
	info "Saved the configuration in $backup"
	step "Switching to $target" checkout_target "$target"
	restore_config "$backup"
}

# --------------------------------------------------------------------- next steps

function show_next_steps {
	local folder=${INSTALL_DIR:-~/ePiframe}
	header "Next steps"
	if (( REBOOT_NEEDED )); then
		info "1. Connect the display and reboot (SPI/I2C were enabled)"
	else
		info "1. Connect the display"
	fi
	if (( WEB_SETUP )); then
		show_web_setup
		return 0
	fi
	info "2. Coming from ePiframe 1.x? Copy its config.cfg and misc/users.db into $folder"
	info "3. Configure ePiframe in $folder/config.cfg (the photo source at least)"
	info "4. Check it with: epiframe check-config"
	info "   Google Drive: epiframe setup-drive (--web: in a browser), WebUI users: epiframe users"
	info "5. Test it without the display: epiframe test, with the display: epiframe test-display"
	info "6. Start it: sudo systemctl start ePiframe (it starts on boot too)"
	info "Files given to epiframe commands are relative to $folder"
}

function show_uninstalled {
	header "ePiframe was uninstalled"
	info "The service, its update unit, the epiframe command, the sudoers rule and the Wi-Fi power saving and hardware watchdog settings were removed"
	info "The ePiframe folder (configuration, photos, Python environment) was kept: ${INSTALL_DIR:-unknown}"
	info "uv ($BIN_DIR/uv) and the system packages were kept"
}

# ------------------------------------------------------------------------ actions

function prepare_log {
	LOG=$(mktemp "${TMPDIR:-/tmp}/epiframe-install.XXXXXX.log")
	chmod 0644 "$LOG"
}

# everything after the system packages and the code
function install_frame {
	install_uv
	install_python_environment
	install_display_libraries
	enable_interfaces
	disable_wifi_powersave
	enable_hardware_watchdog
	install_service
}

function run_install {
	EPI_USER=${EPI_USER:-${SUDO_USER:-}}
	check_user
	INSTALL_DIR=${INSTALL_DIR:-$(user_home "$EPI_USER")/ePiframe}
	check_install_dir "$INSTALL_DIR"
	check_os
	check_machine
	check_new_install_dir
	replace_existing_service
	header "Installing ePiframe into $INSTALL_DIR for $EPI_USER"
	# git and the checks need the system packages before the code
	install_system_packages
	install_code
	install_frame
	step "Creating config.cfg" create_config
	offer_web_setup "$INSTALL_DIR/config.cfg"
	(( WEB_SETUP )) || offer_drive_setup
	start_web_setup
	show_next_steps
}

# resume_arguments: the second half of --update, for the installer of the checkout
function resume_arguments {
	local arguments=(--resume-update --path "$INSTALL_DIR" --user "$EPI_USER")
	(( ASSUME_YES )) && arguments+=(--yes)
	(( HARDWARE )) || arguments+=(--no-hardware)
	echo "${arguments[@]}"
}

function run_update {
	find_install_dir
	check_install_dir "$INSTALL_DIR"
	check_os
	check_machine
	update_code
	# the rest runs with the updated installer
	local arguments
	read -r -a arguments <<< "$(resume_arguments)"
	rm -f "$LOG"
	exec /bin/bash "$INSTALL_DIR/install.sh" "${arguments[@]}"
}

# finish_update: everything after the code, then the service must start and keep
# running (runs in a subshell: a failed step ends only it)
function finish_update {
	install_system_packages
	install_frame
	header "Starting ePiframe"
	step "Starting $SERVICE" systemctl start "$SERVICE"
	step "Checking that it keeps running" service_keeps_running
	if (( REBOOT_NEEDED )); then
		info "Reboot to use the newly enabled SPI/I2C"
	fi
	return 0
}

function run_resume_update {
	# the service was stopped by --update (exec keeps no traps: set it again)
	arm_stopped_service_hint
	check_user
	check_install_dir "$INSTALL_DIR"
	local backup="" previous=""
	if [[ ${!ROLLBACK_ENV:-} != "done" ]]; then
		backup=$(last_backup)
		previous=$(previous_commit "$backup")
	fi
	if [[ -n $previous ]]; then
		step "Saving the settings and databases" save_frame_files "$backup/frame.tar" \
			"$INSTALL_DIR" "$INSTALL_DIR/misc" "$INSTALL_DIR" "${PLUGINS_DIR:-$INSTALL_DIR/plugins}"
	fi
	if (finish_update); then
		disarm_stopped_service_hint
		info "ePiframe was updated to $(git_user describe --tags --always)"
		return 0
	fi
	[[ -n $previous ]] || exit 1
	roll_back_checkout "$backup" "$previous"
}

# last_backup: the folder of the last --update (backup_files), a new one if none
function last_backup {
	local folders
	folders=$(find "$INSTALL_DIR/backup" -mindepth 1 -maxdepth 1 -type d 2> /dev/null | sort)
	if [[ -n $folders ]]; then
		tail -n 1 <<< "$folders"
	else
		backup_files
	fi
}

# previous_commit BACKUP: the version before the update (an older installer saved
# none: the last place of the checkout), empty if unknown
function previous_commit {
	local commit=""
	if [[ -f $1/commit ]]; then
		commit=$(< "$1/commit")
	else
		commit=$(git_user rev-parse -q --verify 'HEAD@{1}' 2> /dev/null) || commit=""
	fi
	[[ -n $commit && $commit != "$(git_user rev-parse HEAD)" ]] && echo "$commit"
	return 0
}

# roll_back_checkout BACKUP COMMIT: the failed version out, the one before it back,
# with the settings and databases of before the update; its installer finishes
function roll_back_checkout {
	local backup=$1 commit=$2 failed
	failed=$(current_ref)
	warn "ePiframe $failed doesn't work, going back to the version before the update"
	stop_service
	keep_update_log "$backup"
	step "Switching back" git_user -c advice.detachedHead=false checkout -q "$commit"
	step "Restoring the settings and databases" restore_frame_files "$backup/frame.tar"
	note_failed_update "$INSTALL_DIR/misc" "$failed" "$(current_ref)" "$backup/update.log"
	local arguments
	read -r -a arguments <<< "$(resume_arguments)"
	export "$ROLLBACK_ENV=done"
	exec /bin/bash "$INSTALL_DIR/install.sh" "${arguments[@]}"
}

# ---------------------------------------------------------------- going back

# frame_files CONFIG DATA WORK PLUGINS: the files an update may change: the
# settings, the databases and the state files (not the photos or the logs)
function frame_files {
	{
		find "$1" -maxdepth 1 -type f -name '*.cfg'
		find "$2" -maxdepth 1 -type f \( -name '*.db' -o -name '*.db-wal' -o -name '*.json' -o -name '*.key' \)
		find "$3" -maxdepth 1 -type f \( -name '*.db' -o -name '*.db-wal' \)
		find "$4" -mindepth 1 -maxdepth 2 -type f \( -name config.cfg -o -name tiles.cfg \)
		true # a missing folder (e.g. no plugins) has no files
	} 2> /dev/null | sort -u
}

# save_frame_files ARCHIVE CONFIG DATA WORK PLUGINS: frame_files with their owners
function save_frame_files {
	local archive=$1
	shift
	frame_files "$@" | sed 's|^/||' | tar -C / -cf "$archive" --files-from - \
		&& chmod 0600 "$archive"
}

# restore_frame_files ARCHIVE: the saved files back; the journals the newer version
# left next to its databases go (they would change the restored ones)
function restore_frame_files {
	local file
	while IFS= read -r file; do
		[[ $file == *.db ]] && rm -f "/$file-wal" "/$file-shm"
	done < <(tar -tf "$1")
	tar -C / -xpf "$1"
}

function service_restarts {
	systemctl show -P NRestarts "$SERVICE" 2> /dev/null || echo 0
}

# service_keeps_running: no stop or restart for STABLE_SECONDS after the start
function service_keeps_running {
	local restarts
	restarts=$(service_restarts)
	sleep "$STABLE_SECONDS"
	systemctl is-active --quiet "$SERVICE" && [[ $(service_restarts) == "$restarts" ]]
}

# keep_update_log FOLDER: the log of the update and the end of the service's journal
function keep_update_log {
	{
		[[ -f $LOG ]] && cat "$LOG"
		journalctl -u "$SERVICE" -n 50 --no-pager
	} > "$1/update.log" 2>&1
	info "The log of the failed update is in $1/update.log"
}

# note_failed_update DATA_FOLDER FAILED_VERSION VERSION LOG: for the service (it
# tells about it in its log and notifications at the next start)
function note_failed_update {
	printf '{"failed": "%s", "version": "%s", "log": "%s"}\n' "$2" "$3" "$4" \
		| as_user tee "$1/$FAILED_UPDATE_FILE" > /dev/null
}

# ---------------------------------------------------------------- DEB package

function package_installed {
	[[ $(dpkg-query -W -f '${db:Status-Status}' "$1" 2> /dev/null) == installed ]]
}

# is_package_installation: ePiframe of the DEB package (and no --path given)
function is_package_installation {
	[[ -z $INSTALL_DIR && -d $PACKAGE_CODE_DIR && ! -d $PACKAGE_CODE_DIR/.git ]] \
		&& package_installed "$DEB_PACKAGE"
}

function installed_package_version {
	dpkg-query -W -f '${Version}' "$DEB_PACKAGE"
}

# fetch_package ARCH OPTION...: "<version> <file>" of a checked package
# (scripts/fetch_release.py with the system Python: the venv may not work)
function fetch_package {
	"$SYSTEM_PYTHON" "$PACKAGE_CODE_DIR/scripts/fetch_release.py" "$PACKAGE_CACHE_DIR" "$@" 2>> "$LOG"
}

# new_package ARCH: the package --update installs (--branch: that release tag; a
# pre-release installed: the pre-releases too)
function new_package {
	local option=()
	if [[ -n $REF ]]; then
		option=(--tag "$REF")
	elif [[ $(installed_package_version) == *~* ]]; then
		option=(--pre)
	fi
	fetch_package "$1" "${option[@]}"
}

function package_backup {
	local folder
	folder="$PACKAGE_BACKUP_DIR/$(date +%Y%m%d-%H%M%S)"
	install -d -m 0700 "$folder" && echo "$folder"
}

# prune KEPT FOLDER PATTERN: only the newest KEPT of the PATTERN in FOLDER stay
function prune {
	find "$2" -mindepth 1 -maxdepth 1 -name "$3" -printf '%T@ %p\n' 2> /dev/null \
		| sort -rn | tail -n "+$(( $1 + 1 ))" | cut -d' ' -f2- \
		| while IFS= read -r path; do rm -rf "$path"; done
}

function install_package {
	apt_get install -y -q --allow-downgrades "$1"
}

# install_new_package FILE: the new package, then the service must keep running
# (runs in a subshell: a failed step ends only it)
function install_new_package {
	step "Installing it" install_package "$1"
	header "Starting ePiframe"
	step "Starting $SERVICE" systemctl start "$SERVICE"
	step "Checking that it keeps running" service_keeps_running
}

function save_package_files {
	save_frame_files "$1/frame.tar" "$PACKAGE_CONFIG_DIR" "$PACKAGE_DATA_DIR" \
		"$PACKAGE_DATA_DIR" "$PACKAGE_DATA_DIR/plugins"
}

function run_package_update {
	INSTALL_DIR=$PACKAGE_CODE_DIR
	EPI_USER=$PACKAGE_USER
	check_os
	header "Updating the ePiframe package"
	install -d -m 0755 "$PACKAGE_CACHE_DIR"
	local arch current found version file previous=""
	arch=$(dpkg --print-architecture)
	current=$(installed_package_version)
	found=$(new_package "$arch") || die "No checked package of the new version, see $LOG"
	read -r version file <<< "$found"
	info "Downloaded and checked $(basename "$file")"
	if [[ $version == "$current" ]]; then
		info "ePiframe is up to date ($current)"
		confirm "Reinstall it anyway?" N || exit 0
	fi
	if found=$(fetch_package "$arch" --version "$current"); then
		read -r _ previous <<< "$found"
	else
		warn "There is no checked package of the installed version $current: a failed update can't go back"
		confirm "Update anyway?" Y || exit 0
	fi
	arm_stopped_service_hint
	stop_service
	local backup
	backup=$(package_backup) || die "Can't make $PACKAGE_BACKUP_DIR"
	step "Saving the settings and databases" save_package_files "$backup"
	if (install_new_package "$file"); then
		disarm_stopped_service_hint
		prune 2 "$PACKAGE_CACHE_DIR" "${DEB_PACKAGE}_*.deb"
		prune "$BACKUPS_KEPT" "$PACKAGE_BACKUP_DIR" '*'
		info "ePiframe was updated to $version"
		return 0
	fi
	[[ -n $previous ]] || exit 1
	roll_back_package "$backup" "$previous" "$version" "$current"
}

# roll_back_package BACKUP FILE FAILED_VERSION VERSION: the package before the
# update back, with the settings and databases of before it
function roll_back_package {
	local backup=$1 file=$2
	warn "ePiframe $3 doesn't work, going back to $4"
	stop_service
	keep_update_log "$backup"
	step "Installing $4 again" install_package "$file"
	step "Restoring the settings and databases" restore_frame_files "$backup/frame.tar"
	note_failed_update "$PACKAGE_DATA_DIR" "$3" "$4" "$backup/update.log"
	step "Starting $SERVICE" systemctl start "$SERVICE"
	disarm_stopped_service_hint
	die "The update to $3 failed, ePiframe $4 runs again"
}

function run_plugins {
	find_install_dir
	check_install_dir "$INSTALL_DIR"
	header "Installing the Python packages of the plugins in $INSTALL_DIR"
	if [[ -z $(plugin_requirements) ]]; then
		info "No plugin has a requirements.txt"
		return 0
	fi
	install_uv
	step "Installing plugin packages" install_plugin_packages
	install_wheel_libraries_on_arm32
	info "Restart ePiframe to use them: sudo systemctl restart ePiframe"
}

function run_uninstall {
	INSTALL_DIR=${INSTALL_DIR:-$(installed_service_dir)}
	if service_enabled || [[ -f $UNIT_FILE ]]; then
		stop_service
		step "Disabling $SERVICE" systemctl disable --quiet "$SERVICE"
	fi
	rm -f "$UNIT_FILE" "$UPDATER_FILE" "$SUDOERS_FILE" "$COMMAND_FILE" "$WIFI_POWERSAVE_FILE" "$WATCHDOG_FILE"
	systemctl daemon-reload
	show_uninstalled
}

function elevate {
	(( EUID == 0 )) && return 0
	[[ -f $0 ]] || die "Run the installer with sudo"
	exec sudo /bin/bash "$0" "$@"
}

function main {
	parse_arguments "$@"
	case $ACTION in
		help) show_help; return 0 ;;
		next-steps) show_next_steps; return 0 ;;
	esac
	elevate "$@"
	show_logo
	prepare_log
	echo "${DIM}Started $(date), log: $LOG${RESET}"
	case $ACTION in
		install) run_install ;;
		update)
			if is_package_installation; then
				run_package_update
			else
				run_update
			fi
			;;
		resume-update) run_resume_update ;;
		uninstall) run_uninstall ;;
		plugins) run_plugins ;;
	esac
	echo "${DIM}Ended $(date)${RESET}"
	rm -f "$LOG"
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
	main "$@"
fi
