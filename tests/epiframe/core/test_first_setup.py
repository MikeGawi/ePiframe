from pathlib import Path

from epiframe.core.first_setup import FirstSetup


def test_older_frames_have_no_setup(tmp_path: Path) -> None:
    setup = FirstSetup(tmp_path / "setup.pending")
    assert not setup.pending
    assert setup.step == ""
    setup.go("display")
    setup.finish()
    assert not setup.path.exists()


def test_setup_of_a_new_frame(tmp_path: Path) -> None:
    setup = FirstSetup(tmp_path / "setup.pending")
    setup.path.touch()
    assert setup.pending
    assert setup.step == ""
    setup.go("display")
    setup.go("display")
    assert FirstSetup(setup.path).step == "display"
    setup.finish()
    assert not setup.pending
