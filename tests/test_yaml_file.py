"""Tests for rewriting the user's YAML files with nothing but the wanted change."""

import re

import pytest
from conftest import run
from ruamel.yaml import YAMLError

from lahella_cli.yaml_file import append_keys, load_round_trip, save_round_trip

REALISTIC = """\
# Our courses
defaults:
  times: &times  # both halls
    - {weekday: 2, start_time: "18:00", end_time: "19:30"}
    # Not in the summer
    - weekday: 4
      start_time: '18:00'
      end_time: "19:30"
  categories: &categories
    themes: &themes [ht_urheilu]
    formats:  # only one
      - hm_ryhmat
    locales: &locales
      - fi-FI
  address: &helsinki  # the old hall
    street: Katu 1
    postal_code: "00100"
    city: &city Helsinki
  zoom: &zoom 16
  free: &free {type: free}
  text: &text |
    <p>Yhteinen
    - kuvaus</p>

events:
  # The first one
  - &aamu
    type: hobby
    title:
      fi: Aamu  # early
    categories:
      <<: *categories
      formats: [hm_harrastukset]
    pricing: *free
    description: {fi: *text}

  - <<: *aamu  # everything else is the same
    title: {fi: &ilta "Ilta"}
    schedule:
      weekly: *times
"""


def rewrite(path, text, change=lambda config: None):
    path.write_text(text, encoding="utf-8")
    yaml, config = load_round_trip(path)
    change(config)
    save_round_trip(yaml, config, path)
    return path.read_text(encoding="utf-8")


def test_only_the_new_line_is_added(tmp_path):
    result = rewrite(
        tmp_path / "events.yaml",
        REALISTIC,
        lambda config: config["events"][1].insert(0, "_key", "17"),
    )
    old = "  - <<: *aamu  # everything else is the same\n"
    assert old in REALISTIC
    assert result == REALISTIC.replace(
        old, "  - _key: '17'\n    <<: *aamu  # everything else is the same\n"
    )


@pytest.mark.parametrize(
    "text",
    [
        "address: &unused\n  city: Helsinki\n",
        "themes: &unused\n  - ht_urheilu\n",
        "themes: &unused [ht_urheilu]\n",
        "title: &unused Aamu\n",
        "base: &base\n  inner: &unused\n    a: 1\nevents:\n  - &event\n    <<: *base\n",
    ],
)
def test_unused_anchors_keep_their_names(tmp_path, text):
    assert rewrite(tmp_path / "events.yaml", text) == text


@pytest.mark.parametrize("above", ["weekly:", "weekly: &times", "weekly:  # note"])
@pytest.mark.parametrize("dash", ["- ", "  - ", "    - ", "  -   "])
def test_lists_keep_their_indentation(tmp_path, above, dash):
    text = (
        f"defaults:\n  {above}\n  {dash}weekday: 2\n"
        f"events:\n{dash}title: Aamu\n{dash}title: Ilta\n"
    )
    assert rewrite(tmp_path / "events.yaml", text) == text


def test_dashes_in_texts_say_nothing_about_lists(tmp_path):
    text = "text: |\n  Bring:\n    - shoes\nevents:\n- title: Aamu\n"
    assert rewrite(tmp_path / "events.yaml", text) == text


def test_the_most_common_indentation_wins(tmp_path):
    text = "themes:\n- a\nformats:\n  - b\nevents:\n  - title: Aamu\n"
    result = rewrite(tmp_path / "events.yaml", text)
    assert result == text.replace("\n- a", "\n  - a")


def test_a_dash_can_be_on_its_own_line(tmp_path):
    text = "events:\n  -\n    title: Aamu\n  - title: Ilta\n"
    result = rewrite(tmp_path / "events.yaml", text)
    assert result == text.replace("-\n    title: Aamu", "- title: Aamu")


def test_a_comment_after_a_dash_does_not_hide_the_indentation(tmp_path):
    text = "events:\n  - # x\n    title: Aamu\n"
    result = rewrite(tmp_path / "events.yaml", text)
    assert result == "events:\n    # x\n  - title: Aamu\n"


def test_misplaced_dash_is_a_yaml_error(tmp_path):
    with pytest.raises(YAMLError):
        rewrite(tmp_path / "events.yaml", "[- a]\n")


@pytest.mark.parametrize(
    "text",
    [
        "address: &helsinki  # x\n  city: Helsinki\n",
        "themes: &themes  # x\n  - ht_urheilu\n",
        "events:\n  - title: &title  # x\n      fi: Aamu\n",
    ],
)
def test_comments_stay_next_to_anchors(tmp_path, text):
    assert rewrite(tmp_path / "events.yaml", text) == text


CREATABLE = """\
defaults:
  weekly: &weekly
    - {weekday: 2, start_time: "08:00", end_time: "09:00"}
  espoo: &espoo  # not used yet
    city: Espoo
  common: &common
    type: hobby
    required_locales: [fi]
    categories:
      themes:
        - ht_urheilu
      formats: [hm_ryhmat]
      locales: [fi-FI]
    demographics:
      age_groups: ["ageGroup/range:18-29"]
      gender: [gender/gender]
    pricing: {type: free}
    registration: {required: false}

events:
  - <<: *common  # as usual
    title: {fi: Aamu}
    summary: {fi: "<p>Tiivistelmä</p>"}
    description: {fi: "<p>Kuvaus</p>"}
    location:
      type: place
      address:
        street: Katu 1
        postal_code: "00100"
        city: Helsinki
        state: Uusimaa
        country: FI
        coordinates: [24.9, 60.1]
    schedule:
      start_date: "2027-01-12"
      end_date: "2027-04-27"
      weekly: *weekly
"""


def test_create_adds_only_the_key(server, tmp_path):
    path = tmp_path / "events.yaml"
    path.write_text(CREATABLE)
    run("create", "Aamu")
    key = next(k for k in server.db if k not in ("1", "2", "3"))
    assert path.read_text() == CREATABLE.replace(
        "  - <<: *common", f"  - _key: '{key}'\n    <<: *common"
    )


IMAGE = """\
events:
  - title: x
    image:
      path: a.jpg
{after}"""


@pytest.mark.parametrize(
    "after",
    [
        "",
        "\n  # Second\n  - title: y\n",
        "  # Second\n  - title: y\n",
        "\n\n  - title: y\n",
        "\n    # The time\n    schedule: 1\n",
        "\n# the end\n",
    ],
)
@pytest.mark.parametrize(
    "last", ["", " # mine", "\n      alt: |\n        Kuva", "\n      alt: 'Kuva'  # mine"]
)
def test_new_keys_go_before_the_comments_of_what_follows(tmp_path, after, last):
    text = IMAGE.format(after=after).replace("a.jpg", f"a.jpg{last}")
    result = rewrite(
        tmp_path / "events.yaml",
        text,
        lambda config: append_keys(config["events"][0]["image"], {"id": "1", "sha256": "abc"}),
    )
    head = text.removesuffix(after)
    assert result == f"{head}      id: '1'\n      sha256: abc\n{after}"


def test_known_keys_stay_where_they_are(tmp_path):
    text = IMAGE.format(after="      id: '1'\n\n  # Second\n  - title: y\n")
    result = rewrite(
        tmp_path / "events.yaml",
        text,
        lambda config: append_keys(config["events"][0]["image"], {"id": "2", "sha256": "abc"}),
    )
    assert result == text.replace("id: '1'\n", "id: '2'\n      sha256: abc\n")


@pytest.mark.parametrize(
    "image",
    ["image:\n      path: photo.jpg\n", "image: {path: photo.jpg}\n"],
)
@pytest.mark.parametrize("after", ["\n  # Second\n  - title: {fi: Ilta}\n", ""])
def test_create_and_push_note_the_picture_in_its_own_block(server, tmp_path, image, after):
    path = tmp_path / "events.yaml"
    picture = tmp_path / "photo.jpg"
    path.write_text(f"{CREATABLE}    {image}{after}")

    def written():
        """The file without the values that create and push note down."""
        text = path.read_text()
        [note] = re.findall(r"id: '?(photo-\d+)'?[,\s]+sha256: '?([0-9a-f]{64})'?", text)
        return re.sub(r"'?photo-\d+'?", "ID", text).replace(note[1], "SHA")

    picture.write_bytes(b"\xff\xd8\xff\xe0 first")
    run("create", "Aamu")
    key = next(k for k in server.db if k not in ("1", "2", "3"))
    expected = path.read_text().partition("    image:")[0] + "    " + (
        image.replace("}", ", id: ID, sha256: SHA}")
        if "{" in image
        else f"{image}      id: ID\n      sha256: SHA\n"
    ) + after
    assert f"  - _key: '{key}'\n    <<: *common" in expected
    assert written() == expected
    before = path.read_text()
    picture.write_bytes(b"\xff\xd8\xff\xe0 second")
    run("push", "Aamu", "--yes")
    assert path.read_text() != before
    assert written() == expected
    path.write_text(re.sub(r"(,|\n     ) (id: photo|sha256:)[^,}\n]*", "", path.read_text()))
    assert "sha256" not in path.read_text()
    run("push", "Aamu", "--yes")
    assert written() == expected
