"""Privacy and moderation basics: upload metadata, who may read community pages, the public-image
choice, write limits, removal by authors and admins, and deleting your own account."""

import json
from datetime import UTC, datetime
from io import BytesIO
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin

from backend.app import rate_limit
from backend.app.auth import COOKIE_NAME, csrf_token, token_hash
from backend.app.data_controller.account_data_controller import (
    PRIVATE_DATA,
    AccountDataController,
    LastAdmin,
    WrongPassword,
)
from backend.app.data_controller.analysis_data_controller import AnalysisDataController
from backend.app.data_controller.community_data_controller import (
    CommunityDataController,
    removed_comment,
)
from backend.app.data_controller.edition_data_controller import contributor_names
from backend.app.data_controller.glyph_data_controller import GlyphDataController
from backend.app.data_controller.user_data_controller import (
    DuplicateUserError,
    UserDataController,
    hash_password,
)
from backend.app.image_storage import image_path, store_image, strip_metadata
from backend.app.main import app
from backend.app.mentions import InvalidMention, validate_mentions
from backend.app.model.community import DiscussionComment, DiscussionPage, DiscussionSummary
from backend.app.model.mention import ResolvedMention
from backend.app.model.user import Account
from backend.tests.test_history import result
from scripts.strip_upload_metadata import strip_all

TOKEN = "p" * 43
GPS = 0x8825
ORIENTATION = 0x0112


def jpeg_with_exif(size=(6, 4), orientation=6) -> bytes:
    exif = Image.Exif()
    exif[ORIENTATION] = orientation
    exif[0x010F] = "PhoneMaker"  # camera make
    exif[GPS] = {1: "N", 2: (46.0, 48.0, 0.0), 3: "E", 4: (7.0, 9.0, 0.0)}
    stream = BytesIO()
    Image.new("RGB", size, "red").save(stream, "JPEG", exif=exif, comment=b"secret note")
    return stream.getvalue()


def png_with_text() -> bytes:
    info = PngImagePlugin.PngInfo()
    info.add_text("Author", "Jane Scholar")
    info.add_text("GPS", "46.8,7.15")
    stream = BytesIO()
    Image.new("RGBA", (4, 4), (0, 0, 255, 128)).save(stream, "PNG", pnginfo=info)
    return stream.getvalue()


def signed_in(monkeypatch, *, admin=False, user_id=7, username="owner"):
    account = Account(id=user_id, email=f"{username}@ase3.com", username=username, is_admin=admin)
    monkeypatch.setattr(
        UserDataController,
        "get_session_user",
        lambda self, digest: account if digest == token_hash(TOKEN) else None,
    )
    client = TestClient(app)
    client.cookies.set(COOKIE_NAME, TOKEN)
    client.headers["X-CSRF-Token"] = csrf_token(TOKEN)
    return client


def summary(**changes):
    values = dict(
        id=3,
        analysis_id=12,
        author_id=7,
        author_username="owner",
        title="Tablet",
        created_at=datetime.now(UTC),
    )
    return DiscussionSummary(**{**values, **changes})


# --- upload metadata ---------------------------------------------------------------------------


def test_jpeg_metadata_is_stripped_and_orientation_applied():
    original = jpeg_with_exif()
    with Image.open(BytesIO(original)) as image:
        assert image.getexif()[ORIENTATION] == 6 and GPS in image.getexif()
    cleaned = strip_metadata(original, "JPEG")
    assert b"PhoneMaker" not in cleaned and b"secret note" not in cleaned
    with Image.open(BytesIO(cleaned)) as image:
        assert not image.getexif()
        assert "comment" not in image.info and "exif" not in image.info
        assert image.size == (4, 6)  # turned upright, as the phone showed it


def test_existing_uploads_keep_their_pixel_orientation():
    with Image.open(BytesIO(strip_metadata(jpeg_with_exif(), "JPEG", transpose=False))) as image:
        assert image.size == (6, 4) and not image.getexif()


def test_png_text_chunks_are_stripped_and_transparency_kept():
    cleaned = strip_metadata(png_with_text(), "PNG")
    assert b"Jane Scholar" not in cleaned and b"46.8" not in cleaned
    with Image.open(BytesIO(cleaned)) as image:
        assert image.mode == "RGBA" and image.getpixel((0, 0)) == (0, 0, 255, 128)
        assert not getattr(image, "text", {})


def test_uploads_are_read_and_stored_without_metadata(monkeypatch):
    seen = {}

    def analyze(self, image_bytes, filename=None):
        seen["analyzed"] = image_bytes
        return result()

    def save(self, user_id, filename, image_format, size, analysed, *, image_bytes=None):
        seen["stored"], seen["size"] = image_bytes, size
        return MagicMock(id=5, created_at=datetime.now(UTC))

    monkeypatch.setattr(AnalysisDataController, "analyze", analyze)
    monkeypatch.setattr(AnalysisDataController, "save_analysis", save)
    with signed_in(monkeypatch) as client:
        response = client.post(
            "/analysis", files={"file": ("phone.jpg", jpeg_with_exif(), "image/jpeg")}
        )
    assert response.status_code == 200
    assert seen["analyzed"] == seen["stored"] and seen["size"] == len(seen["stored"])
    assert b"PhoneMaker" not in seen["stored"]
    with Image.open(BytesIO(seen["stored"])) as image:
        assert not image.getexif()


def test_one_off_script_strips_stored_uploads_once(tmp_path):
    folder = tmp_path / "tablets"
    folder.mkdir()
    (folder / ("a" * 32 + ".jpg")).write_bytes(jpeg_with_exif())
    (folder / ("b" * 32 + ".png")).write_bytes(png_with_text())
    (folder / ("c" * 32 + ".png")).write_bytes(b"not an image")
    (folder / "notes.txt").write_text("left alone")
    lines = []
    assert strip_all(folder, dry_run=True, log=lines.append) == {
        "changed": 2,
        "unchanged": 0,
        "failed": 1,
    }
    assert b"PhoneMaker" in (folder / ("a" * 32 + ".jpg")).read_bytes()
    assert strip_all(folder, log=lines.append)["changed"] == 2
    assert b"PhoneMaker" not in (folder / ("a" * 32 + ".jpg")).read_bytes()
    with Image.open(folder / ("a" * 32 + ".jpg")) as image:
        assert image.size == (6, 4)
    assert strip_all(folder, log=lines.append) == {"changed": 0, "unchanged": 2, "failed": 1}
    assert (folder / "notes.txt").read_text() == "left alone"


# --- who may read community pages -------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/community/discussions",
        "/community/discussions/3",
        "/community/discussions/3/comments",
        "/community/linked?target=sign:AB08",
        "/community/symbols/12/0",
        "/glyphs/AB77/annotations",
    ],
)
def test_members_only_by_default(monkeypatch, path):
    monkeypatch.delenv("COMMUNITY_VISIBILITY")
    with TestClient(app) as visitor:
        response = visitor.get(path)
    assert response.status_code == 401
    assert response.json()["detail"] == "Log in to read the community pages."


@pytest.mark.parametrize("setting", ["members", "MEMBERS", "anything else", ""])
def test_anything_but_public_means_members(monkeypatch, setting):
    monkeypatch.setenv("COMMUNITY_VISIBILITY", setting)
    with TestClient(app) as visitor:
        assert visitor.get("/community/discussions").status_code == 401


def test_members_and_public_setting_can_read(monkeypatch):
    monkeypatch.setattr(
        CommunityDataController,
        "get_discussion_by_most_recent_date",
        lambda *a: DiscussionPage(items=[summary()]),
    )
    monkeypatch.setenv("COMMUNITY_VISIBILITY", "members")
    with signed_in(monkeypatch) as member:
        assert member.get("/community/discussions").status_code == 200
    monkeypatch.setenv("COMMUNITY_VISIBILITY", "public")
    with TestClient(app) as visitor:
        assert visitor.get("/community/discussions").status_code == 200
        # An expired session reads as a visitor, not as an error.
        visitor.cookies.set(COOKIE_NAME, "x" * 43)
        monkeypatch.setattr(UserDataController, "get_session_user", lambda *a: None)
        assert visitor.get("/community/discussions").status_code == 200


def test_symbol_crop_follows_the_uploaders_choice(monkeypatch):
    from backend.app.data_controller.mention_data_controller import MentionDataController
    from backend.app.mentions import PublicSymbol
    from backend.app.model.analysis import Box
    from backend.app.model.mention import MentionTarget
    from backend.tests.test_history import png

    key = store_image(png(), "PNG")
    symbol = result().signs[0].model_copy(update={"box": Box(x=0, y=0, w=0.5, h=0.5)})
    found = PublicSymbol(
        MentionTarget(key="symbol:12:1", kind="symbol", label="ku"), symbol, key, False
    )
    monkeypatch.setattr(MentionDataController, "get_public_symbol", lambda *a: found)
    with TestClient(app) as visitor:
        assert visitor.get("/community/symbols/12/1/image").status_code == 401
        found.image_public = True
        assert visitor.get("/community/symbols/12/1/image").status_code == 200
    image_path(key).unlink()


def test_sharing_passes_the_public_image_choice(monkeypatch):
    create = MagicMock(return_value=(summary(image_public=True), True))
    monkeypatch.setattr(CommunityDataController, "create_discussion", create)
    with signed_in(monkeypatch) as client:
        response = client.post(
            "/community/discussions",
            json={"analysis_id": 12, "title": "Tablet", "image_public": True},
        )
    assert response.status_code == 201 and response.json()["image_public"] is True
    create.assert_called_once_with(7, 12, "Tablet", None, True)


def test_a_removed_discussion_cannot_be_shared_again(monkeypatch):
    row = {
        "id": 3,
        "analysis_id": 12,
        "author_id": 7,
        "author_username": "owner",
        "title": "[removed 3]",
        "created_at": datetime(2026, 12, 1),
        "sign_id": None,
        "image_public": 0,
        "tablet_filename": "t.png",
        "result_json": result().model_dump_json(),
        "score": 0,
        "removed_at": datetime(2026, 12, 2),
    }
    connection = MagicMock()
    connection.cursor.return_value.fetchone.side_effect = [
        {"id": 12, "filename": "t.png", "result_json": row["result_json"]},
        row,
    ]
    monkeypatch.setattr("mysql.connector.connect", lambda **kwargs: connection)
    from backend.app.data_controller.community_data_controller import DiscussionRemoved

    with pytest.raises(DiscussionRemoved):
        CommunityDataController().create_discussion(7, 12, "Again")
    connection.rollback.assert_called_once()


# --- write limits ------------------------------------------------------------------------------


def test_discussions_per_hour_are_limited(monkeypatch):
    calls = iter(range(1, 100))
    monkeypatch.setattr(
        CommunityDataController,
        "create_discussion",
        lambda *a: (summary(id=next(calls)), True),
    )
    with signed_in(monkeypatch) as client:
        codes = [
            client.post(
                "/community/discussions", json={"analysis_id": 12, "title": f"T{i}"}
            ).status_code
            for i in range(6)
        ]
    assert codes == [201] * 5 + [429]


def test_community_comments_are_limited(monkeypatch):
    comment = DiscussionComment(
        id=1,
        discussion_id=3,
        author_id=7,
        author_username="owner",
        created_at=datetime.now(UTC),
        body="hi",
    )
    monkeypatch.setattr(CommunityDataController, "add_comment", lambda *a: comment)
    with signed_in(monkeypatch) as client:
        codes = [
            client.post("/community/discussions/3/comments", json={"body": "hi"}).status_code
            for _ in range(11)
        ]
    assert codes == [201] * 10 + [429]


def test_glyph_comments_are_limited(monkeypatch):
    from backend.app.model.glyph import Annotation, AnnotationAuthor
    from backend.app.routes import glyph_routes
    from backend.tests.glyph_fixtures import index as fixture_index

    saved = Annotation(
        id=1,
        sign="AB77",
        body="x",
        created_at=datetime.now(UTC),
        author=AnnotationAuthor(id=7, username="owner"),
        targets=[],
    )
    monkeypatch.setattr(GlyphDataController, "create_annotation", lambda *a: saved)
    app.dependency_overrides[glyph_routes.get_index] = fixture_index
    try:
        with signed_in(monkeypatch) as client:
            payload = {"body": "x", "targets": [{"tablet": "HT-1", "position": 1}]}
            codes = [
                client.post("/glyphs/AB77/annotations", json=payload).status_code for _ in range(11)
            ]
    finally:
        app.dependency_overrides.pop(glyph_routes.get_index, None)
    assert codes == [201] * 10 + [429]


def test_a_comment_may_mention_at_most_five_people():
    body = " ".join(f"@[u{i}](user:{i})" for i in range(1, 7))
    with pytest.raises(InvalidMention, match="at most 5 people"):
        validate_mentions(MagicMock(), body)


def test_mention_notifications_per_hour_are_capped(monkeypatch, notifications):
    monkeypatch.setattr(rate_limit.MENTION_FANOUT, "limit", 3)

    def add_comment(self, discussion_id, user_id, body):
        mentions = [
            ResolvedMention(
                key=f"user:{i}", kind="user", label=f"u{i}", user_id=i, token=f"@[u{i}](user:{i})"
            )
            for i in range(20, 25)
        ]
        return DiscussionComment(
            id=1,
            discussion_id=3,
            author_id=7,
            author_username="owner",
            created_at=datetime.now(UTC),
            body=body,
            mentions=mentions,
        )

    monkeypatch.setattr(CommunityDataController, "add_comment", add_comment)
    with signed_in(monkeypatch) as client:
        for _ in range(2):
            assert (
                client.post("/community/discussions/3/comments", json={"body": "hi"}).status_code
                == 201
            )
    # Both comments are saved; only the first three mentions notify anyone.
    assert sorted(row[0] for row in notifications.rows) == [20, 21, 22]


# --- removal -----------------------------------------------------------------------------------


@pytest.mark.parametrize("admin", [False, True])
def test_delete_routes_pass_who_is_asking(monkeypatch, admin):
    discussion = MagicMock(return_value=True)
    comment = MagicMock(return_value=False)
    monkeypatch.setattr(CommunityDataController, "remove_discussion", discussion)
    monkeypatch.setattr(CommunityDataController, "remove_comment", comment)
    with signed_in(monkeypatch, admin=admin) as client:
        assert client.delete("/community/discussions/3?reason=spam").status_code == 204
        assert client.delete("/community/discussions/3/comments/9").status_code == 404
        client.headers.pop("X-CSRF-Token")
        assert client.delete("/community/discussions/3").status_code == 403
    discussion.assert_called_once_with(3, 7, admin, "spam")
    comment.assert_called_once_with(3, 9, 7, admin, None)


def test_visitors_cannot_delete():
    with TestClient(app) as visitor:
        assert visitor.delete("/community/discussions/3").status_code == 401
        assert visitor.delete("/community/discussions/3/comments/1").status_code == 401


def test_only_admins_remove_others_glyph_comments(monkeypatch):
    own = MagicMock(return_value=False)
    remove = MagicMock(return_value=True)
    monkeypatch.setattr(GlyphDataController, "delete_annotation", own)
    monkeypatch.setattr(GlyphDataController, "remove_annotation", remove)
    with signed_in(monkeypatch) as member:
        assert member.delete("/glyphs/annotations/5").status_code == 404
    remove.assert_not_called()
    with signed_in(monkeypatch, admin=True) as admin:
        assert admin.delete("/glyphs/annotations/5?reason=abuse").status_code == 204
    remove.assert_called_once_with(5, 7, "abuse")


def removal_connection(monkeypatch, row):
    connection = MagicMock()
    cursor = connection.cursor.return_value
    cursor.fetchone.return_value = row
    monkeypatch.setattr("mysql.connector.connect", lambda **kwargs: connection)
    return cursor


def statements(cursor):
    return [call.args[0] for call in cursor.execute.call_args_list]


def audit(cursor):
    return next(
        call.args[1]
        for call in cursor.execute.call_args_list
        if call.args[0].startswith("INSERT INTO moderation_action")
    )


def test_author_deletes_own_comment_without_keeping_its_text(monkeypatch):
    row = {"id": 9, "author_id": 7, "body": "my words", "created_at": datetime(2026, 12, 1)}
    cursor = removal_connection(monkeypatch, row)
    assert CommunityDataController().remove_comment(3, 9, 7, False)
    update = next(s for s in statements(cursor) if s.startswith("UPDATE community_comment"))
    assert "body = ''" in update
    values = audit(cursor)
    assert values[1] == "author_delete" and values[2] == "community_comment"
    assert values[6] is None  # no snapshot of what the author deleted


def test_admin_removal_keeps_evidence_in_the_audit_row(monkeypatch):
    row = {"id": 9, "author_id": 8, "body": "spam spam", "created_at": datetime(2026, 12, 1)}
    cursor = removal_connection(monkeypatch, row)
    assert CommunityDataController().remove_comment(3, 9, 7, True, "spam")
    values = audit(cursor)
    assert values[:6] == (7, "remove", "community_comment", 9, 8, "spam")
    assert json.loads(values[6])["body"] == "spam spam"


def test_members_cannot_remove_others_content(monkeypatch):
    row = {"id": 9, "author_id": 8, "body": "x", "created_at": datetime(2026, 12, 1)}
    cursor = removal_connection(monkeypatch, row)
    assert not CommunityDataController().remove_comment(3, 9, 7, False)
    assert not CommunityDataController().remove_discussion(3, 7, False)
    assert not any(s.startswith(("UPDATE", "INSERT")) for s in statements(cursor))


def test_removed_discussion_frees_its_title(monkeypatch):
    row = {
        "id": 3,
        "analysis_id": 12,
        "sign_id": None,
        "author_id": 7,
        "title": "Tablet",
        "created_at": datetime(2026, 12, 1),
    }
    cursor = removal_connection(monkeypatch, row)
    assert CommunityDataController().remove_discussion(3, 7, False)
    update = next(s for s in statements(cursor) if s.startswith("UPDATE community_discussion"))
    assert "title = CONCAT('[removed ', id, ']')" in update


def test_admin_removes_glyph_comment_softly(monkeypatch):
    row = {
        "id": 5,
        "author_id": 8,
        "sign_id": "AB77",
        "body": "rude",
        "created_at": datetime(2026, 1, 1),
    }
    cursor = removal_connection(monkeypatch, row)
    assert GlyphDataController().remove_annotation(5, 7, "abuse")
    assert not any(s.startswith("DELETE") for s in statements(cursor))
    assert audit(cursor)[:6] == (7, "remove", "glyph_annotation", 5, 8, "abuse")
    cursor.fetchone.return_value = None
    assert not GlyphDataController().remove_annotation(5, 7)


def test_removed_comments_show_a_placeholder():
    base = {
        "id": 1,
        "discussion_id": 3,
        "author_id": 8,
        "author_username": "someone",
        "created_at": datetime(2026, 12, 1),
        "body": "",
    }
    assert removed_comment({**base, "body": "kept", "removed_reason": None})["body"] == "kept"
    author = removed_comment({**base, "removed_reason": "author"})
    assert author["removed_text"] == "Deleted by its author."
    assert author["author_id"] is None and author["author_username"] is None
    moderator = removed_comment({**base, "removed_reason": "moderator"})
    assert moderator["removed"] == "moderator"
    assert moderator["removed_text"] == "Removed by a moderator."


def test_lists_leave_out_removed_content(monkeypatch):
    connection = MagicMock()
    cursor = connection.cursor.return_value
    cursor.fetchall.return_value = []
    monkeypatch.setattr("mysql.connector.connect", lambda **kwargs: connection)
    CommunityDataController().get_discussion_by_most_recent_date()
    assert "d.removed_at IS NULL" in statements(cursor)[0]
    GlyphDataController().list_annotations("AB77", 10)
    assert "a.removed_at IS NULL" in statements(cursor)[-1]


# --- account deletion --------------------------------------------------------------------------


def test_delete_account_needs_the_password_and_logs_out(monkeypatch):
    delete = MagicMock(side_effect=WrongPassword)
    monkeypatch.setattr(AccountDataController, "delete_account", delete)
    with signed_in(monkeypatch) as client:
        wrong = client.request("DELETE", "/users/me", json={"password": "nope"})
        assert wrong.status_code == 403
        delete.side_effect = LastAdmin
        assert client.request("DELETE", "/users/me", json={"password": "x"}).status_code == 409
        delete.side_effect = None
        done = client.request("DELETE", "/users/me", json={"password": "right"})
        assert done.status_code == 204
        assert (
            COOKIE_NAME in done.headers["set-cookie"] and "Max-Age=0" in done.headers["set-cookie"]
        )
        client.headers.pop("X-CSRF-Token")
        assert client.request("DELETE", "/users/me", json={"password": "x"}).status_code == 403
    delete.assert_called_with(7, "right")
    assert delete.call_count == 3


def test_password_guesses_are_limited(monkeypatch):
    monkeypatch.setattr(
        AccountDataController, "delete_account", MagicMock(side_effect=WrongPassword)
    )
    with signed_in(monkeypatch) as client:
        codes = [
            client.request("DELETE", "/users/me", json={"password": "guess"}).status_code
            for _ in range(6)
        ]
    assert codes == [403] * 5 + [429]


def account_connection(monkeypatch, user, admins=1, images=("a" * 32 + ".png",), invites=()):
    connection = MagicMock()
    cursor = connection.cursor.return_value
    cursor.fetchone.side_effect = [user, {"n": admins}]
    cursor.fetchall.side_effect = [
        [{"storage_key": key} for key in images],
        [{"name": name} for name in invites],
    ]
    monkeypatch.setattr("mysql.connector.connect", lambda **kwargs: connection)
    return connection, cursor


def test_account_deletion_pseudonymises_and_deletes_private_data(monkeypatch):
    key = store_image(b"\x89PNG fake", "PNG")
    user = {"id": 7, "email": "jane@uni.ch", "password": hash_password("pw"), "is_admin": False}
    connection, cursor = account_connection(
        monkeypatch, user, images=(key,), invites=("invite_request",)
    )
    AccountDataController().delete_account(7, "pw")
    run = statements(cursor)
    for statement in PRIVATE_DATA:
        assert statement in run
    assert "DELETE FROM `invite_request` WHERE email = %s" in run
    update = next(
        call.args
        for call in cursor.execute.call_args_list
        if call.args[0].startswith("UPDATE `user`")
    )
    assert update[1][:3] == ("former-member-7", "former-member-7@deleted.example.com", "!")
    assert "is_admin = FALSE" in update[0] and "deleted_at" in update[0]
    connection.commit.assert_called_once()
    assert not image_path(key).exists()


def test_wrong_password_or_last_admin_changes_nothing(monkeypatch):
    key = store_image(b"\x89PNG fake", "PNG")
    user = {"id": 7, "email": "a@b.ch", "password": hash_password("pw"), "is_admin": True}
    connection, cursor = account_connection(monkeypatch, user, images=(key,))
    with pytest.raises(WrongPassword):
        AccountDataController().delete_account(7, "wrong")
    connection.rollback.assert_called_once()
    connection, cursor = account_connection(monkeypatch, user, admins=0, images=(key,))
    with pytest.raises(LastAdmin):
        AccountDataController().delete_account(7, "pw")
    assert not any(s.startswith(("DELETE", "UPDATE")) for s in statements(cursor))
    assert image_path(key).exists()


@pytest.mark.parametrize(
    "email, username",
    [
        ("x@ase3.com", "former-member-12"),
        ("x@ase3.com", "Former-Member-1"),
        ("former-member-3@deleted.example.com", "someone"),
    ],
)
def test_pseudonyms_are_reserved(email, username):
    with pytest.raises(DuplicateUserError):
        UserDataController().create_user(email, username, "password")


def test_release_contributors_are_named_when_read():
    names = {7: "anouk", 8: "former-member-8"}
    assert contributor_names([8, 7], names) == ["anouk", "former-member-8"]
    assert contributor_names(["dev", "Bob"], names) == ["Bob", "dev"]  # releases before ids
    assert contributor_names([99], names) == ["former member"]
