import io


def upload(client, jpeg):
    """POST an image to /upload and return the new capture id."""
    resp = client.post("/upload", data={"image": (io.BytesIO(jpeg), "tray.jpg")},
                       content_type="multipart/form-data")
    assert resp.status_code == 302, resp.get_data(as_text=True)
    return int(resp.headers["Location"].rstrip("/").rsplit("/", 1)[1])


def analyse(client, capture_id, mask_conf="0.40"):
    """Run the full pipeline on a capture through the gallery endpoint."""
    resp = client.post("/pipeline/run", data={"capture_ids": [str(capture_id)], "mask_conf": mask_conf})
    assert resp.status_code == 302
    return capture_id
