"""Unit and integration tests for FaceMatch backend."""

import base64
import io
import os
import sys
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import get_settings  # noqa: E402
from main import app  # noqa: E402
from services.db import db_manager  # noqa: E402
from services.face_recognition import FaceMatcher  # noqa: E402
from services.google_drive import (  # noqa: E402
    _parse_embedded_folder_html,
    extract_folder_id,
)
from services.liveness import (  # noqa: E402
    analyze_texture_antispoof,
    calculate_eye_aspect_ratio,
    verify_liveness,
)
from utils.embeddings import compute_similarity_score  # noqa: E402


def _make_synthetic_face_image(
    shift_x: int = 0, blink: bool = False, smile: bool = False, seed: int = 1
) -> np.ndarray:
    """Create a synthetic textured RGB image with clear facial geometry for tests."""
    rng = np.random.default_rng(seed)
    base = rng.integers(140, 175, size=(240, 240, 3), dtype=np.uint8)
    img = Image.fromarray(base)
    draw = ImageDraw.Draw(img)

    cx = 120 + shift_x
    cy = 120
    # Face oval
    draw.ellipse((cx - 55, cy - 70, cx + 55, cy + 70), fill=(220, 185, 160), outline=(90, 60, 45), width=3)
    # Eyes
    if blink:
        draw.line((cx - 32, cy - 18, cx - 12, cy - 18), fill=(30, 30, 30), width=4)
        draw.line((cx + 12, cy - 18, cx + 32, cy - 18), fill=(30, 30, 30), width=4)
    else:
        draw.ellipse((cx - 32, cy - 26, cx - 12, cy - 10), fill=(255, 255, 255), outline=(20, 20, 20), width=2)
        draw.ellipse((cx - 25, cy - 22, cx - 19, cy - 14), fill=(20, 20, 20))
        draw.ellipse((cx + 12, cy - 26, cx + 32, cy - 10), fill=(255, 255, 255), outline=(20, 20, 20), width=2)
        draw.ellipse((cx + 19, cy - 22, cx + 25, cy - 14), fill=(20, 20, 20))

    # Nose
    draw.polygon([(cx, cy - 5), (cx - 8, cy + 16), (cx + 8, cy + 16)], fill=(195, 150, 125))
    # Mouth
    if smile:
        draw.arc((cx - 25, cy + 20, cx + 25, cy + 48), start=10, end=170, fill=(140, 40, 50), width=4)
    else:
        draw.line((cx - 18, cy + 34, cx + 18, cy + 34), fill=(140, 50, 60), width=3)

    return np.asarray(img, dtype=np.uint8)


def _to_b64_jpeg(arr: np.ndarray) -> str:
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("utf-8")


def test_extract_folder_id_formats():
    assert extract_folder_id("https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOp") == "1AbCdEfGhIjKlMnOp"
    assert extract_folder_id("https://drive.google.com/drive/u/0/folders/folder_123?usp=sharing") == "folder_123"
    assert extract_folder_id("https://drive.google.com/folder/d/xyz987_abc") == "xyz987_abc"
    assert extract_folder_id("https://drive.google.com/open?id=openId456") == "openId456"
    with pytest.raises(ValueError):
        extract_folder_id("https://example.com/not-drive")


def test_parse_embedded_folder_html_subfolders_and_images():
    sample_html = """
    <div class="flip-entries">
      <div class="flip-entry" id="entry-sub1">
        <a href="https://drive.google.com/drive/folders/sub123">
          <div class="flip-entry-title">Umesh&#39;s Phone</div>
        </a>
      </div>
      <div class="flip-entry" id="entry-img1">
        <a href="https://drive.google.com/file/d/fileABC/view?usp=drive_web">
          <img src="https://lh3.googleusercontent.com/drive-storage/xyz=s190" />
          <div class="flip-entry-title">IMG_001.JPG</div>
        </a>
      </div>
      <div class="flip-entry" id="entry-raw1">
        <a href="https://drive.google.com/file/d/rawXYZ/view?usp=drive_web">
          <div class="flip-entry-title">IMG_001.ARW</div>
        </a>
      </div>
    </div>
    """
    subfolders, images = _parse_embedded_folder_html(sample_html, "root1", "Wedding")
    assert subfolders == [("sub123", "Wedding / Umesh's Phone")]
    assert len(images) == 1
    assert images[0].file_id == "fileABC"
    assert images[0].name == "IMG_001.JPG"
    assert images[0].folder_path == "Wedding"
    assert images[0].fast_index_url.endswith("=s360")
    assert images[0].preview_lh3_url.endswith("=s1200")


def test_eye_aspect_ratio_open_vs_closed():
    open_eye = [(0, 10), (4, 4), (8, 4), (12, 10), (8, 16), (4, 16)]
    closed_eye = [(0, 10), (4, 9), (8, 9), (12, 10), (8, 11), (4, 11)]
    assert calculate_eye_aspect_ratio(open_eye) > 0.35
    assert calculate_eye_aspect_ratio(closed_eye) < 0.20


def test_antispoof_rejects_static_frames():
    static_frame = _make_synthetic_face_image(seed=10)
    passed, details = analyze_texture_antispoof([static_frame, static_frame.copy(), static_frame.copy()])
    assert passed is False
    assert "Static frames" in details["reason"]


def test_liveness_rejects_static_photo_in_verify():
    static_frame = _make_synthetic_face_image(seed=42)
    result = verify_liveness([static_frame, static_frame.copy()], challenge_type="blink")
    assert result["liveness_passed"] is False


def test_similarity_score_bounds():
    assert compute_similarity_score(0.0) == pytest.approx(1.0)
    assert compute_similarity_score(0.6) == pytest.approx(0.6)
    assert compute_similarity_score(0.3) > 0.6
    assert compute_similarity_score(0.9) < 0.6


@pytest.mark.asyncio
async def test_face_matcher_finds_known_and_rejects_unknown(tmp_path):
    os.environ["USE_LOCAL_DB"] = "true"
    os.environ["LOCAL_DB_PATH"] = str(tmp_path / "test_db.json")
    get_settings.cache_clear()
    await db_manager.connect()

    known_vec = [0.08] * 128
    # Normalize
    norm = float(np.linalg.norm(known_vec))
    known_vec = [x / norm for x in known_vec]

    other_vec = [-x for x in known_vec]
    # Borderline stranger (~0.45 cosine similarity) must be rejected under 90% cutoff
    borderline_vec = known_vec.copy()
    for i in range(35):
        borderline_vec[i] = -borderline_vec[i]

    await db_manager.db.face_embeddings.insert_many(
        [
            {
                "folder_id": "f1",
                "image_url": "https://drive.google.com/file/d/known/view",
                "image_filename": "known.jpg",
                "embedding": known_vec,
                "thumbnail": "",
                "source_type": "google_drive",
            },
            {
                "folder_id": "f1",
                "image_url": "https://drive.google.com/file/d/borderline/view",
                "image_filename": "borderline.jpg",
                "embedding": borderline_vec,
                "thumbnail": "",
                "source_type": "google_drive",
            },
            {
                "folder_id": "f1",
                "image_url": "https://drive.google.com/file/d/other/view",
                "image_filename": "other.jpg",
                "embedding": other_vec,
                "thumbnail": "",
                "source_type": "google_drive",
            },
        ]
    )

    matcher = FaceMatcher(threshold=0.9)
    matches, total = await matcher.find_matches(known_vec)
    assert total == 3
    assert len(matches) == 1
    assert matches[0]["image_filename"] == "known.jpg"
    assert matches[0]["confidence"] == pytest.approx(100.0)


def test_api_admin_and_scan_replay_protection(tmp_path, monkeypatch):
    monkeypatch.setenv("USE_LOCAL_DB", "true")
    monkeypatch.setenv("LOCAL_DB_PATH", str(tmp_path / "api_db.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "test-secret")
    monkeypatch.setenv("ADMIN_GOOGLE_OAUTH_ONLY", "false")
    monkeypatch.setenv("SCAN_RATE_LIMIT_PER_MINUTE", "50")
    monkeypatch.setenv("REQUIRE_EVENT_FOR_SCAN", "false")
    get_settings.cache_clear()

    with TestClient(app) as client:
        # Health check
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        # Protected admin route fails without auth
        assert client.get("/api/admin/folders").status_code == 401

        # Wrong password rejected
        bad_auth = client.post("/api/admin/authenticate", json={"password": "wrong"})
        assert bad_auth.status_code == 401

        # Valid admin auth
        auth_resp = client.post("/api/admin/authenticate", json={"password": "test-secret"})
        assert auth_resp.status_code == 200
        admin_token = auth_resp.json()["session_token"]
        headers = {"Authorization": f"Bearer {admin_token}"}

        # Reject non-image upload
        bad_upload = client.post(
            "/api/admin/index-image",
            headers=headers,
            files={"file": ("evil.txt", b"not an image", "text/plain")},
        )
        assert bad_upload.status_code == 400

        # Initiate public scan
        init_resp = client.post("/api/scan/initiate")
        assert init_resp.status_code == 200
        scan_token = init_resp.json()["session_token"]

        # Submitting selfie before liveness passes must return 403
        sample_img = _to_b64_jpeg(_make_synthetic_face_image(seed=3))
        premature = client.post(
            "/api/scan/submit",
            json={"session_token": scan_token, "selfie_image": sample_img},
        )
        assert premature.status_code == 403

        # Static frames must fail liveness verification
        static_verify = client.post(
            "/api/scan/verify-liveness",
            json={"session_token": scan_token, "video_frames": [sample_img] * 5},
        )
        assert static_verify.status_code == 200
        assert static_verify.json()["liveness_passed"] is False


def test_admin_face_crud_and_full_scan_replay_protection(tmp_path, monkeypatch):
    monkeypatch.setenv("USE_LOCAL_DB", "true")
    monkeypatch.setenv("LOCAL_DB_PATH", str(tmp_path / "full_flow.json"))
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.setenv("ADMIN_PASSWORD", "admin-pass")
    monkeypatch.setenv("ADMIN_GOOGLE_OAUTH_ONLY", "false")
    monkeypatch.setenv("SCAN_RATE_LIMIT_PER_MINUTE", "50")
    monkeypatch.setenv("REQUIRE_EVENT_FOR_SCAN", "false")
    get_settings.cache_clear()

    # Deterministic 128-d vector for mock face detector
    vec = [1.0 / np.sqrt(128.0)] * 128
    monkeypatch.setattr(
        "services.face_recognition.detect_faces_and_embeddings",
        lambda img: [((10, 110, 110, 10), vec, "dGh1bWI=")],
    )
    monkeypatch.setattr(
        "routes.scan.verify_liveness",
        lambda frames, challenge_type="blink": {
            "liveness_passed": True,
            "reason": "Liveness verified",
            "details": {"challenge": challenge_type},
        },
    )

    sample_arr = _make_synthetic_face_image(seed=7)
    buf = io.BytesIO()
    Image.fromarray(sample_arr).save(buf, format="JPEG")
    sample_bytes = buf.getvalue()
    sample_b64 = _to_b64_jpeg(sample_arr)

    with TestClient(app) as client:
        token = client.post("/api/admin/authenticate", json={"password": "admin-pass"}).json()[
            "session_token"
        ]
        headers = {"Authorization": f"Bearer {token}"}

        # Manual image upload indexes 1 face
        upload_resp = client.post(
            "/api/admin/index-image",
            headers=headers,
            files={"file": ("guest.jpg", sample_bytes, "image/jpeg")},
            data={"label": "Guest A"},
        )
        assert upload_resp.status_code == 200
        assert upload_resp.json()["faces_found"] == 1
        folder_id = upload_resp.json()["folder_id"]

        # List & edit face label
        faces = client.get("/api/admin/faces", headers=headers).json()["faces"]
        assert len(faces) == 1
        face_id = faces[0]["id"]
        patch_resp = client.patch(
            f"/api/admin/faces/{face_id}",
            headers=headers,
            json={"label": "Updated Guest"},
        )
        assert patch_resp.status_code == 200

        # Public scan flow succeeds and matches uploaded face
        init_resp = client.post("/api/scan/initiate")
        scan_token = init_resp.json()["session_token"]

        verify_resp = client.post(
            "/api/scan/verify-liveness",
            json={"session_token": scan_token, "video_frames": [sample_b64] * 5},
        )
        assert verify_resp.json()["liveness_passed"] is True

        submit_resp = client.post(
            "/api/scan/submit",
            json={"session_token": scan_token, "selfie_image": sample_b64},
        )
        assert submit_resp.status_code == 200
        matches = submit_resp.json()["matches"]
        assert len(matches) == 1
        assert matches[0]["label"] == "Updated Guest"
        assert matches[0]["confidence"] == pytest.approx(100.0)
        assert matches[0]["download_url"].startswith(f"/api/media/{face_id}/download?exp=")
        assert "&sig=" in matches[0]["download_url"]

        # Unsigned media access and action-swapped tickets must return 403
        assert client.get(f"/api/media/{face_id}").status_code == 403
        assert client.get(f"/api/media/{face_id}/download").status_code == 403
        view_query = matches[0]["preview_url"].split("?", 1)[1]
        assert client.get(f"/api/media/{face_id}/download?{view_query}").status_code == 403
        assert client.get(f"/api/media/{face_id}?exp=1&sig=deadbeef").status_code == 403

        # Direct preview and download endpoints return image bytes with valid signed ticket
        view_resp = client.get(matches[0]["preview_url"])
        assert view_resp.status_code == 200
        assert view_resp.headers["content-type"].startswith("image/")

        dl_resp = client.get(matches[0]["download_url"])
        assert dl_resp.status_code == 200
        assert "attachment" in dl_resp.headers.get("content-disposition", "")

        # Download All (.zip) verifies signed tickets and streams a valid ZIP archive
        from urllib.parse import parse_qs, urlparse
        import zipfile as _zipfile

        dl_query = parse_qs(urlparse(matches[0]["download_url"]).query)
        bad_zip = client.post(
            "/api/media/download-zip",
            json={"items": [{"embedding_id": face_id, "exp": int(dl_query["exp"][0]), "sig": "tampered_sig"}]},
        )
        assert bad_zip.status_code == 403

        zip_resp = client.post(
            "/api/media/download-zip",
            json={
                "items": [
                    {
                        "embedding_id": face_id,
                        "exp": int(dl_query["exp"][0]),
                        "sig": dl_query["sig"][0],
                    }
                ],
                "filename": "my-photos.zip",
            },
        )
        assert zip_resp.status_code == 200
        assert zip_resp.headers["content-type"] == "application/zip"
        with _zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
            names = zf.namelist()
            assert len(names) == 1
            assert len(zf.read(names[0])) > 100

        # Admin scan returns matches with signed download URL and works with bearer auth
        admin_scan_resp = client.post(
            "/api/admin/scan",
            headers=headers,
            json={"selfie_image": sample_b64, "check_liveness": False},
        )
        assert admin_scan_resp.status_code == 200
        admin_matches = admin_scan_resp.json()["matches"]
        assert len(admin_matches) == 1
        assert admin_matches[0]["download_url"].startswith(f"/api/media/{face_id}/download?exp=")

        # Replay attempt with same scan_token must fail with 409
        replay_resp = client.post(
            "/api/scan/submit",
            json={"session_token": scan_token, "selfie_image": sample_b64},
        )
        assert replay_resp.status_code == 409

        # Cleanup face and folder
        assert client.delete(f"/api/admin/faces/{face_id}", headers=headers).status_code == 200
        assert client.delete(f"/api/admin/folders/{folder_id}", headers=headers).status_code == 200


def test_event_creation_scoping_and_deletion(tmp_path, monkeypatch):
    monkeypatch.setenv("USE_LOCAL_DB", "true")
    monkeypatch.setenv("LOCAL_DB_PATH", str(tmp_path / "event_flow.json"))
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.setenv("ADMIN_PASSWORD", "admin-pass")
    monkeypatch.setenv("ADMIN_GOOGLE_OAUTH_ONLY", "false")
    get_settings.cache_clear()

    vec = [1.0 / np.sqrt(128.0)] * 128
    monkeypatch.setattr(
        "services.face_recognition.detect_faces_and_embeddings",
        lambda img, thumb_size=(120, 120): [((10, 110, 110, 10), vec, "dGh1bWI=")],
    )

    sample_arr = _make_synthetic_face_image(seed=11)
    buf = io.BytesIO()
    Image.fromarray(sample_arr).save(buf, format="JPEG")
    sample_bytes = buf.getvalue()
    sample_b64 = _to_b64_jpeg(sample_arr)

    with TestClient(app) as client:
        token = client.post("/api/admin/authenticate", json={"password": "admin-pass"}).json()[
            "session_token"
        ]
        headers = {"Authorization": f"Bearer {token}"}

        ev1 = client.post(
            "/api/admin/events",
            headers=headers,
            json={"name": "Wedding Day", "event_date": "2026-12-14", "creator_name": "Darshan"},
        )
        assert ev1.status_code == 200
        ev1_id = ev1.json()["event"]["id"]
        ev1_key = ev1.json()["event"]["share_token"]

        ev2 = client.post(
            "/api/admin/events",
            headers=headers,
            json={"name": "Reception", "event_date": "2026-12-15", "creator_name": "Darshan"},
        )
        ev2_id = ev2.json()["event"]["id"]

        # Public event info endpoint works for QR / share landing with share_token
        pub_ev = client.get(f"/api/scan/event/{ev1_id}", params={"k": ev1_key})
        assert pub_ev.status_code == 200
        assert pub_ev.json()["name"] == "Wedding Day"

        # Upload portrait only into Event 1
        up = client.post(
            "/api/admin/index-image",
            headers=headers,
            files={"file": ("vip.jpg", sample_bytes, "image/jpeg")},
            data={"label": "VIP", "event_id": ev1_id},
        )
        assert up.status_code == 200

        # Scan scoped to Event 1 finds 1 match; Event 2 finds 0 matches
        scan1 = client.post(
            "/api/admin/scan",
            headers=headers,
            json={"selfie_image": sample_b64, "event_id": ev1_id},
        )
        assert len(scan1.json()["matches"]) == 1

        scan2 = client.post(
            "/api/admin/scan",
            headers=headers,
            json={"selfie_image": sample_b64, "event_id": ev2_id},
        )
        assert len(scan2.json()["matches"]) == 0

        # Soft-delete Event 1 moves it to 24h Recently Deleted and disables public QR scanning
        del_soft = client.delete(f"/api/admin/events/{ev1_id}", headers=headers)
        assert del_soft.status_code == 200
        assert del_soft.json()["soft_deleted"] is True

        ev_data = client.get("/api/admin/events", headers=headers).json()
        assert [e["id"] for e in ev_data["events"]] == [ev2_id]
        assert [e["id"] for e in ev_data["deleted_events"]] == [ev1_id]
        assert ev_data["deleted_events"][0]["remaining_seconds"] > 0
        assert client.get(f"/api/scan/event/{ev1_id}", params={"k": ev1_key}).status_code == 404

        # Restore Event 1 within 24h brings back active event, QR scan, and indexed face
        assert client.post(f"/api/admin/events/{ev1_id}/restore", headers=headers).status_code == 200
        ev_data2 = client.get("/api/admin/events", headers=headers).json()
        assert {e["id"] for e in ev_data2["events"]} == {ev1_id, ev2_id}
        assert ev_data2["deleted_events"] == []
        assert client.get(f"/api/scan/event/{ev1_id}", params={"k": ev1_key}).status_code == 200

        # Permanent delete removes Event 1 immediately
        del_perm = client.delete(
            f"/api/admin/events/{ev1_id}", params={"permanent": "true"}, headers=headers
        )
        assert del_perm.status_code == 200
        assert del_perm.json()["soft_deleted"] is False
        assert del_perm.json()["deleted_faces"] == 1
        assert (
            client.post(f"/api/admin/events/{ev1_id}/restore", headers=headers).status_code == 404
        )

        # Simulate expired 24h trash on Event 2 and verify auto-purge removes it
        from datetime import timedelta
        from services.db import db_manager, to_object_id, utc_now

        assert client.delete(f"/api/admin/events/{ev2_id}", headers=headers).status_code == 200
        client.portal.call(
            lambda: db_manager.db.events.update_one(
                {"_id": to_object_id(ev2_id)},
                {"$set": {"purge_after": utc_now() - timedelta(minutes=1)}},
            )
        )
        assert client.post(f"/api/admin/events/{ev2_id}/restore", headers=headers).status_code == 410
        ev_data3 = client.get("/api/admin/events", headers=headers).json()
        assert ev_data3["events"] == []
        assert ev_data3["deleted_events"] == []


def test_scan_rate_limiter_enforced(tmp_path, monkeypatch):
    monkeypatch.setenv("USE_LOCAL_DB", "true")
    monkeypatch.setenv("LOCAL_DB_PATH", str(tmp_path / "rate.json"))
    monkeypatch.setenv("SCAN_RATE_LIMIT_PER_MINUTE", "2")
    monkeypatch.setenv("REQUIRE_EVENT_FOR_SCAN", "false")
    get_settings.cache_clear()

    from routes import scan as scan_routes
    scan_routes._rate_buckets.clear()

    with TestClient(app) as client:
        assert client.post("/api/scan/initiate").status_code == 200
        assert client.post("/api/scan/initiate").status_code == 200
        assert client.post("/api/scan/initiate").status_code == 429


def test_google_oauth_only_admin_auth(tmp_path, monkeypatch):
    monkeypatch.setenv("USE_LOCAL_DB", "true")
    monkeypatch.setenv("LOCAL_DB_PATH", str(tmp_path / "oauth_flow.json"))
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client-id.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("ADMIN_ALLOWED_EMAILS", "darshanbadgujar35@gmail.com")
    monkeypatch.setenv("ADMIN_GOOGLE_OAUTH_ONLY", "true")
    get_settings.cache_clear()

    class _DummyResp:
        status_code = 200
        text = "ok"

        def json(self):
            return {"id_token": "mock-id-token"}

    async def _fake_post(self, url, data=None, **kwargs):
        return _DummyResp()

    monkeypatch.setattr("routes.admin.httpx.AsyncClient.post", _fake_post)

    verified_payload = {
        "email": "stranger@example.com",
        "email_verified": True,
        "name": "Stranger",
        "picture": "https://example.com/p.png",
    }
    monkeypatch.setattr(
        "routes.admin.google_id_token.verify_oauth2_token",
        lambda token, req, audience: dict(verified_payload),
    )

    with TestClient(app) as client:
        # Auth config reflects Google OAuth Only
        cfg = client.get("/api/admin/auth/config")
        assert cfg.status_code == 200
        assert cfg.json() == {"google_oauth_enabled": True, "google_oauth_only": True}

        # Passphrase endpoint blocked in Google OAuth Only mode
        pw_resp = client.post("/api/admin/authenticate", json={"password": "anything"})
        assert pw_resp.status_code == 403

        # Untrusted redirect URI rejected
        bad_start = client.get(
            "/api/admin/auth/google/start",
            params={"redirect_uri": "https://evil.example.com/admin"},
        )
        assert bad_start.status_code == 400

        # Start OAuth for trusted localhost origin
        redirect_uri = "https://localhost:5173/admin"
        start1 = client.get("/api/admin/auth/google/start", params={"redirect_uri": redirect_uri})
        assert start1.status_code == 200
        state1 = start1.json()["state"]
        assert "accounts.google.com" in start1.json()["auth_url"]

        # Disallowed email returns 403
        denied = client.post(
            "/api/admin/auth/google/callback",
            json={"code": "auth-code-1", "state": state1, "redirect_uri": redirect_uri},
        )
        assert denied.status_code == 403

        # Allowed email succeeds and /api/admin/me returns profile
        verified_payload["email"] = "darshanbadgujar35@gmail.com"
        verified_payload["name"] = "Darshan"
        start2 = client.get("/api/admin/auth/google/start", params={"redirect_uri": redirect_uri})
        state2 = start2.json()["state"]

        ok = client.post(
            "/api/admin/auth/google/callback",
            json={"code": "auth-code-2", "state": state2, "redirect_uri": redirect_uri},
        )
        assert ok.status_code == 200
        token = ok.json()["session_token"]
        assert ok.json()["admin"]["email"] == "darshanbadgujar35@gmail.com"

        me = client.get("/api/admin/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200
        assert me.json()["email"] == "darshanbadgujar35@gmail.com"
        assert me.json()["auth_method"] == "google_oauth"

        # Fix 3: DB stores hashed token (not plaintext), logout revokes it immediately, and re-login works
        import hashlib
        from services.db import db_manager

        raw_lookup = client.portal.call(
            lambda: db_manager.db.admin_sessions.find_one({"session_token": token})
        )
        assert raw_lookup is None
        hashed = hashlib.sha256(token.encode("utf-8")).hexdigest()
        hashed_lookup = client.portal.call(
            lambda: db_manager.db.admin_sessions.find_one({"session_token": hashed})
        )
        assert hashed_lookup is not None

        assert client.post("/api/admin/logout", headers={"Authorization": f"Bearer {token}"}).status_code == 200
        assert client.get("/api/admin/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401

        start3 = client.get("/api/admin/auth/google/start", params={"redirect_uri": redirect_uri})
        relogin = client.post(
            "/api/admin/auth/google/callback",
            json={"code": "auth-code-3", "state": start3.json()["state"], "redirect_uri": redirect_uri},
        )
        assert relogin.status_code == 200
        new_token = relogin.json()["session_token"]
        assert new_token != token
        assert client.get("/api/admin/me", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200


def test_fifo_scan_queue_and_cdn_media_redirect(tmp_path, monkeypatch):
    import concurrent.futures
    import time

    monkeypatch.setenv("USE_LOCAL_DB", "true")
    monkeypatch.setenv("LOCAL_DB_PATH", str(tmp_path / "queue_cdn.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "admin-pass")
    monkeypatch.setenv("ADMIN_GOOGLE_OAUTH_ONLY", "false")
    monkeypatch.setenv("SCAN_RATE_LIMIT_PER_MINUTE", "300")
    monkeypatch.setenv("MAX_CONCURRENT_SCANS", "1")
    monkeypatch.setenv("MAX_SCAN_QUEUE_SIZE", "50")
    monkeypatch.setenv("REQUIRE_EVENT_FOR_SCAN", "false")
    get_settings.cache_clear()

    from routes import scan as scan_routes
    scan_routes._rate_buckets.clear()
    scan_routes._active_scan_count = 0
    scan_routes._scan_fifo_queue.clear()

    vec = [1.0 / np.sqrt(128.0)] * 128
    monkeypatch.setattr(
        "services.face_recognition.detect_faces_and_embeddings",
        lambda img, thumb_size=(120, 120): [((10, 110, 110, 10), vec, "dGh1bWI=")],
    )
    monkeypatch.setattr(
        "routes.scan.verify_liveness",
        lambda frames, challenge_type="blink": {
            "liveness_passed": True,
            "reason": "Liveness verified",
            "details": {"challenge": challenge_type},
        },
    )

    def _slow_extract(self, image_rgb):
        time.sleep(0.35)
        return vec

    monkeypatch.setattr("services.face_recognition.FaceMatcher.extract_selfie_embedding", _slow_extract)

    sample_b64 = _to_b64_jpeg(_make_synthetic_face_image(seed=21))

    with TestClient(app) as client:
        # Insert a Drive face doc with preview_lh3_url to verify CDN 307 redirect
        from services.db import db_manager, utc_now

        async def _seed_drive_face():
            res = await db_manager.db.face_embeddings.insert_one(
                {
                    "folder_id": "drive-folder-1",
                    "image_url": "https://drive.google.com/file/d/fake_id/view",
                    "image_filename": "concert.jpg",
                    "drive_file_id": "fake_id",
                    "preview_lh3_url": "https://lh3.googleusercontent.com/drive-storage/expired_tok=s1200",
                    "embedding": vec,
                    "thumbnail": "dGh1bWI=",
                    "source_type": "google_drive",
                    "created_at": utc_now(),
                }
            )
            return str(res.inserted_id)

        eid = client.portal.call(_seed_drive_face)

        # Unsigned media access blocked (403); signed preview redirects straight to Google CDN
        assert client.get(f"/api/media/{eid}", follow_redirects=False).status_code == 403
        from utils.media_auth import sign_media_path

        signed_preview = sign_media_path(eid, for_download=False)
        media_resp = client.get(signed_preview, follow_redirects=False)
        assert media_resp.status_code == 307
        assert media_resp.headers["location"] == "https://lh3.googleusercontent.com/d/fake_id=s1200"
        assert "max-age=1200" in media_resp.headers.get("cache-control", "")

        # Prepare 3 verified scan sessions (also exercising CF-Connecting-IP header)
        tokens = []
        for idx in range(3):
            init_r = client.post(
                "/api/scan/initiate",
                headers={"CF-Connecting-IP": f"203.0.113.{10 + idx}"},
            )
            assert init_r.status_code == 200
            tok = init_r.json()["session_token"]
            ver_r = client.post(
                "/api/scan/verify-liveness",
                json={"session_token": tok, "video_frames": [sample_b64] * 5},
            )
            assert ver_r.json()["liveness_passed"] is True
            tokens.append(tok)

        # Launch Request 0 slightly ahead so it occupies the single concurrent slot;
        # Requests 1 & 2 enter the strict FIFO queue in order.
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            f0 = pool.submit(
                client.post,
                "/api/scan/submit",
                json={"session_token": tokens[0], "selfie_image": sample_b64},
            )
            time.sleep(0.08)
            f1 = pool.submit(
                client.post,
                "/api/scan/submit",
                json={"session_token": tokens[1], "selfie_image": sample_b64},
            )
            time.sleep(0.03)
            f2 = pool.submit(
                client.post,
                "/api/scan/submit",
                json={"session_token": tokens[2], "selfie_image": sample_b64},
            )
            r0, r1, r2 = f0.result(), f1.result(), f2.result()

        assert r0.status_code == 200
        assert r0.json()["status"] == "complete"
        assert r1.status_code == 200
        assert r1.json()["status"] == "queued"
        assert r1.json()["queue_position"] == 1
        assert r2.status_code == 200
        assert r2.json()["status"] == "queued"
        assert r2.json()["queue_position"] == 2

        # Poll FIFO-queued tokens until both complete and assert replay protection after completion
        for queued_tok in (tokens[1], tokens[2]):
            final_data = None
            for _ in range(30):
                poll_r = client.get(f"/api/scan/result/{queued_tok}")
                assert poll_r.status_code == 200
                if poll_r.json()["status"] == "complete":
                    final_data = poll_r.json()
                    break
                time.sleep(0.1)
            assert final_data is not None
            assert len(final_data["matches"]) == 1
            # Replay blocked once result is collected
            assert client.get(f"/api/scan/result/{queued_tok}").status_code == 409


def test_sync_new_preserves_faces_and_skips_existing_files(tmp_path, monkeypatch):
    import time

    monkeypatch.setenv("USE_LOCAL_DB", "true")
    monkeypatch.setenv("LOCAL_DB_PATH", str(tmp_path / "sync_new.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "admin-pass")
    monkeypatch.setenv("ADMIN_GOOGLE_OAUTH_ONLY", "false")
    get_settings.cache_clear()

    from services.db import db_manager, utc_now
    from services.google_drive import DriveImageFile

    vec = [1.0 / np.sqrt(128.0)] * 128
    monkeypatch.setattr(
        "services.face_recognition.detect_faces_and_embeddings",
        lambda img, thumb_size=(120, 120): [((10, 110, 110, 10), vec, "dGh1bWI=")],
    )

    sample_arr = _make_synthetic_face_image(seed=31)
    buf = io.BytesIO()
    Image.fromarray(sample_arr).save(buf, format="JPEG")
    sample_bytes = buf.getvalue()

    downloaded_ids: list[str] = []

    async def _fake_folder_info(self, folder_id):
        return {
            "folder_name": "Concert Album",
            "folder_url": f"https://drive.google.com/drive/folders/{folder_id}",
        }

    async def _fake_list_images(self, folder_id, root_name="", on_progress=None):
        return [
            DriveImageFile(
                file_id="old_face_1",
                name="old.jpg",
                mime_type="image/jpeg",
                web_view_link="https://drive.google.com/file/d/old_face_1/view",
                download_url="https://example.com/old.jpg",
                preview_lh3_url="https://lh3.googleusercontent.com/d/old_face_1=s1200",
            ),
            DriveImageFile(
                file_id="zero_face_1",
                name="stage.jpg",
                mime_type="image/jpeg",
                web_view_link="https://drive.google.com/file/d/zero_face_1/view",
                download_url="https://example.com/stage.jpg",
                preview_lh3_url="https://lh3.googleusercontent.com/d/zero_face_1=s1200",
            ),
            DriveImageFile(
                file_id="new_face_2",
                name="new.jpg",
                mime_type="image/jpeg",
                web_view_link="https://drive.google.com/file/d/new_face_2/view",
                download_url="https://example.com/new.jpg",
                preview_lh3_url="https://lh3.googleusercontent.com/d/new_face_2=s1200",
            ),
        ]

    async def _fake_download(self, image_file, client=None, prefer_fast=False):
        downloaded_ids.append(image_file.file_id)
        return sample_bytes

    monkeypatch.setattr("services.google_drive.GoogleDriveService.get_folder_info", _fake_folder_info)
    monkeypatch.setattr("services.google_drive.GoogleDriveService.list_folder_images", _fake_list_images)
    monkeypatch.setattr("services.google_drive.GoogleDriveService.download_image_bytes", _fake_download)

    with TestClient(app) as client:
        token = client.post("/api/admin/authenticate", json={"password": "admin-pass"}).json()[
            "session_token"
        ]
        headers = {"Authorization": f"Bearer {token}"}

        async def _seed():
            f_res = await db_manager.db.indexed_folders.insert_one(
                {
                    "source_type": "google_drive",
                    "drive_url": "https://drive.google.com/drive/folders/concert123",
                    "drive_folder_id": "concert123",
                    "drive_folder_name": "Concert Album",
                    "status": "complete",
                    "image_count": 2,
                    "processed_images": 2,
                    "face_count": 1,
                    "scanned_file_ids": ["old_face_1", "zero_face_1"],
                    "created_at": utc_now(),
                }
            )
            fid = str(f_res.inserted_id)
            await db_manager.db.face_embeddings.insert_one(
                {
                    "folder_id": fid,
                    "image_url": "https://drive.google.com/file/d/old_face_1/view",
                    "image_filename": "old.jpg",
                    "drive_file_id": "old_face_1",
                    "preview_lh3_url": "https://lh3.googleusercontent.com/d/old_face_1=s1200",
                    "embedding": vec,
                    "thumbnail": "dGh1bWI=",
                    "source_type": "google_drive",
                    "created_at": utc_now(),
                }
            )
            return fid

        folder_id = client.portal.call(_seed)

        # Configure Auto-Sync interval
        auto_resp = client.patch(
            f"/api/admin/folders/{folder_id}/auto-sync",
            headers=headers,
            json={"auto_sync_minutes": 15},
        )
        assert auto_resp.status_code == 200
        assert auto_resp.json()["auto_sync_minutes"] == 15

        # Trigger non-destructive Sync New
        sync_resp = client.post(
            f"/api/admin/folders/{folder_id}/reindex?mode=sync_new",
            headers=headers,
        )
        assert sync_resp.status_code == 200

        # Wait for background sync job to complete
        folder_data = None
        for _ in range(30):
            flist = client.get("/api/admin/folders", headers=headers).json()["folders"]
            folder_data = next(f for f in flist if f["id"] == folder_id)
            if folder_data["status"] == "complete":
                break
            time.sleep(0.1)

        assert folder_data is not None
        assert folder_data["status"] == "complete"
        assert folder_data["auto_sync_minutes"] == 15
        assert folder_data["image_count"] == 3
        assert folder_data["face_count"] == 2
        # Only new_face_2 should have been downloaded; old_face_1 and zero_face_1 were skipped
        assert downloaded_ids == ["new_face_2"]


def test_security_fixes_allowlist_event_scope_and_liveness(tmp_path, monkeypatch):
    monkeypatch.setenv("USE_LOCAL_DB", "true")
    monkeypatch.setenv("LOCAL_DB_PATH", str(tmp_path / "sec_fixes.json"))
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client-id.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("ADMIN_ALLOWED_EMAILS", "")
    monkeypatch.setenv("ADMIN_GOOGLE_OAUTH_ONLY", "true")
    monkeypatch.setenv("REQUIRE_EVENT_FOR_SCAN", "true")
    get_settings.cache_clear()

    class _DummyResp:
        status_code = 200
        text = "ok"

        def json(self):
            return {"id_token": "mock-id-token"}

    async def _fake_post(self, url, data=None, **kwargs):
        return _DummyResp()

    monkeypatch.setattr("routes.admin.httpx.AsyncClient.post", _fake_post)
    monkeypatch.setattr(
        "routes.admin.google_id_token.verify_oauth2_token",
        lambda token, req, audience: {
            "email": "anyone@gmail.com",
            "email_verified": True,
            "name": "Anyone",
        },
    )

    with TestClient(app) as client:
        # Fix 2: Empty ADMIN_ALLOWED_EMAILS fails closed (403)
        start = client.get(
            "/api/admin/auth/google/start",
            params={"redirect_uri": "https://localhost:5173/admin"},
        )
        cb = client.post(
            "/api/admin/auth/google/callback",
            json={
                "code": "code-1",
                "state": start.json()["state"],
                "redirect_uri": "https://localhost:5173/admin",
            },
        )
        assert cb.status_code == 403

        # Now allow admin and test Fix 5 & Fix 8
        monkeypatch.setenv("ADMIN_ALLOWED_EMAILS", "darshanbadgujar35@gmail.com")
        get_settings.cache_clear()
        start2 = client.get(
            "/api/admin/auth/google/start",
            params={"redirect_uri": "https://localhost:5173/admin"},
        )
        monkeypatch.setattr(
            "routes.admin.google_id_token.verify_oauth2_token",
            lambda token, req, audience: {
                "email": "darshanbadgujar35@gmail.com",
                "email_verified": True,
                "name": "Darshan",
            },
        )
        login = client.post(
            "/api/admin/auth/google/callback",
            json={
                "code": "code-2",
                "state": start2.json()["state"],
                "redirect_uri": "https://localhost:5173/admin",
            },
        )
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['session_token']}"}

        ev = client.post(
            "/api/admin/events",
            headers=headers,
            json={"name": "Private Gala", "event_date": "2026-12-20", "creator_name": "Darshan"},
        ).json()["event"]
        ev_id = ev["id"]
        share_token = ev["share_token"]

        # Fix 5: Public scan blocked without event_id or without valid share_token
        assert client.post("/api/scan/initiate").status_code == 403
        assert client.post("/api/scan/initiate", params={"event_id": ev_id}).status_code == 403
        assert (
            client.post("/api/scan/initiate", params={"event_id": ev_id, "k": "wrong"}).status_code
            == 403
        )
        assert client.get(f"/api/scan/event/{ev_id}").status_code == 403

        # Valid event_id + share_token works
        assert (
            client.get(f"/api/scan/event/{ev_id}", params={"k": share_token}).status_code == 200
        )
        ok_init = client.post(
            "/api/scan/initiate", params={"event_id": ev_id, "k": share_token}
        )
        assert ok_init.status_code == 200
        scan_token = ok_init.json()["session_token"]

        # Fix 8: Fewer than 5 video frames rejected (422)
        sample_img = _to_b64_jpeg(_make_synthetic_face_image(seed=55))
        too_few = client.post(
            "/api/scan/verify-liveness",
            json={"session_token": scan_token, "video_frames": [sample_img, sample_img]},
        )
        assert too_few.status_code == 422

        # Direct antispoof rejects fewer than 5 varied frames too
        varied = [_make_synthetic_face_image(seed=60 + i) for i in range(4)]
        ok_tex, tex_info = analyze_texture_antispoof(varied)
        assert ok_tex is False
        assert "at least 5" in tex_info["reason"]


@pytest.mark.asyncio
async def test_multi_frame_and_anchor_expansion_recall(tmp_path):
    os.environ["USE_LOCAL_DB"] = "true"
    os.environ["LOCAL_DB_PATH"] = str(tmp_path / "anchor_exp.json")
    get_settings.cache_clear()
    await db_manager.connect()

    # Orthonormal basis vectors in 128-d space
    e1 = np.zeros(128, dtype=np.float32)
    e1[0] = 1.0
    e2 = np.zeros(128, dtype=np.float32)
    e2[1] = 1.0
    e3 = np.zeros(128, dtype=np.float32)
    e3[2] = 1.0

    def _unit(v: np.ndarray) -> list[float]:
        return (v / np.linalg.norm(v)).astype(float).tolist()

    # Webcam pose 1 = e1; Anchor DSLR photo = cos 0.85 with e1 + slight candid component e2
    anchor_vec = _unit(0.85 * e1 + 0.5268 * e2)
    # Candid smiling/side DSLR photo: cos 0.48 with live webcam e1 (below 0.54!),
    # yet cos ~0.82 with anchor DSLR shot (recovered cleanly by anchor expansion!)
    candid_vec = _unit(0.48 * e1 + 0.78 * e2 + 0.40 * e3)
    # Random stranger: cos 0.45 with e1, cos ~0.38 with anchor (rejected!)
    stranger_vec = _unit(0.45 * e1 + 0.893 * e3)

    await db_manager.db.face_embeddings.insert_many(
        [
            {
                "folder_id": "f_exp",
                "image_url": "https://drive.google.com/file/d/anchor1/view",
                "image_filename": "anchor.jpg",
                "embedding": anchor_vec,
                "thumbnail": "",
                "source_type": "google_drive",
            },
            {
                "folder_id": "f_exp",
                "image_url": "https://drive.google.com/file/d/candid1/view",
                "image_filename": "candid.jpg",
                "embedding": candid_vec,
                "thumbnail": "",
                "source_type": "google_drive",
            },
            {
                "folder_id": "f_exp",
                "image_url": "https://drive.google.com/file/d/stranger1/view",
                "image_filename": "stranger.jpg",
                "embedding": stranger_vec,
                "thumbnail": "",
                "source_type": "google_drive",
            },
        ]
    )

    matcher = FaceMatcher(threshold=0.9)
    matches, total = await matcher.find_matches_multi([e1.tolist()])
    assert total == 3
    matched_names = {m["image_filename"] for m in matches}
    assert matched_names == {"anchor.jpg", "candid.jpg"}
    assert "stranger.jpg" not in matched_names


def test_no_face_decor_photos_tracked_and_listed(tmp_path, monkeypatch):
    import time
    from services.google_drive import DriveImageFile

    monkeypatch.setenv("USE_LOCAL_DB", "true")
    monkeypatch.setenv("LOCAL_DB_PATH", str(tmp_path / "no_face.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "admin-pass")
    monkeypatch.setenv("ADMIN_GOOGLE_OAUTH_ONLY", "false")
    get_settings.cache_clear()

    vec = [1.0 / np.sqrt(128.0)] * 128

    sample_arr = _make_synthetic_face_image(seed=71)
    buf = io.BytesIO()
    Image.fromarray(sample_arr).save(buf, format="JPEG")
    sample_bytes = buf.getvalue()

    decor_arr = np.full((120, 120, 3), 240, dtype=np.uint8)
    decor_buf = io.BytesIO()
    Image.fromarray(decor_arr).save(decor_buf, format="JPEG")
    decor_bytes = decor_buf.getvalue()

    # Deterministic: bright blank decor image -> 0 faces; portrait image -> 1 face
    def _fake_detect(img, thumb_size=(120, 120)):
        if float(np.mean(img)) > 220.0:
            return []
        return [((10, 110, 110, 10), vec, "dGh1bWI=")]

    monkeypatch.setattr("services.face_recognition.detect_faces_and_embeddings", _fake_detect)

    async def _fake_folder_info(self, folder_id):
        return {
            "folder_name": "Decor Mix",
            "folder_url": f"https://drive.google.com/drive/folders/{folder_id}",
        }

    async def _fake_list_images(self, folder_id, root_name="", on_progress=None):
        return [
            DriveImageFile(
                file_id="p1",
                name="guest1.jpg",
                mime_type="image/jpeg",
                web_view_link="https://drive.google.com/file/d/p1/view",
                download_url="https://example.com/p1.jpg",
            ),
            DriveImageFile(
                file_id="p2",
                name="guest2.jpg",
                mime_type="image/jpeg",
                web_view_link="https://drive.google.com/file/d/p2/view",
                download_url="https://example.com/p2.jpg",
            ),
            DriveImageFile(
                file_id="decor1",
                name="mandap_decor.jpg",
                mime_type="image/jpeg",
                web_view_link="https://drive.google.com/file/d/decor1/view",
                download_url="https://example.com/decor1.jpg",
            ),
        ]

    async def _fake_download(self, image_file, client=None, prefer_fast=False):
        return decor_bytes if image_file.file_id == "decor1" else sample_bytes

    monkeypatch.setattr("services.google_drive.GoogleDriveService.get_folder_info", _fake_folder_info)
    monkeypatch.setattr("services.google_drive.GoogleDriveService.list_folder_images", _fake_list_images)
    monkeypatch.setattr("services.google_drive.GoogleDriveService.download_image_bytes", _fake_download)

    with TestClient(app) as client:
        token = client.post("/api/admin/authenticate", json={"password": "admin-pass"}).json()[
            "session_token"
        ]
        headers = {"Authorization": f"Bearer {token}"}

        ev = client.post(
            "/api/admin/events",
            headers=headers,
            json={"name": "Day 1", "event_date": "2026-12-23", "creator_name": "DSB"},
        ).json()["event"]
        ev_id = ev["id"]

        idx_resp = client.post(
            "/api/admin/index-folder",
            headers=headers,
            json={"drive_url": "https://drive.google.com/drive/folders/mix123", "event_id": ev_id},
        )
        assert idx_resp.status_code == 200
        job_id = idx_resp.json()["job_id"]

        folder_data = None
        for _ in range(30):
            fdata = client.get("/api/admin/folders", params={"event_id": ev_id}, headers=headers).json()
            folder_data = next(f for f in fdata["folders"] if f["id"] == job_id)
            if folder_data["status"] == "complete":
                break
            time.sleep(0.1)

        assert folder_data is not None
        assert folder_data["status"] == "complete"
        assert folder_data["image_count"] == 3
        assert folder_data["face_count"] == 2
        assert folder_data["no_face_count"] == 1

        nf = client.get("/api/admin/no-face-photos", params={"event_id": ev_id}, headers=headers).json()
        assert nf["total"] == 1
        assert len(nf["photos"]) == 1
        assert nf["photos"][0]["image_filename"] == "mandap_decor.jpg"
        assert "&sig=" in nf["photos"][0]["download_url"]

        photo_id = nf["photos"][0]["id"]
        assert client.delete(f"/api/admin/no-face-photos/{photo_id}", headers=headers).status_code == 200
        nf_after = client.get("/api/admin/no-face-photos", params={"event_id": ev_id}, headers=headers).json()
        assert nf_after["total"] == 0


def test_no_face_filter_rejects_human_photos(tmp_path, monkeypatch):
    import asyncio
    import time
    from services.db import db_manager, to_object_id, utc_now
    from services.face_recognition import has_human_presence
    from services.google_drive import DriveImageFile

    monkeypatch.setenv("USE_LOCAL_DB", "true")
    monkeypatch.setenv("LOCAL_DB_PATH", str(tmp_path / "filter_humans.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "admin-pass")
    monkeypatch.setenv("ADMIN_GOOGLE_OAUTH_ONLY", "false")
    get_settings.cache_clear()

    # Pure uniform decor image must not trigger human detection
    pure_decor = np.full((180, 240, 3), 235, dtype=np.uint8)
    assert has_human_presence(pure_decor) is False

    # Synthetic bytes for a pure decor shot vs a partial-human (0 indexed faces) shot
    decor_buf = io.BytesIO()
    Image.fromarray(pure_decor).save(decor_buf, format="JPEG")
    decor_bytes = decor_buf.getvalue()

    human_arr = np.full((180, 240, 3), 40, dtype=np.uint8)
    human_buf = io.BytesIO()
    Image.fromarray(human_arr).save(human_buf, format="JPEG")
    human_bytes = human_buf.getvalue()

    # Neither photo yields primary indexed embeddings, but darker image triggers has_human_presence
    monkeypatch.setattr("services.face_recognition.detect_faces_and_embeddings", lambda img, thumb_size=(120, 120): [])
    monkeypatch.setattr("services.face_recognition.has_human_presence", lambda img: float(np.mean(img)) < 120.0)
    monkeypatch.setattr("routes.admin.has_human_presence", lambda img: float(np.mean(img)) < 120.0)

    async def _fake_folder_info(self, folder_id):
        return {
            "folder_name": "Decor Filter",
            "folder_url": f"https://drive.google.com/drive/folders/{folder_id}",
        }

    async def _fake_list_images(self, folder_id, root_name="", on_progress=None):
        return [
            DriveImageFile(
                file_id="decor_ok",
                name="chandelier_stage.jpg",
                mime_type="image/jpeg",
                web_view_link="https://drive.google.com/file/d/decor_ok/view",
                download_url="https://example.com/decor_ok.jpg",
            ),
            DriveImageFile(
                file_id="human_hidden",
                name="distant_guest.jpg",
                mime_type="image/jpeg",
                web_view_link="https://drive.google.com/file/d/human_hidden/view",
                download_url="https://example.com/human_hidden.jpg",
            ),
        ]

    async def _fake_download(self, image_file, client=None, prefer_fast=False):
        return decor_bytes if image_file.file_id == "decor_ok" else human_bytes

    monkeypatch.setattr("services.google_drive.GoogleDriveService.get_folder_info", _fake_folder_info)
    monkeypatch.setattr("services.google_drive.GoogleDriveService.list_folder_images", _fake_list_images)
    monkeypatch.setattr("services.google_drive.GoogleDriveService.download_image_bytes", _fake_download)

    with TestClient(app) as client:
        token = client.post("/api/admin/authenticate", json={"password": "admin-pass"}).json()[
            "session_token"
        ]
        headers = {"Authorization": f"Bearer {token}"}

        ev = client.post(
            "/api/admin/events",
            headers=headers,
            json={"name": "Decor Test", "event_date": "2026-12-23", "creator_name": "DSB"},
        ).json()["event"]
        ev_id = ev["id"]

        job_id = client.post(
            "/api/admin/index-folder",
            headers=headers,
            json={"drive_url": "https://drive.google.com/drive/folders/flt123", "event_id": ev_id},
        ).json()["job_id"]

        folder_data = None
        for _ in range(30):
            fdata = client.get("/api/admin/folders", params={"event_id": ev_id}, headers=headers).json()
            folder_data = next(f for f in fdata["folders"] if f["id"] == job_id)
            if folder_data["status"] == "complete":
                break
            time.sleep(0.1)

        assert folder_data is not None
        assert folder_data["status"] == "complete"
        # Only chandelier_stage.jpg should enter no_face_photos; distant_guest.jpg must be excluded
        assert folder_data["no_face_count"] == 1
        nf = client.get("/api/admin/no-face-photos", params={"event_id": ev_id}, headers=headers).json()
        assert nf["total"] == 1
        assert nf["photos"][0]["image_filename"] == "chandelier_stage.jpg"

        # Seed a legacy human photo directly via SQLite and verify /filter-humans cleans it out
        legacy_human_path = tmp_path / "legacy_human.jpg"
        legacy_human_path.write_bytes(human_bytes)
        asyncio.run(
            db_manager.db.no_face_photos.insert_one(
                {
                    "folder_id": job_id,
                    "event_id": ev_id,
                    "source_type": "google_drive",
                    "image_url": "https://drive.google.com/file/d/leg/view",
                    "image_filename": "legacy_guest.jpg",
                    "drive_file_id": "leg123",
                    "media_path": str(legacy_human_path),
                    "indexed_at": utc_now(),
                }
            )
        )
        assert client.get("/api/admin/no-face-photos", params={"event_id": ev_id}, headers=headers).json()["total"] == 2

        flt_resp = client.post(
            "/api/admin/no-face-photos/filter-humans",
            params={"event_id": ev_id},
            headers=headers,
        )
        assert flt_resp.status_code == 200
        flt_data = flt_resp.json()
        assert flt_data["removed"] == 1
        assert flt_data["remaining"] == 1

        nf_cleaned = client.get("/api/admin/no-face-photos", params={"event_id": ev_id}, headers=headers).json()
        assert nf_cleaned["total"] == 1
        assert nf_cleaned["photos"][0]["image_filename"] == "chandelier_stage.jpg"







