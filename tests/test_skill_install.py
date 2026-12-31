"""Copying the skill for AI assistants into a data folder."""

import re

import pytest
from conftest import run
from ruamel.yaml import YAML

from lahella_cli import __version__
from lahella_cli.skill_install import (
    SKILL_NAME,
    SkillDiffersError,
    install_skill,
    skill_files,
)

FOLDER = f".claude/skills/{SKILL_NAME}"


def frontmatter():
    text = skill_files()["SKILL.md"]
    return YAML(typ="safe").load(re.match(r"---\n(.*?)\n---\n", text, re.S).group(1))


def test_the_package_has_the_skill():
    files = skill_files()
    assert "SKILL.md" in files
    assert all(text.strip() for text in files.values())


def test_the_skill_is_named_after_its_folder_as_the_format_requires():
    meta = frontmatter()
    assert meta["name"] == SKILL_NAME
    assert len(meta["description"]) <= 1024


def test_the_skill_is_about_this_version():
    major_minor = ".".join(__version__.split(".")[:2])
    assert frontmatter()["metadata"]["version"].startswith(major_minor + ".")


def test_every_file_that_the_skill_links_to_is_shipped():
    files = skill_files()
    for name, text in files.items():
        for link in re.findall(r"\]\(([^)#:]+)(?:#[^)]*)?\)", text):
            assert link in files, f"{name} links to {link}"


def test_a_new_folder_gets_every_file(tmp_path):
    result = install_skill(tmp_path / FOLDER)

    assert result.written == sorted(skill_files())
    for name, text in skill_files().items():
        assert (tmp_path / FOLDER / name).read_text(encoding="utf-8") == text


def test_an_identical_folder_is_left_as_it_is(tmp_path):
    install_skill(tmp_path / FOLDER)
    before = (tmp_path / FOLDER / "SKILL.md").stat().st_mtime_ns

    result = install_skill(tmp_path / FOLDER)

    assert result.written == []
    assert (tmp_path / FOLDER / "SKILL.md").stat().st_mtime_ns == before


def test_a_missing_file_is_put_back(tmp_path):
    install_skill(tmp_path / FOLDER)
    (tmp_path / FOLDER / "sync.md").unlink()

    assert install_skill(tmp_path / FOLDER).written == ["sync.md"]


def test_a_file_that_differs_is_not_replaced_unasked(tmp_path):
    install_skill(tmp_path / FOLDER)
    (tmp_path / FOLDER / "sync.md").write_text("my own notes\n", encoding="utf-8")
    (tmp_path / FOLDER / "setup.md").unlink()

    with pytest.raises(SkillDiffersError) as error:
        install_skill(tmp_path / FOLDER)

    assert error.value.names == ["sync.md"]
    assert (tmp_path / FOLDER / "sync.md").read_text(encoding="utf-8") == "my own notes\n"
    assert not (tmp_path / FOLDER / "setup.md").exists(), "nothing is written when refusing"


def test_force_replaces_a_file_that_differs(tmp_path):
    install_skill(tmp_path / FOLDER)
    (tmp_path / FOLDER / "sync.md").write_text("an older version\n", encoding="utf-8")

    result = install_skill(tmp_path / FOLDER, force=True)

    assert result.written == ["sync.md"]
    assert (tmp_path / FOLDER / "sync.md").read_text(encoding="utf-8") == skill_files()["sync.md"]


def test_files_that_are_not_part_of_the_skill_stay(tmp_path):
    install_skill(tmp_path / FOLDER)
    (tmp_path / FOLDER / "notes.md").write_text("mine\n", encoding="utf-8")

    result = install_skill(tmp_path / FOLDER, force=True)

    assert result.extra == ["notes.md"]
    assert (tmp_path / FOLDER / "notes.md").read_text(encoding="utf-8") == "mine\n"


# --- through the command line ------------------------------------------------

CLAUDE = f".claude/skills/{SKILL_NAME}"
AGENTS = f".agents/skills/{SKILL_NAME}"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_the_command_installs_for_both_kinds_of_assistant(folder):
    result = run("install-skill")

    assert (folder / CLAUDE / "SKILL.md").exists()
    assert (folder / AGENTS / "SKILL.md").exists()
    assert f"Installed the skill in {CLAUDE}." in result.output
    assert f"Installed the skill in {AGENTS}." in result.output


@pytest.mark.parametrize(("option", "wanted", "other"), [
    ("--claude", CLAUDE, AGENTS),
    ("--agents", AGENTS, CLAUDE),
])
def test_an_option_chooses_one_place(folder, option, wanted, other):
    run("install-skill", option)

    assert (folder / wanted / "SKILL.md").exists()
    assert not (folder / other).exists()


def test_both_options_mean_both_places(folder):
    run("install-skill", "--claude", "--agents")

    assert (folder / CLAUDE / "SKILL.md").exists()
    assert (folder / AGENTS / "SKILL.md").exists()


def test_the_command_needs_no_login_and_no_auth_file(folder):
    run("install-skill")

    assert not (folder / "auth.yaml").exists()


def test_a_second_run_says_that_nothing_changed(folder):
    run("install-skill")

    result = run("install-skill")

    assert f"{CLAUDE} is up to date." in result.output
    assert f"{AGENTS} is up to date." in result.output


def test_a_changed_copy_is_refused_and_the_other_place_still_done(folder):
    run("install-skill", "--claude")
    (folder / CLAUDE / "sync.md").write_text("my own notes\n", encoding="utf-8")

    result = run("install-skill", ok=False)

    assert result.exit_code == 2
    assert f"{CLAUDE}: not changed, because sync.md differs" in result.output
    assert "--force" in result.output
    assert (folder / CLAUDE / "sync.md").read_text(encoding="utf-8") == "my own notes\n"
    assert (folder / AGENTS / "SKILL.md").exists()


def test_force_updates_a_changed_copy(folder):
    run("install-skill", "--claude")
    (folder / CLAUDE / "sync.md").write_text("an older version\n", encoding="utf-8")

    result = run("install-skill", "--claude", "--force")

    assert f"Updated the skill in {CLAUDE}: sync.md." in result.output
    assert (folder / CLAUDE / "sync.md").read_text(encoding="utf-8") == skill_files()["sync.md"]


def test_other_files_in_the_folder_are_mentioned_and_kept(folder):
    run("install-skill", "--claude")
    (folder / CLAUDE / "notes.md").write_text("mine\n", encoding="utf-8")

    result = run("install-skill", "--claude", "--force")

    assert "notes.md" in result.output
    assert (folder / CLAUDE / "notes.md").exists()


def test_init_tells_about_the_command(folder):
    result = run("init", input="a@example.com\n1\n")

    assert "lahella install-skill" in result.output
    assert not (folder / ".claude").exists(), "init itself installs nothing"
