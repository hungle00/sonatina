import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from fastapi import HTTPException

import api.projects as projects_api
from services.project_store import ProjectStore
from services.score_renderer import render_musicxml


MUSICXML = Path(__file__).with_name("fixtures").joinpath(
    "playback.musicxml"
).read_bytes()
MUSICXML_WITH_PARTS = MUSICXML.replace(
    b"  </part-list>",
    b'    <score-part id="P2"><part-name>Violin</part-name></score-part>\n'
    b"  </part-list>",
).replace(
    b"</score-partwise>",
    b'  <part id="P2"><measure number="1"><attributes>'
    b"<divisions>1</divisions></attributes><note><pitch><step>A</step>"
    b"<octave>4</octave></pitch><duration>1</duration><voice>1</voice>"
    b"<type>quarter</type></note></measure></part>\n</score-partwise>",
)
MUSICXML_WITH_TWO_VIOLINS = MUSICXML_WITH_PARTS.replace(b"Piano", b"Violin")
MUSICXML_PIANO_GRAND_STAFF = b"""\
<score-partwise version="3.1">
  <part-list>
    <score-part id="P1"><part-name>Piano</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <staves>2</staves>
        <clef number="1"><sign>G</sign><line>2</line></clef>
        <clef number="2"><sign>F</sign><line>4</line></clef>
      </attributes>
      <note>
        <pitch><step>C</step><octave>4</octave></pitch>
        <duration>1</duration><voice>1</voice><staff>1</staff>
        <type>quarter</type>
      </note>
      <note>
        <pitch><step>C</step><octave>3</octave></pitch>
        <duration>1</duration><voice>2</voice><staff>2</staff>
        <type>quarter</type>
      </note>
    </measure>
  </part>
</score-partwise>
"""


class ProjectPartsApiTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.previous_store = projects_api.project_store
        projects_api.project_store = ProjectStore(
            Path(self.temporary_directory.name)
        )
        self.project = projects_api.project_store.create_project(
            "playback",
            "playback.musicxml",
            MUSICXML_WITH_PARTS,
        )

    def tearDown(self):
        projects_api.project_store = self.previous_store
        self.temporary_directory.cleanup()

    def test_project_parts_include_instrument_names_and_indexes(self):
        self.assertEqual(
            projects_api._get_project_parts(MUSICXML, "playback.musicxml"),
            [{
                "index": 0,
                "part_indices": [0],
                "part_id": "Piano",
                "name": "Piano",
            }],
        )

    def test_duplicate_instrument_names_get_distinct_labels(self):
        parts = projects_api._get_project_parts(
            MUSICXML_WITH_TWO_VIOLINS,
            "violins.musicxml",
        )

        self.assertEqual(
            [part["name"] for part in parts],
            ["Violin 1", "Violin 2"],
        )

    def test_piano_part_extraction_preserves_both_staff_lines(self):
        self.assertEqual(
            len(projects_api._get_project_parts(
                MUSICXML_PIANO_GRAND_STAFF,
                "piano.musicxml",
            )),
            1,
        )
        extracted = projects_api._extract_project_part(
            MUSICXML_PIANO_GRAND_STAFF,
            "piano.musicxml",
            0,
        )
        root = ElementTree.fromstring(extracted)
        staff_numbers = {
            element.text
            for element in root.iter()
            if element.tag.rsplit("}", 1)[-1] == "staff"
        }

        self.assertEqual(staff_numbers, {"1", "2"})
        pages, _, _ = render_musicxml(extracted)

        self.assertEqual(pages[0].count('class="staff"'), 2)

    def test_project_creation_returns_parts_with_score_data(self):
        with (
            patch.object(
                projects_api,
                "render_musicxml",
                return_value=(["<svg/>"], "midi", []),
            ),
            patch.object(projects_api, "_analyze_musicxml", return_value={}),
        ):
            result = projects_api._create_project_from_musicxml(
                MUSICXML,
                "new-score.musicxml",
            )

        self.assertEqual(
            result["score"]["parts"],
            [{
                "index": 0,
                "part_indices": [0],
                "part_id": "Piano",
                "name": "Piano",
            }],
        )

    def test_render_part_extracts_and_renders_only_requested_part(self):
        rendered_content = []

        def render_musicxml(content):
            rendered_content.append(content)
            return ["<svg/>"], "midi", []

        with (
            patch.object(
                projects_api,
                "render_musicxml",
                side_effect=render_musicxml,
            ),
            patch.object(projects_api, "_analyze_musicxml", return_value={}),
        ):
            result = projects_api.render_project_part(
                self.project["id"],
                1,
            )

        root = ElementTree.fromstring(rendered_content[0])
        parts = [
            element for element in root
            if element.tag.rsplit("}", 1)[-1] == "part"
        ]
        self.assertEqual(len(parts), 1)
        part_names = [
            element.text
            for element in root.iter()
            if element.tag.rsplit("}", 1)[-1] == "part-name"
        ]
        self.assertEqual(part_names, ["Violin"])
        self.assertEqual(
            result["score"]["pages"],
            ["<svg/>"],
        )

    def test_open_project_reloads_saved_musicxml(self):
        with patch.object(
            projects_api,
            "render_musicxml",
            return_value=(["<svg/>"], "midi", []),
        ):
            result = asyncio.run(
                projects_api.get_project(self.project["id"])
            )

        self.assertEqual(result["project"]["id"], self.project["id"])
        self.assertEqual(
            result["score"]["parts"],
            [{
                "index": 0,
                "part_indices": [0],
                "part_id": "Piano",
                "name": "Piano",
            }, {
                "index": 1,
                "part_indices": [1],
                "part_id": "Violin",
                "name": "Violin",
            }],
        )

    def test_rendering_missing_part_returns_not_found(self):
        with self.assertRaises(HTTPException) as raised:
            projects_api.render_project_part(self.project["id"], 2)

        self.assertEqual(raised.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
