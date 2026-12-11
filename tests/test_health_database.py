"""/health says the database is down when it is."""

from app.db.deps import get_db
from app.main import app


def test_health_is_ok_with_a_database(client):
    assert client.get("/health/").json() == {"status": "ok"}


def test_health_is_503_when_the_database_does_not_answer(client):
    class Broken:
        def execute(self, *_):
            raise ConnectionError("no database")

    app.dependency_overrides[get_db] = lambda: Broken()
    assert client.get("/health/").status_code == 503
