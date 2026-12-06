from __future__ import annotations

from territory_command_center.osrm_client import OSRMError, get_road_miles_matrix


class FakeResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {
            "code": "Ok",
            "distances": [
                [0.0, 1609.344, 3218.688],
                [1609.344, 0.0, 1609.344],
                [3218.688, 1609.344, 0.0],
            ],
        }


class FakeSession:
    def __init__(self):
        self.calls = 0

    def get(self, url, **kwargs):
        self.calls += 1
        assert url.startswith("https://router.project-osrm.org/table/v1/driving/")
        return FakeResponse()


def test_osrm_matrix_is_https_validated_cached_and_returned_in_miles(tmp_path):
    session = FakeSession()
    points = [(33.0, -112.0), (33.1, -112.1), (33.2, -112.2)]

    first = get_road_miles_matrix(points, cache_dir=tmp_path, session=session)
    second = get_road_miles_matrix(points, cache_dir=tmp_path, session=session)

    assert first == [[0.0, 1.0, 2.0], [1.0, 0.0, 1.0], [2.0, 1.0, 0.0]]
    assert second == first
    assert session.calls == 1
    assert len(list(tmp_path.glob("*.json"))) == 1


def test_osrm_unreachable_leg_is_error_not_free_distance(tmp_path):
    class UnreachableResponse(FakeResponse):
        def json(self):
            return {"code": "Ok", "distances": [[0.0, None], [None, 0.0]]}

    class UnreachableSession:
        @staticmethod
        def get(url, **kwargs):
            return UnreachableResponse()

    try:
        get_road_miles_matrix([(0.0, 0.0), (1.0, 1.0)], cache_dir=tmp_path, session=UnreachableSession())
    except OSRMError as exc:
        assert "unreachable" in str(exc).lower()
    else:
        raise AssertionError("Expected OSRMError")
