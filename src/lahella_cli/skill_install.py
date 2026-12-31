"""Copy the skill for AI assistants from the package into a folder where they look for skills."""

from dataclasses import dataclass, field
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Literal

from .yaml_file import write_atomic

SKILL_NAME = "lahella-listings"

Assistant = Literal["claude", "agents"]

# Claude Code reads the first; Codex and other tools that follow the Agent Skills
# convention read the second. Both are relative to the folder the assistant works in.
SKILLS_DIRS: dict[Assistant, Path] = {
    "claude": Path(".claude") / "skills",
    "agents": Path(".agents") / "skills",
}


class SkillDiffersError(Exception):
    """The folder has files of the skill that are not as in this version."""

    def __init__(self, names: list[str]):
        super().__init__(", ".join(names))
        self.names = names


@dataclass
class Installation:
    written: list[str] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)


def _texts(folder: Traversable, prefix: str = "") -> dict[str, str]:
    texts = {}
    for entry in folder.iterdir():
        if entry.is_dir():
            texts.update(_texts(entry, f"{prefix}{entry.name}/"))
        else:
            texts[prefix + entry.name] = entry.read_text(encoding="utf-8")
    return texts


def skill_files() -> dict[str, str]:
    """The text of each file of the skill, by its path within the skill's folder."""
    return _texts(resources.files(__package__).joinpath("skills", SKILL_NAME))


def _existing(folder: Path) -> dict[str, Path]:
    if not folder.is_dir():
        return {}
    return {
        path.relative_to(folder).as_posix(): path for path in folder.rglob("*") if path.is_file()
    }


def install_skill(folder: Path, *, force: bool = False) -> Installation:
    """Make a folder hold this version of the skill.

    Files that somebody has changed are replaced only with ``force``; without it
    SkillDiffersError is raised before anything is written. Files that are not
    part of the skill are never touched.
    """
    wanted = skill_files()
    existing = _existing(folder)
    differing = sorted(
        name
        for name, text in wanted.items()
        if name in existing and existing[name].read_text(encoding="utf-8") != text
    )
    if differing and not force:
        raise SkillDiffersError(differing)

    to_write = sorted(name for name in wanted if name not in existing or name in differing)
    for name in to_write:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(path, wanted[name])
    return Installation(
        written=to_write,
        replaced=differing,
        extra=sorted(name for name in existing if name not in wanted),
    )
