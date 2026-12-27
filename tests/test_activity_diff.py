#!/usr/bin/env python3
"""
Test suite for activity_diff.py - diff detection between local YAML and server state.

Run with: uv run pytest test_activity_diff.py -v
"""


from lahella_cli.activity_diff import diff_activities, format_diffs, FieldDiff


class TestDiffActivities:
    """Tests for diff_activities() function."""

    def test_identical_activities_no_diff(self):
        """Identical activities should produce no diff."""
        local = {
            "title": {"fi": "Testikurssi", "en": "Test Course"},
            "type": "hobby",
        }
        server = {
            "title": {"fi": "Testikurssi", "en": "Test Course"},
            "type": "hobby",
        }

        diffs = diff_activities(local, server)

        assert diffs == []

    def test_title_changed(self):
        """Detect title changes."""
        local = {
            "title": {"fi": "Uusi nimi", "en": "New Name"},
            "type": "hobby",
        }
        server = {
            "title": {"fi": "Vanha nimi", "en": "Old Name"},
            "type": "hobby",
        }

        diffs = diff_activities(local, server)

        assert len(diffs) == 2
        fi_diff = next(d for d in diffs if d.path == "title.fi")
        assert fi_diff.local_value == "Uusi nimi"
        assert fi_diff.server_value == "Vanha nimi"

    def test_html_semantic_comparison(self):
        """HTML fields should be compared semantically, ignoring formatting."""
        local = {
            "summary": {"fi": '<p dir="ltr">Same content</p>'},
        }
        server = {
            "summary": {"fi": '<p>Same content</p>'},
        }

        diffs = diff_activities(local, server)

        assert diffs == []

    def test_html_different_content(self):
        """HTML fields with different content should produce diff."""
        local = {
            "summary": {"fi": '<p dir="ltr">New content</p>'},
        }
        server = {
            "summary": {"fi": '<p dir="ltr">Old content</p>'},
        }

        diffs = diff_activities(local, server)

        assert len(diffs) == 1
        assert diffs[0].path == "summary.fi"

    def test_array_compared_as_sets(self):
        """Category arrays should be compared as sets (order doesn't matter)."""
        local = {
            "categories": {"themes": ["ht_urheilu", "ht_hyvinvointi"]},
        }
        server = {
            "categories": {"themes": ["ht_hyvinvointi", "ht_urheilu"]},
        }

        diffs = diff_activities(local, server)

        assert diffs == []

    def test_array_different_content(self):
        """Category arrays with different content should produce diff."""
        local = {
            "categories": {"themes": ["ht_urheilu", "ht_hyvinvointi"]},
        }
        server = {
            "categories": {"themes": ["ht_urheilu"]},
        }

        diffs = diff_activities(local, server)

        assert len(diffs) == 1
        assert diffs[0].path == "categories.themes"

    def test_field_added_locally(self):
        """Detect fields that exist locally but not on server."""
        local = {
            "title": {"fi": "Test"},
            "summary": {"fi": "New summary"},
        }
        server = {
            "title": {"fi": "Test"},
        }

        diffs = diff_activities(local, server)

        assert len(diffs) == 1
        assert diffs[0].path == "summary.fi"
        assert diffs[0].server_value is None

    def test_field_removed_locally(self):
        """Detect fields that exist on server but not locally."""
        local = {
            "title": {"fi": "Test"},
        }
        server = {
            "title": {"fi": "Test"},
            "summary": {"fi": "Server summary"},
        }

        diffs = diff_activities(local, server)

        assert len(diffs) == 1
        assert diffs[0].path == "summary.fi"
        assert diffs[0].local_value is None

    def test_nested_field_change(self):
        """Detect changes in deeply nested fields."""
        local = {
            "location": {
                "address": {
                    "street": "New Street 1",
                    "postal_code": "00100",
                }
            }
        }
        server = {
            "location": {
                "address": {
                    "street": "Old Street 1",
                    "postal_code": "00100",
                }
            }
        }

        diffs = diff_activities(local, server)

        assert len(diffs) == 1
        assert diffs[0].path == "location.address.street"

    def test_schedule_weekly_compared(self):
        """Schedule weekly entries should be compared properly."""
        local = {
            "schedule": {
                "weekly": [
                    {"weekday": 2, "start_time": "18:00", "end_time": "19:30"}
                ]
            }
        }
        server = {
            "schedule": {
                "weekly": [
                    {"weekday": 2, "start_time": "18:00", "end_time": "19:00"}
                ]
            }
        }

        diffs = diff_activities(local, server)

        assert len(diffs) == 1


class TestFieldDiff:
    """Tests for FieldDiff dataclass."""

    def test_field_diff_creation(self):
        """Test creating a FieldDiff."""
        diff = FieldDiff(
            path="title.fi",
            local_value="New",
            server_value="Old",
        )

        assert diff.path == "title.fi"
        assert diff.local_value == "New"
        assert diff.server_value == "Old"

    def test_field_diff_str(self):
        """Test string representation of FieldDiff."""
        diff = FieldDiff(
            path="title.fi",
            local_value="New",
            server_value="Old",
        )

        s = str(diff)

        assert "title.fi" in s
        assert "New" in s
        assert "Old" in s


class TestIgnoreMetadata:
    """Tests for ignoring metadata fields."""

    def test_ignores_key_by_default(self):
        """_key field should be ignored by default."""
        local = {
            "_key": "local-key",
            "title": {"fi": "Test"},
        }
        server = {
            "_key": "server-key",
            "title": {"fi": "Test"},
        }

        diffs = diff_activities(local, server)

        assert diffs == []

    def test_ignores_status_by_default(self):
        """_status field should be ignored by default."""
        local = {
            "_status": "draft",
            "title": {"fi": "Test"},
        }
        server = {
            "_status": "published",
            "title": {"fi": "Test"},
        }

        diffs = diff_activities(local, server)

        assert diffs == []

    def test_can_include_metadata(self):
        """Metadata can be included with ignore_metadata=False."""
        local = {
            "_key": "local-key",
            "title": {"fi": "Test"},
        }
        server = {
            "_key": "server-key",
            "title": {"fi": "Test"},
        }

        diffs = diff_activities(local, server, ignore_metadata=False)

        assert len(diffs) == 1
        assert diffs[0].path == "_key"


class TestFormatDiffs:
    """Tests for format_diffs() function. Uses color=False for stable assertions."""

    def test_no_diffs(self):
        """Empty diff list should return appropriate message."""
        result = format_diffs([], color=False)

        assert result == "No changes detected."

    def test_added_field(self):
        """Added fields should show + prefix."""
        diffs = [FieldDiff(
            path="summary.fi",
            local_value="New summary",
            server_value=None,
        )]

        result = format_diffs(diffs, color=False)

        assert "+ summary.fi" in result
        assert "New summary" in result

    def test_removed_field(self):
        """Removed fields should show - prefix."""
        diffs = [FieldDiff(
            path="summary.fi",
            local_value=None,
            server_value="Old summary",
        )]

        result = format_diffs(diffs, color=False)

        assert "- summary.fi" in result
        assert "Old summary" in result

    def test_changed_field_short_value(self):
        """Changed short fields should show ~ prefix with compact server/local form."""
        diffs = [FieldDiff(
            path="title.fi",
            local_value="New",
            server_value="Old",
        )]

        result = format_diffs(diffs, color=False)

        assert "~ title.fi" in result
        assert "server:" in result
        assert "local:" in result
        assert "New" in result
        assert "Old" in result

    def test_truncates_long_values_for_add_remove(self):
        """Long string values on a pure add/remove should be truncated."""
        long_value = "A" * 100
        diffs = [FieldDiff(
            path="description.fi",
            local_value=long_value,
            server_value=None,
        )]

        result = format_diffs(diffs, color=False)

        assert "..." in result
        assert len(result) < 200

    def test_no_color_by_default_when_not_tty(self):
        """format_diffs() without color arg should not emit ANSI codes under pytest (not a tty)."""
        diffs = [FieldDiff(path="title.fi", local_value="New", server_value="Old")]

        result = format_diffs(diffs)

        assert "\033[" not in result

    def test_color_true_forces_ansi_codes(self):
        """color=True should force ANSI escape codes even when not a tty."""
        diffs = [FieldDiff(path="title.fi", local_value="New", server_value="Old")]

        result = format_diffs(diffs, color=True)

        assert "\033[" in result

    def test_word_level_diff_for_long_changed_string(self):
        """Long changed string values should render a word-level inline diff."""
        server_value = (
            "<p>This is a fairly long description of the activity that exceeds "
            "sixty characters easily.</p>"
        )
        local_value = (
            "<p>This is a fairly long description of the event that exceeds "
            "sixty characters easily and has more text.</p>"
        )
        diffs = [FieldDiff(
            path="description.fi",
            local_value=local_value,
            server_value=server_value,
        )]

        result = format_diffs(diffs, color=False)

        # word-level diff markers, not raw reprs of the whole string
        assert "[-activity-]" in result
        assert "{+event+}" in result
        assert "[-" in result and "-]" in result
        assert "{+" in result and "+}" in result
        # unchanged words should appear plainly (not bracketed)
        assert "This is a fairly long description" in result
        # should not fall back to the old truncated-repr form
        assert "server:" not in result
        assert "local:" not in result

    def test_short_values_keep_compact_form_even_with_word_diff_available(self):
        """Values under the threshold should keep the old two-line compact form."""
        diffs = [FieldDiff(
            path="title.fi",
            local_value="New title here",
            server_value="Old title here",
        )]

        result = format_diffs(diffs, color=False)

        assert "server:" in result
        assert "local:" in result
        assert "[-" not in result
        assert "{+" not in result

    def test_list_diff_shows_added_and_removed_items(self):
        """Changed list fields should show set-difference added/removed items, not full reprs."""
        diffs = [FieldDiff(
            path="categories.themes",
            local_value=["ht_urheilu", "ht_taide"],
            server_value=["ht_urheilu", "ht_hyvinvointi"],
        )]

        result = format_diffs(diffs, color=False)

        assert "~ categories.themes" in result
        assert "- 'ht_hyvinvointi'" in result
        assert "+ 'ht_taide'" in result
        # unchanged item should not be listed as added or removed
        assert "'ht_urheilu'" not in result

    def test_no_color_env_var_disables_color_even_when_forced_default(self):
        """NO_COLOR env var should disable color when color=None (auto-detect)."""
        import os

        diffs = [FieldDiff(path="title.fi", local_value="New", server_value="Old")]

        old = os.environ.get("NO_COLOR")
        os.environ["NO_COLOR"] = "1"
        try:
            result = format_diffs(diffs)
        finally:
            if old is None:
                os.environ.pop("NO_COLOR", None)
            else:
                os.environ["NO_COLOR"] = old

        assert "\033[" not in result


class TestEdgeCases:
    """Edge case tests."""

    def test_empty_activities(self):
        """Empty activities should produce no diff."""
        diffs = diff_activities({}, {})

        assert diffs == []

    def test_empty_vs_nonempty(self):
        """Empty vs non-empty should detect all fields."""
        local = {"title": {"fi": "Test"}}
        server = {}

        diffs = diff_activities(local, server)

        assert len(diffs) == 1
        assert diffs[0].path == "title.fi"

    def test_none_values(self):
        """None values should be handled correctly."""
        local = {"value": None}
        server = {"value": "something"}

        diffs = diff_activities(local, server)

        assert len(diffs) == 1

    def test_boolean_values(self):
        """Boolean values should be compared correctly."""
        local = {"registration": {"required": True}}
        server = {"registration": {"required": False}}

        diffs = diff_activities(local, server)

        assert len(diffs) == 1
        assert diffs[0].path == "registration.required"

    def test_numeric_values(self):
        """Numeric values should be compared correctly."""
        local = {"location": {"address": {"zoom": 16}}}
        server = {"location": {"address": {"zoom": 14}}}

        diffs = diff_activities(local, server)

        assert len(diffs) == 1
        assert diffs[0].path == "location.address.zoom"


class TestDefaultValues:
    """Tests for default value handling in comparisons."""

    def test_registration_required_default_false(self):
        """Like on the website, registration is not required unless stated."""
        local = {}
        server = {"registration": {"required": False}}

        diffs = diff_activities(local, server)

        assert diffs == []

    def test_registration_required_explicit_true(self):
        """Explicit registration.required=True should match server."""
        local = {"registration": {"required": True}}
        server = {"registration": {"required": True}}

        diffs = diff_activities(local, server)

        assert diffs == []

    def test_registration_required_false_differs_from_default(self):
        """Explicit registration.required=False should differ from server True."""
        local = {"registration": {"required": False}}
        server = {"registration": {"required": True}}

        diffs = diff_activities(local, server)

        assert len(diffs) == 1
        assert diffs[0].path == "registration.required"

    def test_pricing_type_default_paid(self):
        """Missing pricing.type should default to 'paid'."""
        local = {}
        server = {"pricing": {"type": "paid"}}

        diffs = diff_activities(local, server)

        assert diffs == []


class TestImageHandling:
    """Tests for image.path/image.id special handling."""

    def test_image_path_ignored_when_id_matches(self):
        """image.path should not be reported if image.id matches."""
        local = {
            "image": {"path": "photo.jpg", "id": "12345"},
        }
        server = {
            "image": {"id": "12345"},
        }

        diffs = diff_activities(local, server)

        assert diffs == []

    def test_image_path_reported_when_id_differs(self):
        """image.path should be reported if image.id differs."""
        local = {
            "image": {"path": "photo.jpg", "id": "12345"},
        }
        server = {
            "image": {"id": "99999"},
        }

        diffs = diff_activities(local, server)

        assert len(diffs) == 2
        paths = {d.path for d in diffs}
        assert "image.path" in paths
        assert "image.id" in paths

    def test_image_path_reported_when_no_local_id(self):
        """image.path should be reported if local has no id."""
        local = {
            "image": {"path": "photo.jpg"},
        }
        server = {
            "image": {"id": "12345"},
        }

        diffs = diff_activities(local, server)

        assert len(diffs) == 2
        paths = {d.path for d in diffs}
        assert "image.path" in paths
        assert "image.id" in paths


class TestGeocodedCoordinates:
    """Tests for filtering geocoded coordinates (when street address is present)."""

    def test_ignores_coordinates_when_street_present_in_local(self):
        """Coordinate diffs should be ignored when local has street address."""
        local = {
            "location": {
                "address": {
                    "street": "Nervanderinkatu 8",
                    "postal_code": "00100",
                    "city": "Helsinki",
                    "coordinates": [24.93033, 60.17235],
                }
            }
        }
        server = {
            "location": {
                "address": {
                    "street": "Nervanderinkatu 8",
                    "postal_code": "00100",
                    "city": "Helsinki",
                    "coordinates": [24.9384, 60.1699],  # Different (geocoded)
                }
            }
        }

        diffs = diff_activities(local, server)

        # Should not report coordinate diff when street is present
        assert not any(d.path == "location.address.coordinates" for d in diffs)

    def test_ignores_coordinates_when_street_present_in_server(self):
        """Coordinate diffs should be ignored when server has street address."""
        local = {
            "location": {
                "address": {
                    "postal_code": "00100",
                    "coordinates": [24.93033, 60.17235],
                }
            }
        }
        server = {
            "location": {
                "address": {
                    "street": "Nervanderinkatu 8",
                    "postal_code": "00100",
                    "coordinates": [24.9384, 60.1699],  # Geocoded
                }
            }
        }

        diffs = diff_activities(local, server)

        # Should not report coordinate diff when server geocoded the address
        assert not any(d.path == "location.address.coordinates" for d in diffs)

    def test_reports_coordinates_when_street_is_null(self):
        """Coordinate diffs should be reported when street is null (user dragged marker)."""
        local = {
            "location": {
                "address": {
                    "street": None,
                    "postal_code": "00180",
                    "city": "Helsinki",
                    "coordinates": [24.883818, 60.174580],  # User dragged marker
                }
            }
        }
        server = {
            "location": {
                "address": {
                    "street": None,
                    "postal_code": "00180",
                    "city": "Helsinki",
                    "coordinates": [24.9384, 60.1699],  # Different
                }
            }
        }

        diffs = diff_activities(local, server)

        # Should report coordinate diff when street is null (user-controlled)
        coord_diffs = [d for d in diffs if d.path == "location.address.coordinates"]
        assert len(coord_diffs) == 1

    def test_reports_coordinates_when_no_street_field(self):
        """Coordinate diffs should be reported when street field is absent."""
        local = {
            "location": {
                "address": {
                    "postal_code": "00180",
                    "coordinates": [24.883818, 60.174580],
                }
            }
        }
        server = {
            "location": {
                "address": {
                    "postal_code": "00180",
                    "coordinates": [24.9384, 60.1699],
                }
            }
        }

        diffs = diff_activities(local, server)

        # Should report coordinate diff when no street (user-controlled)
        coord_diffs = [d for d in diffs if d.path == "location.address.coordinates"]
        assert len(coord_diffs) == 1


class TestServerGeneratedFields:
    """Tests for ignoring server-generated fields."""

    def test_ignores_coordinates_when_only_on_server(self):
        """coordinates added by server should be ignored if not in local."""
        local = {
            "location": {
                "address": {
                    "street": "Test 1",
                    "city": "Helsinki",
                }
            }
        }
        server = {
            "location": {
                "address": {
                    "street": "Test 1",
                    "city": "Helsinki",
                    "coordinates": [24.9384, 60.1699],
                }
            }
        }

        diffs = diff_activities(local, server)

        assert diffs == []

    def test_ignores_zoom_when_only_on_server(self):
        """zoom added by server should be ignored if not in local."""
        local = {
            "location": {
                "address": {
                    "postal_code": "00100",
                }
            }
        }
        server = {
            "location": {
                "address": {
                    "postal_code": "00100",
                    "zoom": 16,
                }
            }
        }

        diffs = diff_activities(local, server)

        assert diffs == []

    def test_reports_coordinates_when_both_have_them(self):
        """If local has coordinates, differences should be reported."""
        local = {
            "location": {
                "address": {
                    "coordinates": [25.0, 60.0],
                }
            }
        }
        server = {
            "location": {
                "address": {
                    "coordinates": [24.9384, 60.1699],
                }
            }
        }

        diffs = diff_activities(local, server)

        assert len(diffs) == 1
        assert diffs[0].path == "location.address.coordinates"

    def test_ignores_server_coordinates_in_channels(self):
        """Server-added coordinates in channels should be ignored."""
        local = {
            "channels": [
                {
                    "location": {
                        "address": {"street": "Test 1"},
                    }
                }
            ]
        }
        server = {
            "channels": [
                {
                    "location": {
                        "address": {
                            "street": "Test 1",
                            "coordinates": [24.9384, 60.1699],
                            "zoom": 16,
                        },
                    }
                }
            ]
        }

        diffs = diff_activities(local, server)

        assert diffs == []

    def test_real_world_multi_channel_scenario(self):
        """Real-world test: multiple channels with server-added fields."""
        local = {
            "channels": [
                {
                    "location": {
                        "type": "phone",
                        "address": {"street": None, "city": None},
                    }
                },
                {
                    "location": {
                        "type": "place",
                        "address": {"street": "Testikatu 1", "city": "Helsinki"},
                    }
                },
            ]
        }
        server = {
            "channels": [
                {
                    "location": {
                        "type": "phone",
                        "address": {
                            "street": None,
                            "city": None,
                            "coordinates": [24.9, 60.1],
                            "zoom": 16,
                        },
                    }
                },
                {
                    "location": {
                        "type": "place",
                        "address": {
                            "street": "Testikatu 1",
                            "city": "Helsinki",
                            "coordinates": [24.95, 60.17],
                            "zoom": 16,
                        },
                    }
                },
            ]
        }

        diffs = diff_activities(local, server)

        assert diffs == []


# =============================================================================
# ROUNDTRIP IDEMPOTENCY TESTS
# =============================================================================


class TestDownloadSyncIdempotency:
    """
    Tests that download → sync produces no diffs.

    This verifies the invariant: if we download an activity from the server,
    apply template matching, and then compare it against the server again,
    there should be zero differences.

    These tests catch asymmetries between:
    - convert_activity_to_yaml_schema() (used by download)
    - diff_activities() (used by sync)
    - template matching (which can add/remove fields via anchors)
    """

    def _simulate_download_sync(
        self, api_activity: dict, template_yaml: str | None = None
    ) -> list:
        """
        Simulate the download → sync workflow and return any diffs.

        Args:
            api_activity: Activity dict as returned by the server API
            template_yaml: Optional YAML content for template matching

        Returns:
            List of diffs (should be empty for idempotent roundtrip)
        """
        from lahella_cli.download_activities import (
            convert_activity_to_yaml_schema,
            TemplateMatcher,
        )
        from lahella_cli.activity_diff import diff_activities
        from pathlib import Path
        import tempfile

        downloaded_yaml = convert_activity_to_yaml_schema(api_activity)

        if template_yaml:
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".yaml", delete=False
            ) as f:
                f.write(template_yaml)
                f.flush()
                matcher = TemplateMatcher(Path(f.name))
                downloaded_yaml = matcher.apply_partial_matching(downloaded_yaml)
                downloaded_yaml = matcher.apply_anchors(downloaded_yaml)
            Path(f.name).unlink()

        server_yaml = convert_activity_to_yaml_schema(api_activity)

        return diff_activities(dict(downloaded_yaml), server_yaml)

    def test_minimal_activity_roundtrip(self):
        """Minimal activity with only required fields should roundtrip cleanly."""
        api_activity = {
            "_key": "12345",
            "traits": {
                "type": "hobby",
                "requiredLocales": ["fi"],
                "translations": {
                    "fi": {"name": "Testikurssi"},
                },
                "theme": ["ht_urheilu"],
                "format": ["hm_harrastukset"],
                "channels": [
                    {
                        "id": "ch-1",
                        "type": ["place"],
                        "registrationRequired": True,
                        "events": [
                            {
                                "start": 1737100800000,
                                "timeZone": "Europe/Helsinki",
                                "type": "4",
                                "recurrence": {
                                    "period": "P1W",
                                    "end": 1747526400000,
                                    "daySpecificTimes": [
                                        {"weekday": 2, "startTime": "18:00", "endTime": "19:30"}
                                    ],
                                    "exclude": [],
                                },
                            }
                        ],
                    }
                ],
            },
        }

        diffs = self._simulate_download_sync(api_activity)

        assert diffs == [], f"Expected no diffs, got: {diffs}"

    def test_partial_registration_roundtrip(self):
        """Activity with only registrationRequired (no url/email/info) should roundtrip."""
        api_activity = {
            "_key": "12345",
            "traits": {
                "type": "hobby",
                "requiredLocales": ["fi"],
                "translations": {"fi": {"name": "Test"}},
                "theme": ["ht_urheilu"],
                "format": ["hm_harrastukset"],
                "channels": [
                    {
                        "id": "ch-1",
                        "type": ["place"],
                        "registrationRequired": True,
                        "events": [
                            {
                                "start": 1737100800000,
                                "timeZone": "Europe/Helsinki",
                                "type": "4",
                                "recurrence": {
                                    "period": "P1W",
                                    "end": 1747526400000,
                                    "daySpecificTimes": [
                                        {"weekday": 1, "startTime": "10:00", "endTime": "11:00"}
                                    ],
                                    "exclude": [],
                                },
                            }
                        ],
                    }
                ],
            },
        }

        template = """\
defaults:
  registration: &registration_full
    required: true
    url: https://example.com/register
    email: info@example.com
    info:
      fi: Registration info

courses: []
"""

        diffs = self._simulate_download_sync(api_activity, template)

        assert diffs == [], f"Expected no diffs, got: {diffs}"

    def test_full_registration_roundtrip(self):
        """Activity with full registration fields should roundtrip cleanly."""
        api_activity = {
            "_key": "12345",
            "traits": {
                "type": "hobby",
                "requiredLocales": ["fi"],
                "translations": {
                    "fi": {
                        "name": "Test",
                        "registration": "<p>Ilmoittaudu</p>",
                    },
                },
                "theme": ["ht_urheilu"],
                "format": ["hm_harrastukset"],
                "channels": [
                    {
                        "id": "ch-1",
                        "type": ["place"],
                        "registrationRequired": True,
                        "registrationUrl": "https://example.com",
                        "registrationEmail": "test@example.com",
                        "events": [
                            {
                                "start": 1737100800000,
                                "timeZone": "Europe/Helsinki",
                                "type": "4",
                                "recurrence": {
                                    "period": "P1W",
                                    "end": 1747526400000,
                                    "daySpecificTimes": [
                                        {"weekday": 1, "startTime": "10:00", "endTime": "11:00"}
                                    ],
                                    "exclude": [],
                                },
                            }
                        ],
                    }
                ],
            },
        }

        diffs = self._simulate_download_sync(api_activity)

        assert diffs == [], f"Expected no diffs, got: {diffs}"

    def test_location_with_partial_address_roundtrip(self):
        """Activity with partial address (no city/state/country) should roundtrip."""
        api_activity = {
            "_key": "12345",
            "traits": {
                "type": "hobby",
                "requiredLocales": ["fi"],
                "translations": {"fi": {"name": "Test"}},
                "theme": ["ht_urheilu"],
                "format": ["hm_harrastukset"],
                "channels": [
                    {
                        "id": "ch-1",
                        "type": ["place"],
                        "translations": {
                            "fi": {
                                "address": {
                                    "postalCode": "00100",
                                }
                            }
                        },
                        "registrationRequired": True,
                        "events": [
                            {
                                "start": 1737100800000,
                                "timeZone": "Europe/Helsinki",
                                "type": "4",
                                "recurrence": {
                                    "period": "P1W",
                                    "end": 1747526400000,
                                    "daySpecificTimes": [
                                        {"weekday": 1, "startTime": "10:00", "endTime": "11:00"}
                                    ],
                                    "exclude": [],
                                },
                            }
                        ],
                    }
                ],
            },
        }

        template = """\
defaults:
  address: &address_defaults
    city: Helsinki
    state: Uusimaa
    country: FI
    zoom: 16

courses: []
"""

        diffs = self._simulate_download_sync(api_activity, template)

        assert diffs == [], f"Expected no diffs, got: {diffs}"

    def test_activity_with_schedule_exclusions_roundtrip(self):
        """Activity with schedule exclusions should roundtrip cleanly."""
        api_activity = {
            "_key": "12345",
            "traits": {
                "type": "hobby",
                "requiredLocales": ["fi"],
                "translations": {"fi": {"name": "Test"}},
                "theme": ["ht_urheilu"],
                "format": ["hm_harrastukset"],
                "channels": [
                    {
                        "id": "ch-1",
                        "type": ["place"],
                        "registrationRequired": True,
                        "events": [
                            {
                                "start": 1737100800000,
                                "timeZone": "Europe/Helsinki",
                                "type": "4",
                                "recurrence": {
                                    "period": "P1W",
                                    "end": 1747526400000,
                                    "daySpecificTimes": [
                                        {"weekday": 1, "startTime": "10:00", "endTime": "11:00"}
                                    ],
                                    "exclude": [1738310400000, 1740729600000],
                                },
                            }
                        ],
                    }
                ],
            },
        }

        diffs = self._simulate_download_sync(api_activity)

        assert diffs == [], f"Expected no diffs, got: {diffs}"

    def test_activity_with_demographics_roundtrip(self):
        """Activity with demographic data should roundtrip cleanly."""
        api_activity = {
            "_key": "12345",
            "traits": {
                "type": "hobby",
                "requiredLocales": ["fi"],
                "translations": {"fi": {"name": "Test"}},
                "theme": ["ht_urheilu"],
                "format": ["hm_harrastukset"],
                "demographic": ["ageGroup/range:18-29", "ageGroup/range:30-64", "gender/gender"],
                "channels": [
                    {
                        "id": "ch-1",
                        "type": ["place"],
                        "registrationRequired": True,
                        "events": [
                            {
                                "start": 1737100800000,
                                "timeZone": "Europe/Helsinki",
                                "type": "4",
                                "recurrence": {
                                    "period": "P1W",
                                    "end": 1747526400000,
                                    "daySpecificTimes": [
                                        {"weekday": 1, "startTime": "10:00", "endTime": "11:00"}
                                    ],
                                    "exclude": [],
                                },
                            }
                        ],
                    }
                ],
            },
        }

        diffs = self._simulate_download_sync(api_activity)

        assert diffs == [], f"Expected no diffs, got: {diffs}"

    def test_activity_with_contacts_roundtrip(self):
        """Activity with contacts should roundtrip cleanly."""
        api_activity = {
            "_key": "12345",
            "traits": {
                "type": "hobby",
                "requiredLocales": ["fi"],
                "translations": {"fi": {"name": "Test"}},
                "theme": ["ht_urheilu"],
                "format": ["hm_harrastukset"],
                "contacts": [
                    {
                        "type": "email",
                        "value": "test@example.com",
                        "id": "contact-1",
                        "translations": {
                            "fi": {"description": "Lisätietoja"},
                            "en": {"description": "More info"},
                        },
                    }
                ],
                "channels": [
                    {
                        "id": "ch-1",
                        "type": ["place"],
                        "registrationRequired": True,
                        "events": [
                            {
                                "start": 1737100800000,
                                "timeZone": "Europe/Helsinki",
                                "type": "4",
                                "recurrence": {
                                    "period": "P1W",
                                    "end": 1747526400000,
                                    "daySpecificTimes": [
                                        {"weekday": 1, "startTime": "10:00", "endTime": "11:00"}
                                    ],
                                    "exclude": [],
                                },
                            }
                        ],
                    }
                ],
            },
        }

        diffs = self._simulate_download_sync(api_activity)

        assert diffs == [], f"Expected no diffs, got: {diffs}"
