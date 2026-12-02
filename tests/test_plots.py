from app.db import connect


def test_toggle_plot_off_and_on(client):
    resp = client.post("/plots/2/in-use", data={"in_use": "0"})
    assert resp.status_code == 302
    db = connect(client.application.config["DB_PATH"])
    assert db.execute("SELECT in_use FROM plots WHERE slot = 2").fetchone()[0] == 0
    assert "Empty" in client.get("/").get_data(as_text=True)

    client.post("/plots/2/in-use", data={"in_use": "1"})
    assert db.execute("SELECT in_use FROM plots WHERE slot = 2").fetchone()[0] == 1


def test_toggle_rejects_bad_input(client):
    assert client.post("/plots/9/in-use", data={"in_use": "1"}).status_code == 404
    assert client.post("/plots/1/in-use", data={"in_use": "maybe"}).status_code == 400
