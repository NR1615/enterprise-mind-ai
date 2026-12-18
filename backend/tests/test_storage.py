"""The presigned POST policy is what stops uploads into another tenant's prefix.

These tests sign a real policy with boto3 (offline, fake credentials), decode
it, and check what S3 itself will enforce.
"""

import base64
import json

import boto3
import pytest

from app.services import storage


@pytest.fixture
def signed(monkeypatch):
    # conftest sets AWS_PROFILE="" so tests never use a real profile; boto3
    # would look for a profile named "", so drop it for this offline client.
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    client = boto3.client(
        "s3",
        region_name="us-east-2",
        aws_access_key_id="AKIDEXAMPLE",
        aws_secret_access_key="test-secret",
    )
    monkeypatch.setattr(storage, "s3", lambda: client)

    def sign(key="private/acme/user-123/doc-1.pdf", filename="Q3 report.pdf"):
        upload = storage.create_presigned_upload(key, filename=filename, uploaded_by="user-123")
        policy = json.loads(base64.b64decode(upload["fields"]["policy"]))
        return upload["fields"], policy["conditions"]

    return sign


def test_policy_pins_the_exact_key(signed):
    _, conditions = signed()

    assert {"key": "private/acme/user-123/doc-1.pdf"} in conditions


def test_policy_pins_filename_and_uploader_metadata(signed):
    fields, conditions = signed()

    assert {"x-amz-meta-original-filename": "Q3 report.pdf"} in conditions
    assert {"x-amz-meta-uploaded-by": "user-123"} in conditions
    assert fields["x-amz-meta-original-filename"] == "Q3 report.pdf"


def test_policy_allows_only_pdfs_up_to_10_mib(signed):
    _, conditions = signed()

    assert {"Content-Type": "application/pdf"} in conditions
    assert ["content-length-range", 1, 10 * 1024 * 1024] in conditions


@pytest.mark.parametrize(
    "filename", ["résumé – final.pdf", "报告.pdf", 'quote"and\nnewline.pdf', "a b (1).pdf"]
)
def test_filenames_round_trip_through_ascii_metadata(filename):
    encoded = storage.encode_filename(filename)

    assert encoded.isascii()
    assert "\n" not in encoded and '"' not in encoded
    assert storage.decode_filename(encoded) == filename


def test_keys_follow_the_layout():
    assert storage.build_object_key("company", "acme", "u1", "d1") == "company/acme/d1.pdf"
    assert storage.build_object_key("private", "acme", "u1", "d1") == "private/acme/u1/d1.pdf"
