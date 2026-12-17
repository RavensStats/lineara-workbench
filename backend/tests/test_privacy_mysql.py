"""Privacy and moderation against real SQL: the public-image choice, removal by authors and
admins with its audit rows, release contributors stored as ids, and deleting an account."""

import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.data_controller.analysis_data_controller import AnalysisDataController
from backend.app.data_controller.edition_data_controller import EditionDataController
from backend.app.data_controller.glyph_data_controller import GlyphDataController
from backend.app.data_controller.user_data_controller import UserDataController
from backend.app.image_storage import image_path
from backend.app.main import app
from backend.tests.mysql_fixtures import remove
from backend.tests.test_history import png, result

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.skipif(os.getenv("RUN_MYSQL_TESTS") != "1", reason="Set RUN_MYSQL_TESTS=1"),
]


def sql(query, params=(), fetch=False):
    with UserDataController().connection() as connection:
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute(query, params)
            return cursor.fetchall() if fetch else None
        finally:
            cursor.close()


def member(client, name, index):
    credentials = {
        "email": f"{name}-{index}@ase3.com",
        "username": f"privacy-{name}-{index}",
        "password": "secret-password",
    }
    registered = client.post("/users/register", json=credentials)
    assert registered.status_code == 201
    login = client.post("/users/login", json=credentials)
    client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
    return registered.json()["id"], credentials


def upload(client, filename="tablet.png"):
    response = client.post("/analysis", files={"file": (filename, png(), "image/png")})
    assert response.status_code == 200
    return response.json()["analysis_id"]


def test_privacy_and_moderation_end_to_end(monkeypatch):
    monkeypatch.setattr(AnalysisDataController, "analyze", lambda *a, **kw: result())
    monkeypatch.setenv("COMMUNITY_VISIBILITY", "public")
    name = uuid4().hex[:12]
    ids = []

    def browser():
        return TestClient(app, base_url="https://testserver", headers={"X-Requested-With": "ASE"})

    try:
        with browser() as owner, browser() as other, browser() as admin, TestClient(app) as visitor:
            owner_id, _ = member(owner, name, 0)
            other_id, other_login = member(other, name, 1)
            admin_id, _ = member(admin, name, 2)
            ids.extend([owner_id, other_id, admin_id])
            sql("UPDATE `user` SET is_admin = TRUE WHERE id = %s", (admin_id,))

            # Members-only image unless the uploader chose to show it publicly.
            private = owner.post(
                "/community/discussions",
                json={"analysis_id": upload(owner), "title": f"Members {name}"},
            ).json()
            public = owner.post(
                "/community/discussions",
                json={
                    "analysis_id": upload(owner),
                    "title": f"Public {name}",
                    "image_public": True,
                },
            ).json()
            assert (private["image_public"], public["image_public"]) == (False, True)
            assert visitor.get(f"/community/discussions/{private['id']}/image").status_code == 401
            assert other.get(f"/community/discussions/{private['id']}/image").content == png()
            assert visitor.get(f"/community/discussions/{public['id']}/image").content == png()

            # Authors delete their own comments; admins remove anyone's; both leave a placeholder.
            thread = f"/community/discussions/{private['id']}/comments"
            first = other.post(thread, json={"body": "Mine to delete"}).json()
            second = owner.post(thread, json={"body": "Spam"}).json()
            assert owner.delete(f"{thread}/{first['id']}").status_code == 404
            assert other.delete(f"{thread}/{first['id']}").status_code == 204
            assert admin.delete(f"{thread}/{second['id']}?reason=spam").status_code == 204
            shown = visitor.get(thread).json()
            assert [c["removed"] for c in shown] == ["author", "moderator"]
            assert [c["body"] for c in shown] == ["", ""]
            assert all(c["author_id"] is None for c in shown)
            actions = sql(
                "SELECT action, actor_id, target_user_id, snapshot FROM moderation_action "
                "WHERE content_type = 'community_comment' AND content_id IN (%s, %s) ORDER BY id",
                (first["id"], second["id"]),
                fetch=True,
            )
            assert [(a["action"], a["actor_id"], a["target_user_id"]) for a in actions] == [
                ("author_delete", other_id, other_id),
                ("remove", admin_id, owner_id),
            ]
            assert actions[0]["snapshot"] is None and "Spam" in actions[1]["snapshot"]

            # Admin removal of a glyph comment hides it from the list.
            note = GlyphDataController().create_annotation(
                owner_id, "AB77", f"note {name}", [("HT-1", 1)], "owner"
            )
            assert GlyphDataController().remove_annotation(note.id, admin_id, "abuse")
            listed = GlyphDataController().list_annotations("AB77", 100)
            assert note.id not in [item.id for item in listed]

            # Deleting a discussion hides it and frees its title.
            assert other.delete(f"/community/discussions/{public['id']}").status_code == 404
            assert owner.delete(f"/community/discussions/{public['id']}").status_code == 204
            assert visitor.get(f"/community/discussions/{public['id']}").status_code == 404
            assert visitor.get(f"/community/discussions/{public['id']}/image").status_code == 404
            reused = owner.post(
                "/community/discussions",
                json={"analysis_id": upload(owner), "title": f"Public {name}"},
            )
            assert reused.status_code == 201

            # Release contributors are stored as ids and named when read.
            sql(
                "INSERT INTO box_set (owner_id, tablet_slug, kind, start, width, height, created_at, "
                "updated_at) VALUES (%s, 'HT-1', 'edition', 'scholar', 10, 10, UTC_TIMESTAMP(6), "
                "UTC_TIMESTAMP(6))",
                (owner_id,),
            )
            set_id = sql(
                "SELECT MAX(id) AS id FROM box_set WHERE owner_id = %s", (owner_id,), fetch=True
            )[0]["id"]
            snapshot = {
                "tablet": "HT-1",
                "title": None,
                "notes": None,
                "version": 0,
                "width": 10,
                "height": 10,
                "boxes": [],
                "merged_from": [],
                "contributors": [other_id, owner_id],
            }
            release_id = EditionDataController().create_release(
                set_id, owner_id, 0, lambda: snapshot
            )
            assert EditionDataController().release(release_id)["contributors"] == sorted(
                [f"privacy-{name}-0", f"privacy-{name}-1"]
            )

            # Deleting an account: logged out, private data gone, public record pseudonymised.
            others_upload = upload(other, "private.png")
            key = sql(
                "SELECT storage_key FROM analysis_image WHERE analysis_id = %s",
                (others_upload,),
                fetch=True,
            )[0]["storage_key"]
            sql(
                "INSERT INTO tablet_bookmark (user_id, tablet_slug, created_at) "
                "VALUES (%s, 'HT-1', UTC_TIMESTAMP(6))",
                (other_id,),
            )
            wrong = other.request("DELETE", "/users/me", json={"password": "not it"})
            assert wrong.status_code == 403
            deleted = other.request("DELETE", "/users/me", json={"password": "secret-password"})
            assert deleted.status_code == 204
            assert other.get("/users/me").status_code == 401
            assert other.post("/users/login", json=other_login).status_code == 401
            row = sql(
                "SELECT username, email, is_admin, deleted_at FROM `user` WHERE id = %s",
                (other_id,),
                fetch=True,
            )[0]
            assert row["username"] == f"former-member-{other_id}"
            assert row["email"] == f"former-member-{other_id}@deleted.example.com"
            assert row["deleted_at"] is not None
            for table, column in (
                ("analysis", "user_id"),
                ("tablet_bookmark", "user_id"),
                ("user_session", "user_id"),
            ):
                left = sql(
                    f"SELECT COUNT(*) AS n FROM {table} WHERE {column} = %s",
                    (other_id,),
                    fetch=True,
                )
                assert left[0]["n"] == 0, table
            assert not image_path(key).exists()
            assert EditionDataController().release(release_id)["contributors"] == sorted(
                [f"former-member-{other_id}", f"privacy-{name}-0"]
            )
    finally:
        if ids:
            placeholders = ", ".join(["%s"] * len(ids))
            sql(f"DELETE FROM moderation_action WHERE actor_id IN ({placeholders})", tuple(ids))
            remove(ids)  # releases are permanent: the fixtures' purge switch removes them
