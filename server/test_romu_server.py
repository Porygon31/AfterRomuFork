"""Joue le role du jeu face au serveur. Lancer : python -m unittest discover -s server"""

import asyncio
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import romu_server


def crypt(query):
    """Copie de CXmlMessaging::Crypt (src/xmlmessaging.cpp)."""
    key = (1, 0, 0, 0)
    data = f"{query}&LAVERSION=140".encode("cp1252")
    return "1" + "".join(f"{byte ^ key[i % 4]:02X}" for i, byte in enumerate(data))


class ServerCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "test.db"
        await self.start()

    async def start(self, maps=("romu2", "sniper_2")):
        self.lobby = romu_server.Lobby("127.0.0.1", list(maps), self.db)
        self.servers = await self.lobby.serve(http_port=0, chat_port=0)
        self.http_port, self.chat_port = (s.sockets[0].getsockname()[1] for s in self.servers)

    async def asyncTearDown(self):
        for server in self.servers:
            server.close()
        self.lobby.db.close()

    async def raw(self, path):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.http_port)
        writer.write(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode("ascii"))
        answer = await asyncio.wait_for(reader.read(), 5)
        writer.close()
        head, _, body = answer.partition(b"\r\n\r\n")
        return head.decode("ascii"), body

    async def ask(self, query):
        _, body = await self.raw("/script/romustrike/xml_layer.php?crypt=" + crypt(query))
        body.decode("ascii")
        return ET.fromstring(body)

    async def login(self, name="Bob", password="secret"):
        root = await self.ask(f"method=get_id&LELOGIN={name}&LEPASS={password}&LESOFT=2")
        return int(root.findtext("ID_PLAYER"))

    async def host(self, player, password="secret", game_map="romu2", desc="Salut"):
        root = await self.ask(
            f"method=set_server&LENUM={player}&LEPASS={password}&LESOFT=2&LECOMMENT={game_map}&MAX_PLAYERS=8"
            f"&CFT=1&CLE_TOURNOIS=0&ROUND=0&MD5=abc&DESC={desc}&PRIVEE=0&ARMES=***"
        )
        return int(root.text)

    async def games(self, player, password="secret"):
        return list(await self.ask(
            f"method=get_server&LENUM={player}&LEPASS={password}&LESOFT=2&CLE_TOURNOIS=0&ROUND=0"))


class AccountTest(ServerCase):
    async def test_unknown_login_creates_an_account_that_works_again(self):
        first = await self.login()
        self.assertGreater(first, 0)
        self.assertEqual(await self.login(), first)

    async def test_wrong_password_is_refused(self):
        await self.login()
        self.assertEqual(await self.login(password="wrong"), 0)

    async def test_login_ignores_case(self):
        self.assertEqual(await self.login("Bob"), await self.login("bOB"))

    async def test_invalid_names_are_refused(self):
        for name in ("", "a" * 16, "<b>", "a b"):
            self.assertEqual(await self.login(name), 0, name)

    async def test_empty_password_is_refused(self):
        self.assertEqual(await self.login(password=""), 0)

    async def test_password_is_not_stored_in_clear(self):
        await self.login(password="secret")
        self.assertNotIn(b"secret", self.db.read_bytes())

    async def test_player_info(self):
        player = await self.login()
        info = await self.ask(f"method=info_joueur&LENUM={player}&LEPASS=secret&LAMAC=00-11")
        expected = {"NAME": "Bob", "ERROR": "0", "VALIDE": "1", "IS_OP": "0", "SCORE": "0", "ROMUCHAT": "127.0.0.1"}
        self.assertEqual({tag: info.findtext(tag) for tag in expected}, expected)

    async def test_player_info_with_wrong_password_is_an_error(self):
        player = await self.login()
        info = await self.ask(f"method=info_joueur&LENUM={player}&LEPASS=wrong&LAMAC=00-11")
        self.assertEqual(info.findtext("ERROR"), "1")
        self.assertIsNone(info.find("NAME"))

    async def test_score_survives_a_restart(self):
        player = await self.login()
        await self.ask(f"method=score_plus&LENUM={player}&LEPASS=secret&LESCORE=42&LAPARTIE=1&KILLER=3")
        await self.asyncTearDown()
        await self.start()
        info = await self.ask(f"method=info_joueur&LENUM={player}&LEPASS=secret&LAMAC=00-11")
        self.assertEqual(info.findtext("SCORE"), "42")
        self.assertIn("Bob 42", info.findtext("STATS"))

    async def test_score_needs_the_right_password(self):
        player = await self.login()
        await self.ask(f"method=score_plus&LENUM={player}&LEPASS=wrong&LESCORE=42&LAPARTIE=1&KILLER=3")
        info = await self.ask(f"method=info_joueur&LENUM={player}&LEPASS=secret&LAMAC=00-11")
        self.assertEqual(info.findtext("SCORE"), "0")


class GameListTest(ServerCase):
    async def test_hosted_game_is_seen_by_another_player(self):
        bob, eve = await self.login("Bob"), await self.login("Eve")
        game_id = await self.host(bob)
        self.assertGreater(game_id, 0)
        (game,) = await self.games(eve)
        self.assertEqual(game.attrib, {"IP": "127.0.0.1", "SERVERID": str(game_id), "PLAYERID": str(bob)})
        self.assertEqual(game.findtext("NOM"), "Bob")
        self.assertEqual(game.findtext("MAP"), "romu2")
        self.assertIn("romu2", game.findtext("COMMENT"))
        self.assertEqual(game.findtext("DESC"), "Salut")
        self.assertEqual(game.findtext("MD5"), "abc")
        self.assertIsNotNone(game.find("VERSION"))
        joined = await self.ask(f"method=joinserver&LENUM={eve}&LEPASS=secret&LESOFT=2&SERVERID={game_id}")
        self.assertEqual(joined.text, str(game_id))

    async def test_host_closes_his_game(self):
        bob = await self.login()
        game_id = await self.host(bob)
        await self.ask(f"method=delete_server&LENUM={bob}&LEPASS=secret&CLE_SERVEUR={game_id}")
        self.assertEqual(await self.games(bob), [])

    async def test_new_game_replaces_the_previous_one(self):
        bob = await self.login()
        await self.host(bob)
        second = await self.host(bob, game_map="sniper_2")
        self.assertEqual([g.get("SERVERID") for g in await self.games(bob)], [str(second)])

    async def test_nobody_else_can_close_a_game(self):
        bob, eve = await self.login("Bob"), await self.login("Eve")
        game_id = await self.host(bob)
        await self.ask(f"method=delete_server&LENUM={eve}&LEPASS=secret&CLE_SERVEUR={game_id}")
        self.assertEqual(len(await self.games(bob)), 1)

    async def test_wrong_password_cannot_host_or_list(self):
        bob = await self.login()
        self.assertEqual(await self.host(bob, password="wrong"), 0)
        await self.host(bob)
        self.assertEqual(await self.games(bob, password="wrong"), [])

    async def test_oversized_fields_are_cut(self):
        bob = await self.login()
        await self.host(bob, game_map="m" * 300, desc="d" * 300)
        (game,) = await self.games(bob)
        self.assertEqual(len(game.findtext("MAP")), 40)
        self.assertLessEqual(len(game.findtext("COMMENT")), 60)
        self.assertEqual(len(game.findtext("DESC")), 100)

    async def test_control_characters_do_not_break_the_list(self):
        bob = await self.login()
        await self.host(bob, desc="a\x01b<c>")
        (game,) = await self.games(bob)
        self.assertEqual(game.findtext("DESC"), "ab<c>")


class ContentTest(ServerCase):
    async def test_map_list(self):
        bob = await self.login()
        maps = await self.ask(f"method=get_map&LENUM={bob}&LEPASS=secret&LESOFT=2")
        self.assertEqual([m.findtext("NAME") for m in maps], ["romu2", "sniper_2"])
        self.assertEqual([m.findtext("WADMD5") for m in maps], ["", ""])
        self.assertEqual([m.findtext("BSPMD5") for m in maps], ["", ""])

    async def test_music_list_is_never_empty(self):
        bob = await self.login()
        (music,) = await self.ask(f"method=get_mp3&LENUM={bob}&LEPASS=secret&LESOFT=2")
        self.assertEqual((music.findtext("NAME"), music.findtext("ID")), ("vito_1", "1"))

    async def test_long_texts_fit_in_the_game(self):
        for i in range(12):
            player = await self.login(f"joueur_numero_{i}"[:15])
            await self.ask(f"method=score_plus&LENUM={player}&LEPASS=secret&LESCORE={2 * 10**9 + i}&LAPARTIE=1")
        info = await self.ask(f"method=info_joueur&LENUM={player}&LEPASS=secret&LAMAC=00-11")
        for tag in ("PANEL", "STATS", "SCROLL"):
            self.assertLessEqual(len(info.findtext(tag)), 400, tag)

    async def test_invalid_requests_get_an_empty_document(self):
        page = "/script/romustrike/xml_layer.php"
        for path in ("/", page, page + "?crypt=", page + "?crypt=1ZZ", page + "?crypt=123",
                     page + "?crypt=" + crypt("method=get_tournois&LENUM=1&LEPASS=x"),
                     page + "?crypt=" + crypt("method=score_plus&LENUM=abc&LEPASS=x&LESCORE=zz")):
            _, body = await self.raw(path)
            root = ET.fromstring(body)
            self.assertEqual((root.tag, len(root), root.text), ("root", 0, None), path)

    async def test_invalid_number_does_not_break_a_valid_player(self):
        bob = await self.login()
        for value in ("zz", "", "9" * 30):
            await self.ask(f"method=score_plus&LENUM={bob}&LEPASS=secret&LESCORE={value}&LAPARTIE=1")
        info = await self.ask(f"method=info_joueur&LENUM={bob}&LEPASS=secret&LAMAC=00-11")
        self.assertEqual(info.findtext("SCORE"), "0")

    async def test_replies_are_never_cached(self):
        head, _ = await self.raw("/")
        self.assertIn("200 OK", head)
        self.assertIn("Cache-Control: no-store", head)


class MapsFileTest(unittest.TestCase):
    def read(self, data):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "maps.txt"
            path.write_bytes(data)
            return romu_server.read_maps(path)

    def test_every_windows_encoding_and_wad_suffix(self):
        for encoding in ("ascii", "utf-8-sig", "utf-16"):
            data = "romu2.wad\r\nsniper_2\r\n\r\nROMU3.WAD\r\n".encode(encoding)
            self.assertEqual(self.read(data), ["romu2", "sniper_2", "ROMU3"], encoding)

    def test_game_limits(self):
        maps = self.read("\n".join(f"map{i}" for i in range(150)).encode())
        self.assertEqual(len(maps), 100)
        self.assertEqual(self.read(b"m" * 41), [])


if __name__ == "__main__":
    unittest.main()
