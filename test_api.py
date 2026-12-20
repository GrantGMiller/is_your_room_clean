import unittest

from flask import Flask

import api
from app_types import Application
from ring.user import RingUser


class FakePerson(dict):
    def __init__(self, person_id, name, nintendo_time=0, undone=0):
        super().__init__(
            id=person_id,
            name=name,
            nintendo_time=nintendo_time,
            owner_id=7,
        )
        self.undone = undone

    def get_number_of_undone_chores(self):
        return self.undone

    def ui_safe(self):
        return {
            "id": self["id"],
            "name": self["name"],
            "nintendo_time": self["nintendo_time"],
        }


class FakeRingUser:
    def get_ring_user(self):
        return self


class FakeDatabase:
    def __init__(self, api_key="valid-key"):
        self.api_key = api_key
        self.ring_user = FakeRingUser()

    def FindOne(self, table, **filters):
        if table is RingUser and filters.get("api_key") == self.api_key:
            return self.ring_user
        return None


class ChoresApiTests(unittest.TestCase):
    def setUp(self):
        self.app:Application = Flask(__name__)
        self.app.db = FakeDatabase()
        self.person = FakePerson(
            person_id=12,
            name="Alex",
            nintendo_time=30,
            undone=3,
        )
        self.app.get_all_user_persons = lambda: [self.person]
        self.app.get_person = (
            lambda person_id: self.person
            if person_id in ("12", 12)
            else None
        )
        api.setup(self.app)
        self.client = self.app.test_client()

    def authenticated_headers(self, api_key="valid-key"):
        return {"X-API-KEY": api_key}

    def test_get_chores_persons_requires_api_key(self):
        response = self.client.get("/api/chores/persons")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json, {"error": "no user found"})

    def test_get_chores_persons_rejects_unknown_api_key(self):
        response = self.client.get(
            "/api/chores/persons",
            headers=self.authenticated_headers("unknown-key"),
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json, {"error": "no user found"})

    def test_get_chores_persons_returns_ui_safe_persons(self):
        response = self.client.get(
            "/api/chores/persons",
            headers=self.authenticated_headers(),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json,
            [
                {
                    "id": 12,
                    "name": "Alex",
                    "nintendo_time": 30,
                }
            ],
        )

    def test_get_remaining_chores_returns_count(self):
        response = self.client.get(
            "/api/chores/remaining_chores/12",
            headers=self.authenticated_headers(),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json,
            {
                "number_of_undone_chores": 3,
                "person_id": "12",
            },
        )

    def test_get_remaining_chores_returns_not_found_for_unknown_person(self):
        response = self.client.get(
            "/api/chores/remaining_chores/999",
            headers=self.authenticated_headers(),
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json, {"error": "no person found"})

    def test_redeem_game_time_updates_person(self):
        response = self.client.post(
            "/api/chores/redeem_game_time/12",
            headers=self.authenticated_headers(),
            data={"amount_of_time_to_redeem": "10"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["amount_of_time_redeemed"], 10)
        self.assertEqual(response.json["person"]["nintendo_time"], 20)
        self.assertEqual(self.person["nintendo_time"], 20)

    def test_redeem_game_time_requires_valid_user(self):
        response = self.client.post(
            "/api/chores/redeem_game_time/12",
            headers=self.authenticated_headers("unknown-key"),
            data={"amount_of_time_to_redeem": "10"},
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json, {"error": "no user found"})

    def test_redeem_game_time_returns_not_found_for_unknown_person(self):
        response = self.client.post(
            "/api/chores/redeem_game_time/999",
            headers=self.authenticated_headers(),
            data={"amount_of_time_to_redeem": "10"},
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json, {"error": "no person found"})


if __name__ == "__main__":
    unittest.main()
