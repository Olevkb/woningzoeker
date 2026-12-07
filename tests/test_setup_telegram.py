"""Groep koppelen met setup_telegram.py (zonder internet)."""

import contextlib
import io
import unittest
from unittest import mock

import setup_telegram as s


class Groep(unittest.TestCase):
    def kies(self, updates, overslaan=()):
        def api(token, methode, **params):
            return {"getMe": {"result": {"username": "bot"}}, "getUpdates": {"result": updates}}[methode]

        gekozen = []
        with mock.patch.object(s, "api", api), mock.patch.object(s, "lees_env", lambda: {"TELEGRAM_BOT_TOKEN": "x"}), \
                contextlib.redirect_stdout(io.StringIO()):
            s.groep(lambda token, chat: gekozen.append(chat["id"]), overslaan=overslaan)
        return gekozen

    def test_supergroep_na_alleen_lezen(self):
        # 7 dec 2026: rechten aangepast → Telegram maakte er een supergroep van, met dezelfde naam
        oud = {"id": -5, "type": "group", "title": "Huis X"}
        nieuw = {"id": -1005, "type": "supergroup", "title": "Huis X"}
        updates = [
            {"update_id": 1, "my_chat_member": {"chat": oud, "new_chat_member": {"status": "member"}}},
            {"update_id": 2, "message": {"chat": nieuw, "migrate_from_chat_id": -5}},
            {"update_id": 3, "message": {"chat": oud, "migrate_to_chat_id": -1005}},
            {"update_id": 4, "my_chat_member": {"chat": nieuw, "new_chat_member": {"status": "administrator"}}},
            {"update_id": 5, "message": {"chat": {"id": -9, "type": "group", "title": "Hoofd"}}},
        ]
        self.assertEqual(self.kies(updates, overslaan=["-9"]), [-1005])

    def test_bot_uit_de_groep_gezet(self):
        a = {"id": -1, "type": "group", "title": "A"}
        b = {"id": -2, "type": "group", "title": "B"}
        updates = [
            {"update_id": 1, "message": {"chat": a}},
            {"update_id": 2, "my_chat_member": {"chat": a, "new_chat_member": {"status": "left"}}},
            {"update_id": 3, "message": {"chat": b}},
        ]
        self.assertEqual(self.kies(updates), [-2])


if __name__ == "__main__":
    unittest.main()
