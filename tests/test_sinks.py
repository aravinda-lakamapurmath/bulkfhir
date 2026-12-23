from bulkfhir.models import OutputFile
from bulkfhir.sinks import LocalSink
from bulkfhir.sinks.s3 import S3Sink


class FakeS3:
    def __init__(self) -> None:
        self.uploads: dict[str, bytes] = {}

    def upload_fileobj(self, fileobj, bucket, key):
        self.uploads[f"{bucket}/{key}"] = fileobj.read()


def test_same_type_different_urls_do_not_collide(tmp_path):
    sink = LocalSink(tmp_path)
    a = sink.write(OutputFile("Patient", "https://f/1"), [b'{"id":"a"}\n'])
    b = sink.write(OutputFile("Patient", "https://f/2"), [b'{"id":"b"}\n'])
    assert a != b
    assert len(list(tmp_path.glob("Patient-*.ndjson"))) == 2


def test_unsafe_type_is_made_filesystem_safe(tmp_path):
    sink = LocalSink(tmp_path)
    path = sink.write(OutputFile("../../etc/passwd", "https://f/1"), [b"{}\n"])
    assert "/etc/passwd" not in path
    assert path.startswith(str(tmp_path))


def test_s3_streams_chunks_without_buffering_whole_file():
    fake = FakeS3()
    sink = S3Sink("my-bucket", prefix="exports", client=fake)
    location = sink.write(
        OutputFile("Patient", "https://f/1"), [b'{"id":"a"}\n', b'{"id":"b"}\n']
    )
    assert location.startswith("s3://my-bucket/exports/Patient-")
    assert next(iter(fake.uploads.values())) == b'{"id":"a"}\n{"id":"b"}\n'


def test_s3_chunk_reader_honours_size():
    from bulkfhir.sinks.s3 import _ChunkReader

    reader = _ChunkReader([b"abcdef", b"ghij"])
    assert reader.read(4) == b"abcd"
    assert reader.read(4) == b"efgh"
    assert reader.read(-1) == b"ij"
    assert reader.read(4) == b""
