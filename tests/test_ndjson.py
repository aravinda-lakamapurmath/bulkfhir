import json

import pytest

from bulkfhir.ndjson import iter_lines, iter_resources


def test_line_split_across_chunks():
    chunks = [b'{"resourceType":"Pat', b'ient","id":"1"}\n{"id":"2"}\n']
    assert [json.loads(line) for line in iter_lines(chunks)] == [
        {"resourceType": "Patient", "id": "1"},
        {"id": "2"},
    ]


def test_final_line_without_newline():
    assert list(iter_lines([b'{"id":"1"}'])) == [b'{"id":"1"}']


def test_crlf_and_blank_lines_ignored():
    chunks = [b'{"id":"1"}\r\n\r\n{"id":"2"}\r\n']
    assert len(list(iter_lines(chunks))) == 2


def test_strict_mode_raises():
    with pytest.raises(ValueError):
        list(iter_resources([b"not json\n"]))


def test_lenient_mode_skips():
    resources = list(iter_resources([b'not json\n{"id":"2"}\n'], strict=False))
    assert resources == [{"id": "2"}]


def test_one_line_held_at_a_time():
    def chunks():
        yield b'{"id":"1"}\n'
        yield b'{"id":"2"}\n'

    stream = iter_resources(chunks())
    assert next(stream)["id"] == "1"
