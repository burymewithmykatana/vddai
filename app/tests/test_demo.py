from fastapi.testclient import TestClient

from app.main import app


def test_demo_serves_same_origin_shell_and_assets():
    client = TestClient(app)
    shell = client.get("/demo")

    assert shell.status_code == 200
    assert shell.headers["content-type"].startswith("text/html")
    assert shell.headers["cache-control"] == "no-store"
    assert "connect-src 'self'" in shell.headers["content-security-policy"]
    assert "form-action 'none'" in shell.headers["content-security-policy"]
    assert 'href="/demo/assets/demo.css"' in shell.text
    assert 'src="/demo/assets/demo.js"' in shell.text

    script = client.get("/demo/assets/demo.js")
    style = client.get("/demo/assets/demo.css")
    assert script.status_code == 200 and "javascript" in script.headers["content-type"]
    assert style.status_code == 200 and style.headers["content-type"].startswith(
        "text/css"
    )
    assert client.get("/demo/assets/index.html").status_code == 404
    assert client.get("/").json()["docs"] == "/docs"

    documented_paths = client.get("/openapi.json").json()["paths"]
    assert "/models" in documented_paths
    assert "/demo" not in documented_paths
