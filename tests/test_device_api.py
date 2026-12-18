from PIL import Image

from app.models import Device, Room

MAC = "AA:BB:CC:DD:EE:FF"


def test_setup_registers_device(client, db):
    r = client.get("/api/setup", headers={"ID": MAC.lower(), "FW-Version": "1.6.9", "Model": "og"})
    body = r.json()
    assert body["status"] == 200
    assert body["api_key"] and len(body["friendly_id"]) == 6
    # Same MAC again returns the same key.
    again = client.get("/api/setup", headers={"ID": MAC}).json()
    assert again["api_key"] == body["api_key"]


def test_setup_rejects_bad_mac(client):
    assert client.get("/api/setup", headers={"ID": "nope"}).status_code == 404


def test_unknown_token_asks_device_to_reset(client):
    body = client.get("/api/display", headers={"Access-Token": "bogus"}).json()
    assert body["status"] == 500 and body["reset_firmware"] is True


def test_unpaired_device_gets_pairing_screen(client, db):
    key = client.get("/api/setup", headers={"ID": MAC}).json()["api_key"]
    body = client.get("/api/display", headers={"Access-Token": key, "Battery-Voltage": "3.95", "RSSI": "-61"}).json()
    assert body["status"] == 0
    assert body["refresh_rate"] == 60
    img = client.get(body["image_url"].removeprefix("http://testserver"))
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    dev = db.query(Device).one()
    assert dev.battery_percent == 72 and dev.rssi == -61 and dev.last_seen_at is not None


def test_paired_device_gets_room_screen_and_stable_filename(client, db):
    room = Room(name="Orchid", slug="orchid", source_config={})
    db.add(room)
    db.commit()
    key = client.get("/api/setup", headers={"ID": MAC, "Width": "800", "Height": "480"}).json()["api_key"]
    dev = db.query(Device).one()
    dev.room_id = room.id
    db.commit()
    first = client.get("/api/display", headers={"Access-Token": key}).json()
    second = client.get("/api/display", headers={"Access-Token": key}).json()
    assert first["filename"] == second["filename"]  # unchanged image means the device skips the refresh
    assert 60 <= first["refresh_rate"]
    png = client.get(first["image_url"].removeprefix("http://testserver")).content
    import io
    im = Image.open(io.BytesIO(png))
    assert im.size == (800, 480) and im.mode == "1"


def test_log_endpoint(client):
    key = client.get("/api/setup", headers={"ID": MAC}).json()["api_key"]
    r = client.post("/api/log", headers={"Access-Token": key}, content=b'{"logs":[{"message":"hi"}]}')
    assert r.status_code == 200


def test_image_name_is_validated(client):
    assert client.get("/images/..%2Fsecret.png").status_code == 404
