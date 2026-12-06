# Contributing to ePiframe

Bug reports, ideas and pull requests are welcome. Bugs go to
[issues](https://github.com/MikeGawi/ePiframe/issues/new/choose) (the form asks for the support bundle),
questions and ideas to [Discussions](https://github.com/MikeGawi/ePiframe/discussions). For a bigger change,
start a discussion first so we can agree on the approach. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) shows how
the code fits together.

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

- Branch off `master` and open the pull request against it.
- One topic per pull request; describe what changed and why, and how you tested it (on which hardware for display
  changes).
- Update the documentation (`README.md`, `INSTALL.md`, `docs/`) when the behaviour or the configuration changes.

## Documentation

The Markdown files (`README.md`, `INSTALL.md`, `CONTRIBUTING.md`, `docs/*.md`) are the documentation on GitHub
and the source of the [documentation site](https://mikegawi.github.io/ePiframe/). `scripts/docs_site.py` copies
them into `build/docs` (links between the docs become links between the pages, nested lists get the indentation
the site needs) and builds the site with [Zensical](https://zensical.org/) (`zensical.toml`); the docs workflow
builds it for every pull request and publishes it from `master`. Write the docs for GitHub, then check the site:

```
uv run --only-group docs python scripts/docs_site.py           # build into build/site (fails on warnings)
uv run --only-group docs python scripts/docs_site.py --serve   # preview on http://localhost:8000
```

A new page needs an entry in `PAGES` of `scripts/docs_site.py` and in `nav` of `zensical.toml`.

Diagrams: flows and sequences are [Mermaid](https://mermaid.js.org/) blocks in the Markdown (GitHub and the site
draw them). The overview in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) is made with
[archify](https://github.com/tt-a1i/archify) (v3.3.4, Node.js 18+, Chrome or Chromium) from
`docs/diagrams/overview.architecture.json`; its `sources` point to the code at the commit in `meta.repository`.
After a change, set that commit to one that has the cited code, then:

```
export ARCHIFY_UPDATE_CHECK_DISABLED=1 ARCHIFY_UPDATE_NOTICE_DISABLED=1   # no update checks
node <archify>/archify/bin/archify.mjs finalize architecture docs/diagrams/overview.architecture.json \
    build/diagrams/overview.html --repo-root . --quality showcase --json
rm -f docs/assets/architecture-light.svg docs/assets/architecture-dark.svg
node <archify>/archify/bin/export-svg.mjs build/diagrams/overview.html docs/assets/architecture-light.svg light
node <archify>/archify/bin/export-svg.mjs build/diagrams/overview.html docs/assets/architecture-dark.svg dark
```

(`<archify>`: a checkout of the archify repository at the tag `v3.3.4`; a Chromium snap needs `TMPDIR` in its
own folder, e.g. `~/snap/chromium/common/tmp`, and `ARCHIFY_CHROME=/snap/bin/chromium`.)

## Releases

Before each release the maintainer goes through the [release checklist](docs/RELEASE_CHECKLIST.md) on real
Raspberry Pi hardware (CI can't test the displays).
