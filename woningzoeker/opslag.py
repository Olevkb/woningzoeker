"""Geheugen van de zoeker: welke advertenties al gezien/gemeld zijn, plus een cache van wijk-opzoekingen.

'gezien' gaat over de advertentie (één rij per advertentie) en bevat ook het oordeel voor het hoofdprofiel, zoals
het altijd werkte. De andere profielen hebben hun oordeel in 'meldingen'. Overal is profiel=None het hoofdprofiel.
"""

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from .model import Woning

ZONDER_PRIJS_OPNIEUW_UREN = 24  # advertentie zonder huurprijs: zo vaak opnieuw bekijken (misschien staat er dan een prijs)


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
            CREATE TABLE IF NOT EXISTS meldingen (
                profiel TEXT NOT NULL,
                sleutel TEXT NOT NULL,
                gemeld INTEGER NOT NULL,
                reden TEXT,
                tijd TEXT NOT NULL,
                herlezen INTEGER,
                PRIMARY KEY (profiel, sleutel)
            );
            CREATE INDEX IF NOT EXISTS meldingen_sleutel ON meldingen(sleutel);
            """
        )
        kolommen = {r[1] for r in self.db.execute("PRAGMA table_info(gezien)")}
        for kolom, soort in (("adres", "TEXT"), ("bron", "TEXT"), ("prijs", "INTEGER"), ("postcode", "TEXT"),
                             ("titel", "TEXT"), ("herlezen", "INTEGER")):  # toegevoegd na de eerste versie
            if kolom not in kolommen:
                self.db.execute(f"ALTER TABLE gezien ADD COLUMN {kolom} {soort}")
        self.db.execute("CREATE INDEX IF NOT EXISTS gezien_adres ON gezien(adres)")
        # links uit de mailalerts loggen in op jouw account: niet bewaren (rijen van vóór 9 dec 2026 leegmaken)
        self.db.execute("UPDATE gezien SET url = '' WHERE bron IN ('Pararius', 'Funda', 'Huurwoningen.nl') "
                        "AND (url LIKE '%/ls/click%' OR url LIKE '%links.funda.nl%' OR url LIKE '%?%')")
        self.db.commit()

    def is_leeg(self) -> bool:
        return self.db.execute("SELECT 1 FROM gezien LIMIT 1").fetchone() is None

    def is_gezien(self, sleutel: str) -> bool:
        return self.db.execute("SELECT 1 FROM gezien WHERE sleutel = ?", (sleutel,)).fetchone() is not None

    def opnieuw_bekijken(self, w: Woning) -> tuple[bool, int | None]:
        """(moet bekeken worden, vorige prijs). Nieuw → ja; prijs omlaag → ja, met de oude prijs erbij."""
        rij = self.db.execute("SELECT gemeld, prijs, tijd FROM gezien WHERE sleutel = ?", (w.sleutel,)).fetchone()
        if rij is None:
            return True, None
        gemeld, vorige, tijd = rij
        if vorige is None:
            # zonder huurprijs bewaard: een koopwoning, 'prijs op aanvraag', of van vóór de prijzen bewaard werden.
            # Opnieuw als er nu een prijs bij staat, en anders hooguit één keer per dag (er kan later een prijs op de
            # advertentie komen). Werd elke scan opnieuw gelezen: Homecrew, Marnixstraat 50, koop €550.000 (dec 2026).
            oud = datetime.now() - datetime.fromisoformat(tijd) >= timedelta(hours=ZONDER_PRIJS_OPNIEUW_UREN)
            return not gemeld and (bool(w.prijs) or oud), None
        if w.prijs and w.prijs < vorige:
            return True, vorige
        return False, None

    def beoordeeld_door(self, sleutel: str, alleen_gemeld: bool = False) -> set[str]:
        """De (andere) profielen die al een oordeel over deze advertentie hebben (of: die hem al gemeld kregen)."""
        extra = " AND gemeld = 1" if alleen_gemeld else ""
        return {r[0] for r in self.db.execute(f"SELECT profiel FROM meldingen WHERE sleutel = ?{extra}", (sleutel,))}

    def recent(self, sleutel: str, uren: int) -> bool:
        """Is deze advertentie minder dan zoveel uur geleden voor het eerst gezien?"""
        grens = (datetime.now() - timedelta(hours=uren)).isoformat()
        return self.db.execute("SELECT 1 FROM gezien WHERE sleutel = ? AND tijd > ?", (sleutel, grens)).fetchone() is not None

    def _zelfde_woning(self, w: Woning, dagen: int, t: str = "") -> tuple[str, list]:
        """Zoekvoorwaarde voor dezelfde woning op een andere site; zie Woning.zelfde_woning. t: tabelnaam met punt."""
        grens = (datetime.now() - timedelta(days=dagen)).isoformat()
        return (
            f"({t}dubbel = ? OR ({t}adres != '' AND {t}adres = ?)) AND {t}sleutel != ? AND {t}tijd > ? "
            f"AND (COALESCE({t}postcode, '') = '' OR ? = '' OR {t}postcode = ?)",
            # ook dezelfde site: Rentola zette Korte Wagenstraat 13 twee keer online, met een andere code (nov 2026)
            [w.dubbel_sleutel if w.straat else None, w.adres_sleutel, w.sleutel, grens, w.postcode, w.postcode],
        )

    def elders(self, w: Woning, dagen: int, profiel: str | None = None) -> tuple[str, bool, str, str] | None:
        """Dezelfde woning op een andere site (zelfde straat + prijs, of zelfde adres): (bron, gemeld, reden, url).

        Gemeld en reden zijn het oordeel voor dit profiel (None = hoofdprofiel).
        """
        if profiel is None:
            waar, params = self._zelfde_woning(w, dagen)
            rij = self.db.execute(
                f"SELECT bron, gemeld, reden, url FROM gezien WHERE {waar} ORDER BY gemeld DESC, tijd DESC LIMIT 1", params
            ).fetchone()
        else:
            waar, params = self._zelfde_woning(w, dagen, "g.")
            rij = self.db.execute(
                f"SELECT g.bron, COALESCE(m.gemeld, 0), m.reden, g.url FROM gezien g "
                f"LEFT JOIN meldingen m ON m.sleutel = g.sleutel AND m.profiel = ? "
                f"WHERE {waar} ORDER BY COALESCE(m.gemeld, 0) DESC, g.tijd DESC LIMIT 1",
                [profiel, *params],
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

    def markeer(self, w: Woning, gemeld: bool, reden: str = "", profiel: str | None = None):
        if profiel is not None:
            self.db.execute(
                "INSERT OR REPLACE INTO meldingen (profiel, sleutel, gemeld, reden, tijd) VALUES (?, ?, ?, ?, ?)",
                (profiel, w.sleutel, int(gemeld), reden, datetime.now().isoformat()),
            )
            self.db.commit()
            return
        self.db.execute(
            "INSERT OR REPLACE INTO gezien (sleutel, dubbel, adres, bron, gemeld, reden, url, tijd, prijs, postcode, titel) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (w.sleutel, w.dubbel_sleutel, w.adres_sleutel, w.bron, int(gemeld), reden, w.url, datetime.now().isoformat(), w.prijs,
             w.postcode, w.adres or w.straat),
        )
        self.db.commit()

    def te_herlezen(self, uren: tuple[int, ...], profiel: str | None = None) -> list[tuple]:
        """Gemelde woningen die toe zijn aan een nieuwe controle: (sleutel, bron, url, prijs, titel, nieuwe stand).

        Stand = hoeveel van de momenten in 'uren' al voorbij zijn. Alleen woningen van de afgelopen dag.
        """
        nu = datetime.now()
        grens = (nu - timedelta(hours=uren[-1] + 2)).isoformat()
        if profiel is None:
            rijen = self.db.execute(
                "SELECT sleutel, bron, url, prijs, titel, tijd, COALESCE(herlezen, 0) FROM gezien "
                "WHERE gemeld = 1 AND tijd > ? AND COALESCE(herlezen, 0) < ?",
                (grens, len(uren)),
            ).fetchall()
        else:
            rijen = self.db.execute(
                "SELECT m.sleutel, g.bron, g.url, g.prijs, g.titel, m.tijd, COALESCE(m.herlezen, 0) "
                "FROM meldingen m JOIN gezien g ON g.sleutel = m.sleutel "
                "WHERE m.profiel = ? AND m.gemeld = 1 AND m.tijd > ? AND COALESCE(m.herlezen, 0) < ?",
                (profiel, grens, len(uren)),
            ).fetchall()
        uit = []
        for sleutel, bron, url, prijs, titel, tijd, stand in rijen:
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

    def herlezen(self, sleutel: str, stand: int, profiel: str | None = None):
        if profiel is None:
            self.db.execute("UPDATE gezien SET herlezen = ? WHERE sleutel = ?", (stand, sleutel))
        else:
            self.db.execute("UPDATE meldingen SET herlezen = ? WHERE profiel = ? AND sleutel = ?", (stand, profiel, sleutel))
        self.db.commit()

    def week(self, profiel: str | None, dagen: int = 7) -> tuple[list[tuple], list[str]]:
        """Voor het weekoverzicht: ([(titel, prijs, bron)] van wat gemeld is, [redenen van afwijzing])."""
        grens = (datetime.now() - timedelta(days=dagen)).isoformat()
        if profiel is None:
            rijen = self.db.execute("SELECT gemeld, COALESCE(titel, ''), prijs, bron, COALESCE(reden, '') FROM gezien "
                                    "WHERE tijd > ? ORDER BY tijd", (grens,)).fetchall()
        else:
            rijen = self.db.execute(
                "SELECT m.gemeld, COALESCE(g.titel, ''), g.prijs, g.bron, COALESCE(m.reden, '') FROM meldingen m "
                "LEFT JOIN gezien g ON g.sleutel = m.sleutel WHERE m.profiel = ? AND m.tijd > ? ORDER BY m.tijd",
                (profiel, grens),
            ).fetchall()
        return [(t, p, b) for g, t, p, b, _ in rijen if g], [r for g, *_, r in rijen if not g]

    def nieuw_gezien(self, dagen: int = 7) -> int:
        grens = (datetime.now() - timedelta(days=dagen)).isoformat()
        return self.db.execute("SELECT COUNT(*) FROM gezien WHERE tijd > ?", (grens,)).fetchone()[0]

    def per_profiel(self) -> list[tuple[str, int, int]]:
        """(profiel, gemeld, beoordeeld) voor de andere profielen; voor het rapport."""
        return self.db.execute(
            "SELECT profiel, SUM(gemeld), COUNT(*) FROM meldingen GROUP BY profiel ORDER BY profiel"
        ).fetchall()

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
        self.db.execute("DELETE FROM meldingen WHERE tijd < ?", (grens,))
        self.db.commit()
        self.db.execute("VACUUM")
