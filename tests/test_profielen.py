"""Meerdere profielen: één scan, per profiel een eigen oordeel, geheugen en Telegram-groep."""

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import yaml

from woningzoeker.filters import Filter
from woningzoeker.model import Woning
from woningzoeker.profielen import laad_profielen

MAP = Path(__file__).resolve().parent.parent
CFG = yaml.safe_load((MAP / "config.yaml").read_text(encoding="utf-8"))

# een werkende broer die alleen gaat wonen (voorbeeld, geen echte gegevens)
BROER = {
    "naam": "broer",
    "chat_id": "-100222",
    "zoeken": {"budget": {1: 2600}, "min_slaapkamers": 1, "min_kamers": 2, "min_m2": 30},
    "huurtoeslag": {"per_maand": 0},
    "eisen": {"studenten": False, "delers": False, "garantsteller": False, "huurtoeslag": False, "personen": 1},
}
VULLING = " Lichte woning met een ruime woonkamer, open keuken en badkamer met inloopdouche." * 5


class Laden(unittest.TestCase):
    def test_zonder_profielen_alleen_het_hoofdprofiel(self):
        (p,) = laad_profielen(CFG, "", "-100111")
        self.assertTrue(p.hoofd)
        self.assertIsNone(p.sleutel)
        self.assertEqual(p.chat_id, "-100111")
        self.assertIs(p.cfg, CFG)

    def test_eigen_instellingen_over_config_heen(self):
        tekst = yaml.safe_dump({"profielen": [{"naam": "wij"}, BROER, {**BROER, "naam": "oud", "actief": False}]})
        hoofd, broer = laad_profielen(CFG, tekst, "-100111")
        self.assertEqual((hoofd.naam, hoofd.chat_id, hoofd.hoofd), ("wij", "-100111", True))  # chat uit TELEGRAM_CHAT_ID
        self.assertEqual((broer.sleutel, broer.chat_id), ("broer", "-100222"))
        self.assertEqual(broer.cfg["zoeken"]["budget"], {1: 2600})
        self.assertEqual(broer.cfg["zoeken"]["wijken"], CFG["zoeken"]["wijken"])  # niet opgegeven = uit config.yaml
        self.assertEqual(CFG["huurtoeslag"]["per_maand"], 525)  # config zelf blijft onaangeroerd

    def test_fouten(self):
        with self.assertRaisesRegex(ValueError, "chat_id"):
            laad_profielen(CFG, yaml.safe_dump([{"naam": "wij"}, {"naam": "broer"}]), "-100111")
        with self.assertRaisesRegex(ValueError, "twee keer"):
            laad_profielen(CFG, yaml.safe_dump([BROER, BROER]), "")

    def test_onleesbare_profielen_hoofdprofiel_draait_door_zonder_inhoud_in_het_logboek(self):
        from woningzoeker.__main__ import profielen_laden

        with mock.patch.dict("os.environ", {"PROFIELEN": "- naam: x\n  chat_id: [geheim", "TELEGRAM_CHAT_ID": "-100111"}):
            profielen, fout = profielen_laden(CFG)
        self.assertEqual([p.naam for p in profielen], ["standaard"])
        self.assertIn("YAML", fout)
        self.assertNotIn("geheim", fout)


class FilterVoorEenPersoon(unittest.TestCase):
    def test_budget_en_eisen(self):
        cfg = yaml.safe_load(yaml.safe_dump(laad_profielen(CFG, yaml.safe_dump([{"naam": "wij"}, BROER]), "-1")[1].cfg))
        f = Filter(cfg)
        w = Woning(bron="X", id="1", url="u", prijs=1800, slaapkamers=1, m2=40, plaats="Amsterdam", max_personen=1,
                   omschrijving="Suitable for 1 person. No students.")
        self.assertIsNone(f.basis(w))
        self.assertIsNone(f.tekst(w))
        self.assertTrue(f.basis(Woning(bron="X", id="2", url="u", prijs=2700, slaapkamers=2, m2=60)).startswith("te duur"))
        # voor het hoofdprofiel (2 personen, studenten) valt dezelfde woning af
        hoofd = Filter(CFG)
        self.assertEqual(hoofd.basis(w), "1 slaapkamer(s)")


class Scan(unittest.TestCase):
    def setUp(self):
        from woningzoeker.__main__ import Zoeker
        from woningzoeker.opslag import Opslag

        self.teksten = {
            "A": "No students. Working professionals only." + VULLING,
            "B": "Suitable for 1 person." + VULLING,
            "C": "Studenten welkom, delers toegestaan." + VULLING,
        }
        teksten = self.teksten

        class Bron:
            naam, interval_minuten = "Testmakelaar", 0

            def zoek(self, web):
                return [Woning(bron=self.naam, id="A", url="https://test.nl/a", straat="Kerkstraat", huisnummer="1", prijs=2400, slaapkamers=2, m2=70, plaats="Amsterdam"),
                        Woning(bron=self.naam, id="B", url="https://test.nl/b", straat="Leliegracht", huisnummer="2", prijs=1800, slaapkamers=1, m2=45, plaats="Amsterdam"),
                        Woning(bron=self.naam, id="C", url="https://test.nl/c", straat="Prinsengracht", huisnummer="3", prijs=2500, slaapkamers=2, m2=70, plaats="Amsterdam")]

            def gezond(self, woningen):
                return True

            def details(self, web, w):
                w.omschrijving = teksten[w.id]

        class Locatie:
            def bepaal(self, w):
                return ["Grachtengordel-West"], "Grachtengordel-West"

        class Melder:
            def __init__(self):
                self.woningen, self.teksten, self.correcties = [], [], []

            def woning(self, w, cfg):
                self.woningen.append(w.id)

            def tekst(self, t):
                self.teksten.append(t)

            def correctie(self, titel, prijs, bron, url, reden):
                self.correcties.append((titel, reden))

        cfg = dict(CFG, makelaarbeleid={})
        self.bron = Bron()
        self.Melder = Melder
        z = Zoeker.__new__(Zoeker)
        z.cfg, z.web, z.locatie, z.token, z.profiel_fout = cfg, None, Locatie(), None, ""
        z.opslag = Opslag(Path(tempfile.mkdtemp()) / "t.db")
        z.profielen = laad_profielen(cfg, yaml.safe_dump([{"naam": "wij"}, BROER]), "-100111")
        z.melder, z.melders = Melder(), {"broer": Melder()}
        self.z = z

    def scan(self):
        with mock.patch("woningzoeker.__main__.maak_bronnen", return_value=[self.bron]):
            self.z.scan()

    def test_ieder_profiel_eigen_meldingen_en_geheugen(self):
        z = self.z
        self.scan()
        self.assertEqual(z.melder.woningen, ["C"])  # A: geen studenten, B: 1 slaapkamer
        self.assertEqual(z.melders["broer"].woningen, ["B", "A", "C"])  # goedkoopste eerst
        self.assertTrue(any(t.startswith("👋") for t in z.melders["broer"].teksten))  # welkom, eenmalig
        self.assertEqual(z.opslag.meta_haal("teller")["gemeld"], {"wij": 1, "broer": 3})
        # hoofdprofiel staat zoals altijd in 'gezien', de broer in 'meldingen'
        self.assertEqual(z.opslag.db.execute("SELECT COUNT(*) FROM gezien WHERE gemeld = 1").fetchone()[0], 1)
        self.assertEqual(z.opslag.per_profiel(), [("broer", 3, 3)])

        self.scan()  # niets nieuw: niemand krijgt iets dubbel
        self.assertEqual(z.melder.woningen, ["C"])
        self.assertEqual(z.melders["broer"].woningen, ["B", "A", "C"])
        self.assertEqual(sum(t.startswith("👋") for t in z.melders["broer"].teksten), 1)

    def test_nieuw_profiel_haalt_de_afgelopen_48_uur_in(self):
        z = self.z
        self.scan()
        z.profielen = laad_profielen(z.cfg, yaml.safe_dump([{"naam": "wij"}, BROER, {**BROER, "naam": "zus", "chat_id": "-100333"}]), "-100111")
        z.melders["zus"] = self.Melder()
        self.scan()
        self.assertEqual(z.melders["zus"].woningen, ["B", "A", "C"])
        self.assertEqual(z.melder.woningen, ["C"])  # de anderen niet nog eens
        self.assertEqual(z.melders["broer"].woningen, ["B", "A", "C"])

    def test_correctie_alleen_voor_wie_het_raakt(self):
        z = self.z
        self.scan()
        tijd = (datetime.now() - timedelta(hours=2.1)).isoformat()
        z.opslag.db.execute("UPDATE gezien SET tijd = ?", (tijd,))
        z.opslag.db.execute("UPDATE meldingen SET tijd = ?", (tijd,))
        self.teksten["C"] = "Prinsengracht 3. No sharers." + VULLING
        self.teksten["A"] = "Kerkstraat 1. Not available for 2 people, single occupancy only." + VULLING
        self.teksten["B"] = "Leliegracht 2. Short stay, max 3 months." + VULLING
        z._herlees({p.sleutel: Filter(p.cfg) for p in z.profielen}, droog=False)
        self.assertEqual(z.melder.correcties, [("Prinsengracht 3", "tekst: 'No sharers'")])
        # broer woont alleen: delen en '1 persoon' maken niet uit, short stay wel
        self.assertEqual(z.melders["broer"].correcties, [("Leliegracht 2", "tekst: 'Short stay'")])
        stand = dict(z.opslag.db.execute("SELECT sleutel, herlezen FROM meldingen WHERE profiel = 'broer'").fetchall())
        self.assertEqual(stand, {"Testmakelaar:A": 1, "Testmakelaar:B": 3, "Testmakelaar:C": 1})


class Opmaak(unittest.TestCase):
    def test_bedrag_per_persoon_volgens_het_profiel(self):
        from woningzoeker.telegram import opmaak

        w = Woning(bron="X", id="1", url="u", straat="Kerkstraat", prijs=2525, slaapkamers=2)
        self.assertIn("p.p. met 2", opmaak(w, CFG))
        broer = laad_profielen(CFG, yaml.safe_dump([{"naam": "wij"}, BROER]), "-1")[1]
        self.assertNotIn("p.p.", opmaak(w, broer.cfg))


if __name__ == "__main__":
    unittest.main()
