# Contributing to ePiframe

Bug reports, ideas and pull requests are welcome. For a bigger change, open an
[issue](https://github.com/MikeGawi/ePiframe/issues) first so we can agree on the approach.

New photo sources, processing steps, API endpoints or web pages often fit better as a **plugin**: see
[ePiframe_plugin](https://github.com/MikeGawi/ePiframe_plugin) for the Plugin API, a tutorial and examples.

## Development environment

You need Python 3.11 or newer, [uv](https://docs.astral.sh/uv/) and git. A Raspberry Pi is not needed: the
displays are replaced by test doubles, and the web interface runs on any machine.

```
git clone https://github.com/MikeGawi/ePiframe.git && cd ePiframe
uv sync                            # the virtual environment with the development tools
uv run pre-commit install          # run the checks before each commit
```

Run ePiframe from the checkout with `uv run epiframe <command>` (`uv run epiframe --help` lists them), e.g.
`uv run epiframe test` (prepare a photo without a display) or `uv run epiframe test-web` (the web interface).
It creates `config.cfg` and `logs/` in the checkout; both are ignored by git.

## Checks

Every pull request must pass the same checks as CI:

```
uv run pytest --cov                # tests with branch coverage (100% is required)
uv run pytest -m smoke             # end-to-end smoke tests (need ImageMagick: apt install imagemagick)
uv run pre-commit run --all-files  # ruff (lint + format), mypy --strict, xenon, shellcheck, codespell
```

pre-commit checks only the files git knows about: `git add` new files first.

CI also builds the DEB packages and tests `install.sh` and the DEB package (install, update, uninstall) on a
clean machine.

## Code guidelines

- **Code, comments, docs and commit messages are in English.**
- **Types everywhere:** mypy runs in strict mode.
- **Tests for every change:** 100% branch coverage of `src/epiframe` and `scripts`. `# pragma: no cover` only for
  code that needs real hardware or the operating system, with a reason.
- **Simple functions:** xenon requires cyclomatic complexity grade A for every block.
- **The Raspberry Pi Zero (512 MB RAM, ARMv6) stays supported:** no heavy dependencies, no packages without
  armv6 wheels on [piwheels](https://www.piwheels.org/), mind memory and SD card writes.
- **The web interface** is server-rendered (Flask + htmx + Bootstrap) without a build step. Third-party CSS / JS
  / fonts are vendored in `static/` (no CDN); every file in `static/` and `docs/assets/` must be referenced, or
  `tests/test_assets.py` fails.
- **Configuration stays backward compatible:** a new option gets a default and a help text in
  `src/epiframe/config/config.default`, and older `config.cfg` files must keep working.
- **No secrets** in commits (API keys, `drive_key.json`, `users.db`, a filled `config.cfg`).

## Pull requests

- Branch off the development branch (`v2` until ePiframe 2.0 is released) and open the pull request against it.
- One topic per pull request; describe what changed and why, and how you tested it (on which hardware for display
  changes).
- Update the documentation (`README.md`, `INSTALL.md`, `docs/`) when the behaviour or the configuration changes.

## Releases

Before each release the maintainer goes through the [release checklist](docs/RELEASE_CHECKLIST.md) on real
Raspberry Pi hardware (CI can't test the displays).
