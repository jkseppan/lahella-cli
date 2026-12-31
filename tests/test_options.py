"""Tests for the lists of codes fetched from Lähellä.fi."""

import copy
import json
import os
import subprocess
import time
from datetime import date

import httpx2
import pytest
from click.testing import CliRunner
from conftest import METADATA, run
from jsonschema import Draft7Validator
from ruamel.yaml import YAML

from lahella_cli import options
from lahella_cli.cli import cli
from lahella_cli.editor_schema import SCHEMA_FILE
from lahella_cli.example import example_events
from lahella_cli.options import OptionsUnavailableError, load_options
from lahella_cli.validate import SCHEMA


def fail():
    raise httpx2.ConnectError("no network")


def make_older(path, days):
    cache = json.loads(path.read_text())
    cache["fetched"] = time.time() - days * 86400
    path.write_text(json.dumps(cache))


def test_lists_are_fetched_once(options_cache, monkeypatch):
    first = load_options()
    monkeypatch.setattr(options, "_download", fail)
    assert load_options() == first
    assert first.labels["regionOption"]["city/FI/Espoo"] == "Espoo"
    assert "country/FI" in first.labels["regionOption"]
    assert "gender/male" in first.labels["gender"]


def test_old_copy_is_used_without_a_connection(options_cache, monkeypatch, capsys):
    first = load_options()
    make_older(options_cache, 40)
    monkeypatch.setattr(options, "_download", fail)
    assert load_options() == first
    assert "40 day(s) ago" in capsys.readouterr().err


def test_changes_are_reported(options_cache, monkeypatch, capsys):
    load_options()
    assert capsys.readouterr().err == ""
    make_older(options_cache, 8)
    new = copy.deepcopy(METADATA)
    new["options"]["hobbyTheme"][0]["value"] = "ht_pilvet"
    monkeypatch.setattr(options, "_download", lambda: new)
    assert "ht_pilvet" in load_options().labels["theme"]
    err = capsys.readouterr().err
    assert "added themes: ht_pilvet" in err
    assert "removed themes: ht_urheilu" in err


@pytest.mark.parametrize("answer", [{}, [], {"options": {}}, {"options": None},
                                    {"options": {k: [] for k in METADATA["options"]}},
                                    {"options": {k: [{}] for k in METADATA["options"]}}])
def test_unexpected_answers_are_not_saved(options_cache, monkeypatch, answer):
    monkeypatch.setattr(options, "_download", lambda: answer)
    with pytest.raises(OptionsUnavailableError):
        load_options()
    assert not options_cache.exists()


@pytest.mark.parametrize("text", ["", "[]", "{", '{"fetched": 1}', '{"labels": {}, "fetched": 1}',
                                  '{"labels": null, "fetched": 1}'])
def test_damaged_copy_is_replaced(options_cache, text):
    options_cache.parent.mkdir(parents=True)
    options_cache.write_text(text)
    assert load_options().labels["theme"]
    assert json.loads(options_cache.read_text())["labels"]["theme"]


@pytest.mark.skipif(
    os.name != "posix" or os.geteuid() == 0, reason="needs a folder that cannot be written to"
)
def test_unwritable_folder_is_not_fatal(options_cache):
    options_cache.parent.parent.chmod(0o500)
    assert load_options().labels["theme"]


def test_codes_are_not_checked_without_the_lists(tmp_path, monkeypatch):
    path = tmp_path / "events.yaml"
    path.write_text(example_events(date.today()))
    text = path.read_text()
    command = ["validate", "--file", str(path)]
    path.write_text(text.replace("ht_urheilu", "ht_urheily"))
    assert "did you mean 'ht_urheilu'" in CliRunner().invoke(cli, command).output

    options.CACHE_FILE.unlink()
    monkeypatch.setattr(options, "_download", fail)
    result = CliRunner().invoke(cli, command)
    assert result.exit_code == 0
    assert "not checked" in result.output
    assert CliRunner().invoke(cli, [*command, "--strict"]).exit_code == 1
    path.write_text(text.replace("ht_urheilu", "urheilu"))
    assert "wrong form" in CliRunner().invoke(cli, command).output


def test_options_command():
    result = CliRunner().invoke(cli, ["options", "themes", "--search", "URHEILU"])
    assert result.output == "ht_urheilu  Label of ht_urheilu\n"
    everything = CliRunner().invoke(cli, ["options"]).output
    assert "regions:\n  country/FI" in everything


def test_schema_command(tmp_path):
    path = tmp_path / "schema.json"
    assert CliRunner().invoke(cli, ["schema", "-o", str(path)]).exit_code == 0
    schema = json.loads(path.read_text())
    Draft7Validator.check_schema(schema)
    assert "ht_urheilu" in schema["$defs"]["theme"]["enum"]


def codes(path):
    return json.loads(path.read_text())["$defs"]["theme"].get("enum")


def test_init_writes_a_schema(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    CliRunner().invoke(cli, ["init"], input="a@example.com\n1\n")
    assert "ht_urheilu" in codes(tmp_path / SCHEMA_FILE)
    text = (tmp_path / "example.yaml").read_text()
    assert text.startswith(f"# yaml-language-server: $schema={SCHEMA_FILE}\n")
    config = YAML(typ="safe").load(text)
    schema = json.loads((tmp_path / SCHEMA_FILE).read_text())
    assert not list(Draft7Validator(schema).iter_errors(config))
    config["events"][0]["categories"]["themes"] = ["ht_urheily"]
    assert list(Draft7Validator(schema).iter_errors(config))


def test_schema_without_a_connection(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(options, "_download", fail)
    result = CliRunner().invoke(cli, ["init"], input="a@example.com\n1\n")
    assert result.exit_code == 0
    assert "adds them later" in result.output
    assert codes(tmp_path / SCHEMA_FILE) is None

    # What there is stays until there is something better.
    validate = ["validate", "--file", "example.yaml"]
    CliRunner().invoke(cli, validate)
    assert codes(tmp_path / SCHEMA_FILE) is None
    monkeypatch.setattr(options, "_download", lambda: METADATA)
    CliRunner().invoke(cli, validate)
    assert "ht_urheilu" in codes(tmp_path / SCHEMA_FILE)
    before = (tmp_path / SCHEMA_FILE).stat().st_mtime_ns
    CliRunner().invoke(cli, validate)
    assert (tmp_path / SCHEMA_FILE).stat().st_mtime_ns == before


def test_schema_is_not_added_to_other_folders(tmp_path):
    (tmp_path / "events.yaml").write_text(example_events(date.today()))
    CliRunner().invoke(cli, ["validate", "--file", str(tmp_path / "events.yaml")])
    assert not (tmp_path / SCHEMA_FILE).exists()


@pytest.mark.parametrize("in_git", [True, False])
def test_download_writes_a_schema(server, tmp_path, in_git):
    folder = tmp_path / "lists"
    folder.mkdir()
    if in_git:
        subprocess.run(["git", "init", "-q", folder], check=True)
    run("download", "-o", str(folder / "events.yaml"))
    lines = (folder / "events.yaml").read_text().splitlines()
    assert lines[:2] == [
        f"# yaml-language-server: $schema={SCHEMA_FILE}", f"$schema: {SCHEMA_FILE}"
    ]
    assert "ht_urheilu" in codes(folder / SCHEMA_FILE)
    ignored = folder / ".gitignore"
    assert ignored.exists() == in_git
    if in_git:
        assert ignored.read_text() == f"{SCHEMA_FILE}\n"
    assert "https://" in run("download").stdout.splitlines()[0]
    run("download", "--format", "json", "-o", str(tmp_path / "x.json"))
    assert not (tmp_path / SCHEMA_FILE).exists()


def test_lists_are_not_part_of_the_package():
    Draft7Validator.check_schema(SCHEMA)
    for name in options.NAMES.values():
        assert "enum" not in SCHEMA["$defs"][name]
