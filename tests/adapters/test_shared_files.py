import json

import pytest
from requests import Response

from globee.adapters.gmail import Gmail
from globee.adapters.shared_files import LinkClosed, SharedFiles, free_path, safe_name

DRIVE = "https://drive.google.com/file/d/abcdefghijk123/view"
DROPBOX = "https://www.dropbox.com/scl/fi/aa/a.mp4?rlkey=k&dl=0"


class FakeSession:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def get(self, url, timeout, params=None, stream=False, allow_redirects=True):
        self.calls.append((url, params))
        status, body, headers, final = self.answers.pop(0)
        response = Response()
        response.status_code, response.url = status, final or url
        response._content = (
            body if isinstance(body, bytes) else json.dumps(body).encode()
        )
        response._content_consumed = True  # 열린 연결이 없다
        response.headers.update(headers)
        return response


def answer(body, status=200, headers=None, final=None):
    return status, body, headers or {}, final


def media(name):
    return name.endswith((".mp4", ".mp3"))


def test_drive_file(tmp_path):
    google = FakeSession(
        answer({"id": "abcdefghijk123", "name": "회의.mp4", "mimeType": "video/mp4"}),
        answer(b"data"),
    )
    [path] = SharedFiles(lambda: google, None).download(DRIVE, tmp_path, media)
    assert (path.name, path.read_bytes()) == ("회의.mp4", b"data")


def test_drive_folder_takes_only_media(tmp_path):
    folder = "application/vnd.google-apps.folder"
    google = FakeSession(
        answer({"id": "abcdefghijk123", "name": "자료", "mimeType": folder}),
        answer({"files": [{"id": "1", "name": "a.mp3"}, {"id": "2", "name": "b.pdf"}]}),
        answer(b"sound"),
    )
    link = "https://drive.google.com/drive/folders/abcdefghijk123"
    found = SharedFiles(lambda: google, None).download(link, tmp_path, media)
    assert [p.name for p in found] == ["a.mp3"]


def test_drive_folder_reads_every_page():
    folder = "application/vnd.google-apps.folder"
    google = FakeSession(
        answer({"id": "abcdefghijk123", "name": "자료", "mimeType": folder}),
        answer({"files": [{"id": "1", "name": "a.mp3"}], "nextPageToken": "T2"}),
        answer({"files": [{"id": "2", "name": "b.mp3"}]}),
    )
    link = "https://drive.google.com/drive/folders/abcdefghijk123"
    assert SharedFiles(lambda: google, None).names(link) == ["a.mp3", "b.mp3"]
    assert "pageToken" not in google.calls[1][1]
    assert google.calls[2][1]["pageToken"] == "T2"


@pytest.mark.parametrize("name", ["CON.mp4", "nul.wav", "COM1.mp3", "aux.a.mp4"])
def test_windows_device_names_are_changed(name):
    assert safe_name(name) == f"_{name}"
    assert safe_name("Conference.mp4") == "Conference.mp4"


def test_names_without_downloading():
    google = FakeSession(
        answer({"id": "abcdefghijk123", "name": "회의.mp4"}), answer({}, 404)
    )
    shared = SharedFiles(lambda: google, None)  # Dropbox에는 접속하지 않는다
    assert shared.names(DRIVE) == ["회의.mp4"]
    assert shared.names(DRIVE) is None
    assert shared.names(DROPBOX) == ["a.mp4"]
    assert shared.names("https://www.dropbox.com/scl/fo/aa/bb?rlkey=k") is None


def test_closed_drive_link(tmp_path):
    google = FakeSession(answer({}, 404))
    with pytest.raises(LinkClosed):
        SharedFiles(lambda: google, None).download(DRIVE, tmp_path, media)


def test_dropbox_asks_for_the_file_itself(tmp_path):
    name = "attachment; filename*=UTF-8''%ED%9A%8C%EC%9D%98.mp4"
    final = "https://uc1.dl.dropboxusercontent.com/x"
    web = FakeSession(
        answer(b"", 302, {"Location": final}),
        answer(b"data", headers={"Content-Disposition": name}),
    )
    [path] = SharedFiles(None, web).download(DROPBOX, tmp_path, media)
    assert path.name == "회의.mp4"
    assert web.calls[0][0].endswith("rlkey=k&dl=1")
    assert web.calls[1][0] == final


@pytest.mark.parametrize("link", [DROPBOX, "https://bigfile.mail.naver.com/d?fid=1"])
@pytest.mark.parametrize(
    "to",
    [
        "http://127.0.0.1:8000/x",
        "https://192.168.0.1/x",
        "https://evil.example/x",
        "http://www.dropbox.com/x",
        "https://www.dropbox.com:8443/x",
        "https://dropbox.com.evil.example/x",
    ],
)
def test_never_follows_a_link_out_of_the_service(tmp_path, link, to):
    web = FakeSession(answer(b"", 302, {"Location": to}))
    with pytest.raises(LinkClosed):
        SharedFiles(None, web).download(link, tmp_path, media)
    assert len(web.calls) == 1  # 넘겨준 주소에는 접속하지 않는다


def test_gives_up_on_endless_redirects(tmp_path):
    web = FakeSession(*[answer(b"", 302, {"Location": DROPBOX})] * 9)
    with pytest.raises(LinkClosed):
        SharedFiles(None, web).download(DROPBOX, tmp_path, media)


@pytest.mark.parametrize(
    "bad",
    [
        answer(b"<html>", headers={"Content-Type": "text/html; charset=utf-8"}),
        answer(b"", 404),
    ],
)
def test_dropbox_page_is_not_a_file(tmp_path, bad):
    with pytest.raises(LinkClosed):
        SharedFiles(None, FakeSession(bad)).download(DROPBOX, tmp_path, media)
    assert not list(tmp_path.iterdir())


NAVER = "https://bigfile.mail.naver.com/download?fid=abc123"


def test_naver_big_attachment(tmp_path):
    name = "attachment; filename*=UTF-8''%ED%9A%8C%EC%9D%98.mp4"
    headers = {"Content-Type": "doesn/matter", "Content-Disposition": name}
    web = FakeSession(answer(b"data", headers=headers))
    files = SharedFiles(None, web)
    assert files.names(NAVER) is None and not web.calls  # 받기 전에는 접속하지 않는다
    [path] = files.download(NAVER, tmp_path, media)
    assert (path.name, path.read_bytes()) == ("회의.mp4", b"data")


@pytest.mark.parametrize(
    "bad", [answer(b"x"), answer(b"<html>", headers={"Content-Type": "text/html"})]
)
def test_expired_naver_link(tmp_path, bad):
    with pytest.raises(LinkClosed):
        SharedFiles(None, FakeSession(bad)).download(NAVER, tmp_path, media)


def test_names_stay_inside_the_folder(tmp_path):
    assert "/" not in safe_name("../../a.mp4") and "\\" not in safe_name("..\\a.mp4")
    assert safe_name("가" * 300 + ".mp4").endswith(".mp4")
    (tmp_path / "a.mp4").touch()
    assert free_path(tmp_path, "a.mp4").name == "a (2).mp4"


def test_gmail_reads_nested_parts(tmp_path):
    body = "7JWI64WV"  # 안녕
    payload = {
        "headers": [
            {"name": "From", "value": "Kim <Kim@Corp.com>"},
            {"name": "Subject", "value": "번역"},
        ],
        "parts": [
            {
                "mimeType": "multipart/alternative",
                "parts": [
                    {"mimeType": "text/plain", "filename": "", "body": {"data": body}},
                ],
            },
            {"filename": "a.mp4", "body": {"attachmentId": "A1"}},
            {"filename": "small.mp3", "body": {"data": body}},
        ],
    }
    gmail = Gmail(FakeSession(answer({"payload": payload}), answer({"data": body})))
    mail = gmail.read("m1")
    assert (mail.sender, mail.subject, mail.text) == ("kim@corp.com", "번역", "안녕")
    big, small = mail.attachments
    assert (big.name, big.id, small.name) == ("a.mp4", "A1", "small.mp3")
    for one in (big, small):  # 작은 파일은 다시 묻지 않고 바로 저장한다
        gmail.download("m1", one, tmp_path / one.name)
        assert (tmp_path / one.name).read_text(encoding="utf-8") == "안녕"
    assert len(gmail.session.calls) == 2
