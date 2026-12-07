"""Geheugen van de zoeker: welke advertenties al gezien/gemeld zijn, plus een cache van wijk-opzoekingen."""

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from .model import Woning


class Opslag:
    def __init__(self, pad: Path):
        pad.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(pad)
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS gezien (
                sleutel TEXT PRIMARY KEY,
                dubbel TEXT,
                gemeld INTEGER NOT NULL,
                reden TEXT,
                url TEXT,
                tijd TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS gezien_dubbel ON gezien(dubbel);
            CREATE TABLE IF NOT EXISTS geo (
                sleutel TEXT PRIMARY KEY,
                data TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS meta (
                sleutel TEXT PRIMARY KEY,
                waarde TEXT
            );
            """
        )
        kolommen = {r[1] for r in self.db.execute("PRAGMA table_info(gezien)")}
        for kolom, soort in (("adres", "TEXT"), ("bron", "TEXT"), ("prijs", "INTEGER"), ("postcode", "TEXT"),
                             ("titel", "TEXT"), ("herlezen", "INTEGER")):  # toegevoegd na de eerste versie
            if kolom not in kolommen:
                self.db.execute(f"ALTER TABLE gezien ADD COLUMN {kolom} {soort}")
        self.db.execute("CREATE INDEX IF NOT EXISTS gezien_adres ON gezien(adres)")
        self.db.commit()

    def is_leeg(self) -> bool:
        return self.db.execute("SELECT 1 FROM gezien LIMIT 1").fetchone() is None

    def is_gezien(self, sleutel: str) -> bool:
        return self.db.execute("SELECT 1 FROM gezien WHERE sleutel = ?", (sleutel,)).fetchone() is not None

    def opnieuw_bekijken(self, w: Woning) -> tuple[bool, int | None]:
        """(moet bekeken worden, vorige prijs). Nieuw → ja; prijs omlaag → ja, met de oude prijs erbij."""
        rij = self.db.execute("SELECT gemeld, prijs FROM gezien WHERE sleutel = ?", (w.sleutel,)).fetchone()
        if rij is None:
            return True, None
        gemeld, vorige = rij
        if vorige is None:  # opgeslagen voordat prijzen bewaard werden: eenmalig opnieuw, tenzij al gemeld
            return not gemeld, None
        if w.prijs and w.prijs < vorige:
            return True, vorige
        return False, None

    def _zelfde_woning(self, w: Woning, dagen: int) -> tuple[str, list]:
        """Zoekvoorwaarde voor dezelfde woning op een andere site; zie Woning.zelfde_woning."""
        grens = (datetime.now() - timedelta(days=dagen)).isoformat()
        return (
            "(dubbel = ? OR (adres != '' AND adres = ?)) AND sleutel != ? AND tijd > ? "
            "AND (COALESCE(postcode, '') = '' OR ? = '' OR postcode = ?)",
            # ook dezelfde site: Rentola zette Korte Wagenstraat 13 twee keer online, met een andere code (nov 2026)
            [w.dubbel_sleutel if w.straat else None, w.adres_sleutel, w.sleutel, grens, w.postcode, w.postcode],
        )

    def elders(self, w: Woning, dagen: int) -> tuple[str, bool, str, str] | None:
        """Dezelfde woning op een andere site (zelfde straat + prijs, of zelfde adres): (bron, gemeld, reden, url)."""
        waar, params = self._zelfde_woning(w, dagen)
        rij = self.db.execute(
            f"SELECT bron, gemeld, reden, url FROM gezien WHERE {waar} ORDER BY gemeld DESC, tijd DESC LIMIT 1", params
        ).fetchone()
        return (rij[0], bool(rij[1]), rij[2] or "", rij[3] or "") if rij else None

    def gratis_bij(self, w: Woning, dagen: int, betaald) -> tuple[str, str] | None:
        """Site en link van dezelfde woning op een site waar reageren niets kost."""
        waar, params = self._zelfde_woning(w, dagen)
        plekken = ",".join("?" * len(betaald))
        rij = self.db.execute(
            f"SELECT bron, url FROM gezien WHERE {waar} AND bron NOT IN ({plekken}) AND COALESCE(url, '') != '' "
            "ORDER BY tijd DESC LIMIT 1",
            [*params, *betaald],
        ).fetchone()
        return (rij[0], rij[1]) if rij else None

    def markeer(self, w: Woning, gemeld: bool, reden: str = ""):
        self.db.execute(
            "INSERT OR REPLACE INTO gezien (sleutel, dubbel, adres, bron, gemeld, reden, url, tijd, prijs, postcode, titel) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (w.sleutel, w.dubbel_sleutel, w.adres_sleutel, w.bron, int(gemeld), reden, w.url, datetime.now().isoformat(), w.prijs,
             w.postcode, w.adres or w.straat),
        )
        self.db.commit()

    def te_herlezen(self, uren: tuple[int, ...]) -> list[tuple]:
        """Gemelde woningen die toe zijn aan een nieuwe controle: (sleutel, bron, url, prijs, titel, nieuwe stand).

        Stand = hoeveel van de momenten in 'uren' al voorbij zijn. Alleen woningen van de afgelopen dag.
        """
        nu = datetime.now()
        grens = (nu - timedelta(hours=uren[-1] + 2)).isoformat()
        uit = []
        for sleutel, bron, url, prijs, titel, tijd, stand in self.db.execute(
            "SELECT sleutel, bron, url, prijs, titel, tijd, COALESCE(herlezen, 0) FROM gezien "
            "WHERE gemeld = 1 AND tijd > ? AND COALESCE(herlezen, 0) < ?",
            (grens, len(uren)),
        ):
            nieuw = sum(nu - datetime.fromisoformat(tijd) >= timedelta(hours=u) for u in uren)
            if nieuw > stand:
                uit.append((sleutel, bron, url, prijs, titel, nieuw))
        return uit

    def dekking(self, dagen: int, alerts, betaald) -> tuple[int, int, int]:
        """Van de woningen uit e-mailalerts (met straatnaam): (aantal, ook direct bij een makelaar gezien, alleen via
        een verzamelsite zoals Rentola). Hoe hoger het tweede getal, hoe completer de zoeker zelf is."""
        grens = (datetime.now() - timedelta(days=dagen)).isoformat()
        a, b = ",".join("?" * len(alerts)), ",".join("?" * len(betaald))
        zelfde = ("x.sleutel != g.sleutel AND (x.dubbel = g.dubbel OR (g.adres != '' AND x.adres = g.adres)) "
                  "AND (COALESCE(x.postcode, '') = '' OR COALESCE(g.postcode, '') = '' OR x.postcode = g.postcode)")
        rij = self.db.execute(
            f"SELECT COUNT(*), "
            f"SUM(EXISTS (SELECT 1 FROM gezien x WHERE {zelfde} AND x.bron NOT IN ({a}) AND x.bron NOT IN ({b}))), "
            f"SUM(NOT EXISTS (SELECT 1 FROM gezien x WHERE {zelfde} AND x.bron NOT IN ({a}) AND x.bron NOT IN ({b})) "
            f"    AND EXISTS (SELECT 1 FROM gezien x WHERE {zelfde} AND x.bron IN ({b}))) "
            f"FROM gezien g WHERE g.bron IN ({a}) AND g.tijd > ? AND g.dubbel NOT LIKE '|%'",
            [*alerts, *betaald, *alerts, *betaald, *betaald, *alerts, grens],
        ).fetchone()
        return rij[0] or 0, rij[1] or 0, rij[2] or 0

    def herlezen(self, sleutel: str, stand: int):
        self.db.execute("UPDATE gezien SET herlezen = ? WHERE sleutel = ?", (stand, sleutel))
        self.db.commit()

    def geo_haal(self, sleutel: str) -> dict | None:
        rij = self.db.execute("SELECT data FROM geo WHERE sleutel = ?", (sleutel,)).fetchone()
        return json.loads(rij[0]) if rij else None

    def geo_bewaar(self, sleutel: str, data: dict):
        self.db.execute("INSERT OR REPLACE INTO geo VALUES (?, ?)", (sleutel, json.dumps(data)))
        self.db.commit()

    def meta_haal(self, sleutel: str, standaard=None):
        rij = self.db.execute("SELECT waarde FROM meta WHERE sleutel = ?", (sleutel,)).fetchone()
        return json.loads(rij[0]) if rij else standaard

    def meta_bewaar(self, sleutel: str, waarde):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (sleutel, json.dumps(waarde)))
        self.db.commit()

    def opruimen(self, dagen: int = 60):
        """Houdt het bestand klein: oude advertenties vergeten."""
        grens = (datetime.now() - timedelta(days=dagen)).isoformat()
        self.db.execute("DELETE FROM gezien WHERE tijd < ?", (grens,))
        self.db.commit()
        self.db.execute("VACUUM")
