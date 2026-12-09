"""Start de woningzoeker.

    python -m woningzoeker                  één scan, meldingen naar Telegram (zo draait hij op GitHub)
    python -m woningzoeker --loop           blijft scannen volgens het interval in config.yaml
    python -m woningzoeker --droog          één scan, toont matches hier in plaats van op je telefoon
    python -m woningzoeker --test           stuurt een testbericht naar Telegram
    python -m woningzoeker --test-makelaars controleert of elke makelaar in makelaars.yaml nog werkt
    python -m woningzoeker --test-gmail     toont wat er uit de e-mailalerts gelezen wordt
    python -m woningzoeker --rapport        overzicht uit het geheugen: wat is er gemeld en waarom viel de rest af

Profielen (meerdere zoekers met elk hun eigen eisen en Telegram-groep): zie docs/profielen.md.
"""

import argparse
import copy
import logging
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

import yaml

from .bronnen import Bron, maak_bronnen
from .filters import Filter
from .locatie import Locatie, zelfde_straat
from .model import Woning, _plat
from .opslag import Opslag
from .profielen import Profiel, laad_profielen
from .telegram import BETAALD_REAGEREN, Telegram, euro, openbare_link, opmaak, opmaak_kort
from .web import Geweigerd, Web

MAP = Path(__file__).resolve().parent.parent
UREN_VOOR_WAARSCHUWING = 2  # zo lang onafgebroken mislukt = melding; korte storingen (time-outs, onderhoud) niet
HERLEES_UREN = (2, 6, 24)  # gemelde woningen zo lang na de melding opnieuw lezen
# afwijzingen die over de woning zelf gaan en dus ook gelden als dezelfde woning op een andere site staat
VOORWAARDEN = ("tekst:", "voorwaarden:", "inschrijven", "max ", "short stay")
# afwijzingen die alleen zeggen dat díe site iets niet vermeldde; die gelden niet voor dezelfde woning elders
ALLEEN_DIE_SITE = ("wijk onbekend", "geen prijs", "aantal slaapkamers onbekend", "eerste scan", "dubbel in deze scan", "al gemeld")
# e-mailalerts bevatten alleen een samenvatting; de rest moet van dezelfde woning op een andere site komen
ALERTBRONNEN = ("Pararius", "Funda", "Huurwoningen.nl")


MIN_BESCHRIJVING = 300  # tekens; korter = te weinig om de voorwaarden te kunnen controleren
# nieuw profiel: zoveel al eerder geziene advertenties (van de afgelopen 48 uur) per scan alsnog voor dat profiel bekijken
INHALEN_PER_SCAN = 60


def onzeker_reden(w: Woning) -> str:
    """Waarom de voorwaarden van deze woning niet te controleren zijn, of '' als dat wel kon."""
    if w.bron in ALERTBRONNEN and not any(x.startswith("✅") for x in w.labels):
        return f"de {w.bron}-mail geeft alleen een samenvatting"
    if len(re.sub(r"\s+", " ", w.omschrijving or "").strip()) < MIN_BESCHRIJVING:
        return f"{w.bron} geeft geen beschrijving"
    return ""


def oordeel_elders(w: Woning, elders: tuple | None) -> str | None:
    """Afwijzing op basis van dezelfde woning op een andere site, of None als dat geen reden geeft."""
    if not elders:
        return None
    andere_bron, gemeld, reden, _ = elders
    if gemeld:
        return f"al gemeld via {andere_bron}"
    if not reden:
        return None
    if w.bron in ALERTBRONNEN:
        # de andere site had de volledige advertentie: alles wat over de woning zelf gaat geldt hier ook
        if not reden.startswith(ALLEEN_DIE_SITE):
            return f"{reden} (volgens {andere_bron})"
    elif reden.startswith(VOORWAARDEN):
        return f"{reden} (volgens {andere_bron})"
    return None

log = logging.getLogger("woningzoeker")
WEEKOVERZICHT = (6, 19)  # zondag vanaf 19:00 (Nederlandse tijd)


def amsterdam_nu() -> datetime:
    """Nederlandse tijd, ook op GitHub (die draait op UTC). Zomertijd: laatste zondag van maart t/m die van oktober."""
    utc = datetime.now(timezone.utc)

    def laatste_zondag(maand: int) -> datetime:
        d = datetime(utc.year, maand, 31, 1, tzinfo=timezone.utc)
        return d - timedelta(days=(d.weekday() + 1) % 7)

    zomer = laatste_zondag(3) <= utc < laatste_zondag(10)
    return (utc + timedelta(hours=2 if zomer else 1)).replace(tzinfo=None)


def soort_reden(reden: str) -> str:
    """Afwijzingsreden zonder details, om te tellen ('te duur (€2700 ...)' → 'te duur')."""
    soort = re.split(r"[:(]", reden or "geen reden", maxsplit=1)[0].strip()
    if soort.startswith(("wijk ", "buurt ")):
        return "andere wijk/buurt"
    if re.match(r"\d+ (slaap)?kamer", soort):
        return "te weinig kamers"
    if soort.startswith("al gemeld"):
        return "al gemeld via een andere site"
    return {"tekst": "uitgesloten in de tekst", "voorwaarden": "voorwaarden van de site/makelaar"}.get(soort, soort)


def weekoverzicht(opslag: Opslag, profielen: list, fouten: dict, mislukt: dict, nu: datetime | None = None) -> str:
    """Overzicht van de afgelopen week voor de hoofdgroep: per profiel wat er gemeld is en waarom de rest afviel."""
    from html import escape

    nu = nu or amsterdam_nu()
    regels = [f"📊 <b>Weekoverzicht</b> ({nu - timedelta(days=7):%d-%m} t/m {nu:%d-%m})",
              f"{f'{opslag.nieuw_gezien():,}'.replace(',', '.')} nieuwe advertenties bekeken."]
    for p in profielen:
        gemeld, redenen = opslag.week(p.sleutel)
        naam = f"{p.naam} (jouw groep)" if p.hoofd else p.naam
        regels += ["", f"<b>{escape(naam)}</b>: {len(gemeld)} gemeld"]
        for titel, prijs, bron in gemeld[:10]:
            regels.append(f"• {escape(titel or 'woning')}, {euro(prijs) if prijs else '?'} ({escape(bron or '')})")
        if len(gemeld) > 10:
            regels.append(f"• … en nog {len(gemeld) - 10}")
        if redenen:
            top = Counter(soort_reden(r) for r in redenen).most_common(4)
            regels.append("Afgewezen vooral: " + " · ".join(f"{escape(s)} {n}" for s, n in top))
        if mislukt.get(p.naam):
            regels.append(f"⚠️ {mislukt[p.naam]} bericht(en) konden niet naar deze groep")
    kapot = sorted(naam for naam, f in fouten.items() if isinstance(f, dict) and f.get("gemeld"))
    if kapot:
        regels += ["", "🔧 Werken nu niet: " + escape(", ".join(kapot))]
    tekst = "\n".join(regels)
    return tekst if len(tekst) <= 4000 else tekst[:3990] + "\n…"


def laad_env():
    """Leest geheimen uit .env (als ze niet al als omgevingsvariabele bestaan, zoals op GitHub)."""
    pad = MAP / ".env"
    if not pad.exists():
        return
    for regel in pad.read_text(encoding="utf-8").splitlines():
        if "=" in regel and not regel.lstrip().startswith("#"):
            k, v = regel.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"'))


def laad_config() -> dict:
    return yaml.safe_load((MAP / "config.yaml").read_text(encoding="utf-8"))


def profielen_laden(cfg: dict) -> tuple[list[Profiel], str]:
    """Profielen uit de omgevingsvariabele PROFIELEN (GitHub-secret) of profielen.yaml, plus een foutmelding als
    dat niet lukte. Dan draait alleen het hoofdprofiel; de details van de fout komen niet in het (openbare) logboek."""
    pad = MAP / "profielen.yaml"
    tekst = os.environ.get("PROFIELEN") or (pad.read_text(encoding="utf-8") if pad.exists() else "")
    chat = os.environ.get("TELEGRAM_CHAT_ID", "")
    try:
        return laad_profielen(cfg, tekst, chat), ""
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        fout = "geen geldige YAML" + (f" (regel {mark.line + 1})" if mark else "")
    except (ValueError, TypeError, AttributeError, KeyError) as e:
        fout = str(e) if isinstance(e, ValueError) else type(e).__name__
    log.error("Profielen niet te lezen: %s. Alleen het hoofdprofiel draait.", fout)
    return laad_profielen(cfg, "", chat), fout


class Zoeker:
    def __init__(self, cfg: dict, melder: Telegram | None, profielen: list[Profiel] | None = None, token: str | None = None):
        self.cfg = cfg
        self.melder = melder  # Telegram van het hoofdprofiel; krijgt ook de berichten over storingen
        self.profielen = profielen or [Profiel("standaard", cfg, "", hoofd=True)]
        self.token = token
        self.melders: dict[str, Telegram | None] = {}
        self.profiel_fout = ""  # PROFIELEN was niet te lezen
        self.web = Web()
        self.opslag = Opslag(MAP / "data" / "woningzoeker.db")
        self.locatie = Locatie(self.opslag, self.web.sessie)

    def _melder(self, profiel: str | None) -> Telegram | None:
        """Telegram van een profiel (None = hoofdprofiel)."""
        if profiel is None:
            return self.melder
        if profiel not in self.melders:
            p = next((x for x in self.profielen if x.naam == profiel), None)
            self.melders[profiel] = Telegram(self.token, p.chat_id) if p and self.token else None
        return self.melders[profiel]

    def scan(self, droog: bool = False) -> int:
        cfg = self.cfg
        s = cfg["scan"]
        filters = {p.sleutel: Filter(p.cfg) for p in self.profielen}
        namen = {p.sleutel: p.naam for p in self.profielen}
        anderen = [p.naam for p in self.profielen if not p.hoofd]
        eerste = self.opslag.is_leeg()
        if eerste:
            log.info("Eerste scan: alleen advertenties van de afgelopen %s uur worden gemeld.", s["eerste_scan_max_uren"])
        teller = self.opslag.meta_haal("teller", {"bekeken": 0, "gemeld": {}})
        if not isinstance(teller.get("gemeld"), dict):  # opgeslagen vóór de profielen: één getal, van het hoofdprofiel
            teller["gemeld"] = {self.profielen[0].naam: teller.get("gemeld") or 0}
        if not droog:
            self._welkom()
        matches: dict[str | None, list[Woning]] = {p: [] for p in filters}
        inhalen = INHALEN_PER_SCAN
        bronnen = maak_bronnen(s["bronnen"], MAP / "makelaars.yaml")
        self._bronnen = {b.naam: b for b in bronnen}  # om een advertentie bij een andere bron na te kunnen lezen
        for bron in bronnen:
            if bron.interval_minuten:  # zware bron: niet bij elke scan
                laatst = self.opslag.meta_haal(f"laatst:{bron.naam}")
                if laatst and datetime.now() - datetime.fromisoformat(laatst) < timedelta(minutes=bron.interval_minuten):
                    continue
                if not droog:
                    self.opslag.meta_bewaar(f"laatst:{bron.naam}", datetime.now().isoformat())
            woningen = self._haal(bron, droog)
            # nieuwe advertenties, en eerder geziene waarvan de prijs omlaag ging (dan misschien nu wel binnen budget);
            # plus, voor een nieuw profiel, wat de andere profielen de afgelopen uren al zagen ('inhalen')
            nieuw = []
            for w in woningen:
                bekijken, vorige_prijs = self.opslag.opnieuw_bekijken(w)
                wie = [None] if bekijken else []
                if anderen:
                    if vorige_prijs:  # prijs omlaag: voor iedereen opnieuw
                        gedaan = set()
                    elif bekijken and self.opslag.is_gezien(w.sleutel):
                        # stond er zonder prijs (zie Opslag.opnieuw_bekijken): opnieuw voor wie hem nog niet kreeg
                        gedaan = self.opslag.beoordeeld_door(w.sleutel, alleen_gemeld=True)
                    else:
                        gedaan = self.opslag.beoordeeld_door(w.sleutel)
                    rest = [n for n in anderen if n not in gedaan]
                    if rest and not bekijken:
                        if inhalen > 0 and self.opslag.recent(w.sleutel, s["eerste_scan_max_uren"]):
                            inhalen -= 1
                        else:
                            rest = []
                    wie += rest
                if wie:
                    nieuw.append((w, vorige_prijs, wie, not bekijken))
            log.info("%s: %d advertenties, %d nieuw", bron.naam, len(woningen), sum(not x[3] for x in nieuw))
            for w, vorige_prijs, wie, inhaal in nieuw:
                if not inhaal:
                    teller["bekeken"] += 1
                uitslag = self._beoordeel_profielen(w, bron, {p: filters[p] for p in wie}, eerste or inhaal)
                for p, (reden, k) in uitslag.items():
                    voor = f"[{namen[p]}] " if p else ""
                    if not reden and vorige_prijs:
                        k.labels.insert(0, f"📉 prijs verlaagd van {euro(vorige_prijs)} naar {euro(k.prijs)}")
                    if reden:
                        # afwijzingen van andere profielen niet in het (openbare) logboek: de redenen verraden hun budget
                        (log.debug if p else log.info)("  ✗ %s%-28s €%-5s %s", voor, (k.adres or k.straat)[:28], k.prijs, reden)
                        if not droog:
                            self.opslag.markeer(k, False, reden, p)
                            self._meld_gratis_route(k, reden, p)
                    elif any(m.zelfde_woning(k) for m in matches[p]):
                        (log.debug if p else log.info)("  = %s%-28s staat ook op een andere site", voor, (k.adres or k.straat)[:28])
                        if not droog:
                            self.opslag.markeer(k, False, "dubbel in deze scan", p)
                    else:
                        log.info("  ✓ %s%-28s €%-5s %s", voor, (k.adres or k.straat)[:28], k.prijs, k.wijk)
                        matches[p].append(k)

        limiet = s.get("max_meldingen_per_scan", 15)
        for p in self.profielen:
            filt, lijst = filters[p.sleutel], matches[p.sleutel]
            lijst.sort(key=lambda w: filt.per_persoon(w, filt.nodig_bewoners(w) or filt.min_bewoners))  # goedkoopste p.p. eerst
            melder = None if droog else self._melder(p.sleutel)
            for w in lijst[:limiet]:
                if droog:
                    kop = f"[{p.naam}]\n" if anderen else ""
                    print("\n" + kop + (opmaak_kort(w, p.cfg) if w.onzeker else opmaak(w, p.cfg)) + f"\n{w.url}")
                    continue
                if w.bron in ALERTBRONNEN:  # ook in jouw groep: daar zitten ook anderen in
                    w = copy.copy(w)
                    w.url = openbare_link(w)  # nooit een link uit jouw mail: die logt in op jouw account
                try:
                    melder.woning(w, p.cfg)
                    self.opslag.markeer(w, True, "", p.sleutel)
                    teller["gemeld"][p.naam] = teller["gemeld"].get(p.naam, 0) + 1
                except Exception as e:  # volgende scan opnieuw proberen
                    log.error("Melding aan %s mislukt voor %s: %s", p.naam, w.url, e)
                    self._tel_mislukt(p.naam)
            if len(lijst) > limiet and melder:
                try:
                    melder.tekst(f"… en nog {len(lijst) - limiet} passende woningen. Die volgen bij de volgende scan.")
                except Exception as e:
                    log.error("Bericht aan %s mislukt: %s", p.naam, e)
        self._herlees(filters, droog)
        if not droog:
            self._controleer_beleid()
            self.opslag.meta_bewaar("teller", teller)
            self._dagelijks(teller)
            self._wekelijks()
        return sum(len(x) for x in matches.values())

    def _welkom(self):
        """Nieuw profiel: eenmalig een welkomstbericht. Lukt dat niet (bot niet in de groep), dan hoort de beheerder het."""
        if self.profiel_fout and self.opslag.meta_haal("profiel_fout") != self.profiel_fout and self.melder:
            self._aan_beheerder(f"⚠️ De profielen (PROFIELEN) zijn niet te lezen: {self.profiel_fout}. "
                                "Alleen het hoofdprofiel draait nu.")
            self.opslag.meta_bewaar("profiel_fout", self.profiel_fout)
        for p in self.profielen:
            if p.hoofd or self.opslag.meta_haal(f"welkom:{p.naam}"):
                continue
            melder = self._melder(p.naam)
            if melder is None:
                continue
            try:
                melder.tekst(f"👋 Hoi! Vanaf nu stuurt de woningzoeker hier huurwoningen die passen bij jullie zoekprofiel "
                             f"({p.naam}). Hij kijkt elke 5 minuten bij makelaars en woningsites. Zet de meldingen van deze "
                             "groep aan: wie snel reageert, maakt de meeste kans.")
                self.opslag.meta_bewaar(f"welkom:{p.naam}", datetime.now().isoformat())
            except Exception as e:
                log.error("Welkomstbericht aan %s mislukt: %s", p.naam, e)
                if not self.opslag.meta_haal(f"welkom_fout:{p.naam}") and self.melder:
                    reden = str(e) if isinstance(e, RuntimeError) else type(e).__name__
                    self._aan_beheerder(f"⚠️ Berichten naar de groep van profiel {p.naam} lukken niet ({reden}). "
                                        "Zit de bot in die groep, en klopt de chat_id?")
                    self.opslag.meta_bewaar(f"welkom_fout:{p.naam}", True)

    def _aan_beheerder(self, tekst: str):
        try:
            self.melder.tekst(tekst)
        except Exception as e:  # het scannen gaat voor
            log.error("Bericht aan de beheerder mislukt: %s", e)

    def _herlees(self, filters: dict | Filter, droog: bool):
        """Gemelde woningen na 2, 6 en 24 uur opnieuw lezen: makelaars zetten er soms later 'not suitable for students' bij.

        Elke pagina wordt één keer gelezen; daarna per profiel dat hem kreeg beoordeeld.
        """
        from .bronnen.makelaar import Makelaar

        if isinstance(filters, Filter):  # alleen het hoofdprofiel
            filters = {None: filters}
        taken: dict[str, list] = {}
        for p in filters:
            for sleutel, bron_naam, url, prijs, titel, stand in self.opslag.te_herlezen(HERLEES_UREN, p):
                taken.setdefault(sleutel, [bron_naam, url, prijs, titel, []])[4].append((p, stand))
        for sleutel, (bron_naam, url, prijs, titel, wie) in taken.items():
            if not droog:
                for p, stand in wie:  # ook als het lezen mislukt: niet elke scan opnieuw proberen
                    self.opslag.herlezen(sleutel, stand, p)
            bron = self._bronnen.get(bron_naam)
            if bron is None or not url or prijs is None:
                continue  # bv. een woning uit een e-mailalert: die pagina is niet te lezen
            w = Woning(bron=bron_naam, id=sleutel.split(":", 1)[-1], url=url, prijs=prijs, plaats="Amsterdam")
            try:
                bron.details(self.web, w)
            except Exception as e:
                log.debug("Herlezen %s mislukt: %s", url, e)
                continue
            straat = re.sub(r"\s*\d.*$", "", titel or "")
            if isinstance(bron, Makelaar) and (not straat or _plat(straat) not in _plat(w.omschrijving)):
                continue  # de pagina gaat niet (meer) over deze woning, bv. doorgestuurd naar het overzicht
            for p, _ in wie:
                filt, k = filters[p], copy.copy(w)
                k.labels = []
                afgewezen = k.afgewezen and filt.geldt([k.afgewezen_voor] if k.afgewezen_voor else None)
                reden = k.status or (f"voorwaarden: {k.afgewezen}" if afgewezen else "") or filt.tekst(k)
                if not reden:
                    continue
                log.info("  ↻ %s%-28s %s", f"[{p}] " if p else "", (titel or "")[:28], reden)
                melder = self._melder(p)
                if droog or not melder:
                    continue
                try:
                    melder.correctie(titel, prijs, bron_naam, url, reden)
                    self.opslag.herlezen(sleutel, len(HERLEES_UREN), p)  # één correctie is genoeg
                except Exception as e:
                    log.error("Correctie mislukt voor %s: %s", url, e)

    def _controleer_beleid(self):
        """Eén keer per week: staan de regels van makelaars (config: makelaarbeleid) nog op hun eigen site?"""
        from bs4 import BeautifulSoup

        for naam, regel in (self.cfg.get("makelaarbeleid") or {}).items():
            if not regel.get("pagina") or not regel.get("zin"):
                continue
            laatst = self.opslag.meta_haal(f"beleid:{naam}")
            if laatst and datetime.now() - datetime.fromisoformat(laatst) < timedelta(days=7):
                continue
            try:
                pagina = BeautifulSoup(self.web.html(regel["pagina"]), "html.parser").get_text(" ", strip=True)
            except Exception as e:
                log.warning("Voorwaarden van %s niet te lezen: %s", naam, e)
                self.opslag.meta_bewaar(f"beleid:{naam}", (datetime.now() - timedelta(days=6)).isoformat())  # morgen opnieuw
                continue
            self.opslag.meta_bewaar(f"beleid:{naam}", datetime.now().isoformat())
            if regel["zin"].lower() not in re.sub(r"\s+", " ", pagina).lower() and self.melder:
                self.melder.tekst(f"ℹ️ {naam} heeft zijn voorwaarden aangepast: '{regel['zin']}' staat niet meer op {regel['pagina']}. "
                                  "Geef het door, dan kijk ik of de regel in de zoeker moet veranderen.")

    def _meld_gratis_route(self, w: Woning, reden: str, profiel: str | None = None):
        """Eerder gemeld via een betaalde site, en nu dezelfde woning op een site waar reageren gratis is.

        Los van de afwijzing hier: een site zonder 'incl. servicekosten' valt bv. op 'te duur', terwijl het dezelfde woning is.
        Alleen niet als deze advertentie laat zien dat de woning niet kan (voorwaarden, of al gereserveerd).
        """
        melder = self._melder(profiel)
        if not melder or w.bron in BETAALD_REAGEREN or reden.startswith(VOORWAARDEN) or w.status:
            return
        elders = self.opslag.elders(w, self.cfg["scan"].get("dubbel_dagen", 14), profiel)
        if not elders or not elders[1] or elders[0] not in BETAALD_REAGEREN:
            return
        w.gratis_bij = (w.bron, openbare_link(w) if w.bron in ALERTBRONNEN else w.url)  # nooit een link uit jouw mail
        try:
            melder.gratis_route(w)
        except Exception as e:  # de woning zelf is al gemeld, dit is een extraatje
            log.error("Melding gratis route mislukt voor %s: %s", w.url, e)

    def _tel_mislukt(self, naam: str):
        mislukt = self.opslag.meta_haal("mislukt", {})
        mislukt[naam] = mislukt.get(naam, 0) + 1
        self.opslag.meta_bewaar("mislukt", mislukt)

    def _wekelijks(self, nu: datetime | None = None):
        """Zondagavond: het weekoverzicht naar de hoofdgroep en een kort 'nog actief' naar de andere groepen."""
        nu = nu or amsterdam_nu()
        vorige = self.opslag.meta_haal("weekoverzicht")
        if nu.weekday() != WEEKOVERZICHT[0] or nu.hour < WEEKOVERZICHT[1]:
            return
        if vorige and nu - datetime.fromisoformat(vorige) < timedelta(days=6):
            return
        self.opslag.meta_bewaar("weekoverzicht", nu.isoformat())  # ook als versturen mislukt: niet elke scan opnieuw
        self.stuur_weekoverzicht(nu)

    def stuur_weekoverzicht(self, nu: datetime | None = None):
        tekst = weekoverzicht(self.opslag, self.profielen, self.opslag.meta_haal("fouten", {}),
                              self.opslag.meta_haal("mislukt", {}), nu)
        self._aan_beheerder(tekst)
        nieuw = self.opslag.nieuw_gezien()
        for p in self.profielen:
            melder = None if p.hoofd else self._melder(p.sleutel)
            if not melder:
                continue
            n = len(self.opslag.week(p.sleutel)[0])
            try:
                melder.tekst(f"🟢 Nog actief. Afgelopen week {f'{nieuw:,}'.replace(',', '.')} nieuwe advertenties "
                             f"bekeken, {n} {'paste' if n == 1 else 'pasten'} bij jullie zoekprofiel.")
            except Exception as e:
                log.error("Weekbericht aan %s mislukt: %s", p.naam, e)
        self.opslag.meta_bewaar("mislukt", {})

    def _dagelijks(self, teller: dict):
        """Eén keer per dag: de hoofdgroep laten weten dat hij nog draait, en het geheugen opruimen.
        (De andere groepen krijgen dat één keer per week, zie _wekelijks.)"""
        vorige = self.opslag.meta_haal("laatste_update")
        if vorige is None:
            self.opslag.meta_bewaar("laatste_update", datetime.now().isoformat())
            return
        if datetime.now() - datetime.fromisoformat(vorige) < timedelta(hours=24):
            return
        hoofd = self.profielen[0]
        if self.melder:
            self._aan_beheerder(f"🟢 Nog actief. Afgelopen dag {teller['bekeken']} nieuwe advertenties bekeken, "
                                f"{teller['gemeld'].get(hoofd.naam, 0)} gemeld.")
        self.opslag.meta_bewaar("teller", {"bekeken": 0, "gemeld": {}})
        self.opslag.meta_bewaar("laatste_update", datetime.now().isoformat())
        self.opslag.opruimen()

    def _haal(self, bron: Bron, droog: bool) -> list[Woning]:
        try:
            woningen = bron.zoek(self.web)
            probleem = "" if bron.gezond(woningen) else "geen advertenties gevonden (is de site veranderd?)"
        except Geweigerd:
            woningen, probleem = [], "de site staat scripts niet (meer) toe volgens robots.txt"
        except Exception as e:
            woningen, probleem = [], f"{type(e).__name__}: {e}"
        fouten = self.opslag.meta_haal("fouten", {})
        if not probleem:
            vorige = fouten.pop(bron.naam, None)
            if vorige is not None and not droog:
                self.opslag.meta_bewaar("fouten", fouten)
                gemeld = vorige.get("gemeld") if isinstance(vorige, dict) else vorige >= 6  # oude opslag: teller
                if gemeld and self.melder:
                    self.melder.tekst(f"✅ {bron.naam} werkt weer.")
            return woningen
        log.warning("%s: %s", bron.naam, probleem)
        if droog:
            return woningen
        fout = fouten.get(bron.naam)
        if not isinstance(fout, dict):  # nieuwe storing, of nog de oude opslag (alleen een teller; vanaf 6 was er al gemeld)
            fout = {"sinds": datetime.now().isoformat(), "gemeld": isinstance(fout, int) and fout >= 6}
        if not fout["gemeld"] and datetime.now() - datetime.fromisoformat(fout["sinds"]) >= timedelta(hours=UREN_VOOR_WAARSCHUWING):
            if self.melder:
                self.melder.tekst(f"⚠️ {bron.naam} werkt al {UREN_VOOR_WAARSCHUWING} uur niet: {probleem[:150]}\n"
                                  "De andere sites draaien gewoon door. Je hoort het als deze weer werkt.")
            fout["gemeld"] = True
        fouten[bron.naam] = fout
        self.opslag.meta_bewaar("fouten", fouten)
        return woningen

    def _beoordeel(self, w: Woning, bron: Bron, filt: Filter, eerste: bool) -> str | None:
        """Eén profiel (het hoofdprofiel). De uitkomst (labels, wijk, ...) komt in w zelf."""
        uitslag = self._beoordeel_profielen(w, bron, {None: filt}, eerste)
        if None not in uitslag:
            return "advertentie niet te lezen"  # geen oordeel: de volgende scan probeert het opnieuw
        reden, k = uitslag[None]
        vars(w).update(vars(k))
        return reden

    def _beoordeel_profielen(self, w: Woning, bron: Bron, filters: dict, eerste: bool) -> dict:
        """Beoordeelt één advertentie voor elk profiel: {profiel: (reden van afwijzing of None, woning met labels)}.

        Wat over de advertentie zelf gaat (pagina lezen, adres opzoeken, de volledige tekst van een mailwoning bij een
        andere site halen) gebeurt één keer. Elk profiel krijgt een eigen kopie voor zijn labels.
        """
        s = self.cfg["scan"]
        dagen = s.get("dubbel_dagen", 14)
        uit: dict = {}

        def kopie() -> Woning:
            k = copy.copy(w)
            k.labels = list(w.labels)
            return k

        def zeef(profielen: dict, toets) -> dict:
            """De profielen waarvoor toets(filter, kopie, profiel) geen reden geeft; de rest krijgt hun afwijzing."""
            over = {}
            for p, filt in profielen.items():
                k = kopie()
                if reden := toets(filt, k, p):
                    uit[p] = (reden, k)
                else:
                    over[p] = filt
            return over

        # 1. eerst met de gegevens uit de lijst: valt hij voor iedereen al af, dan hoeft de pagina niet opgehaald
        if not (nog := zeef(filters, lambda f, k, p: f.basis(k, voorlopig=True))):
            return uit
        wijken, buurt = self.locatie.bepaal(w)
        if len(wijken) == 1 and not (nog := zeef(nog, lambda f, k, p: f.wijk(k, wijken, buurt, definitief=False))):
            return uit
        # 2. de advertentie lezen (één keer, voor iedereen)
        try:
            bron.details(self.web, w)
        except Exception as e:
            log.debug("Details %s mislukt: %s", w.url, e)
            if w.prijs is None:
                # zonder prijs is er nog niets te beoordelen: geen oordeel, dan probeert de volgende scan het opnieuw
                # (anders 'geen prijs', en zo'n advertentie wordt maar één keer per dag opnieuw bekeken)
                return uit
        if not (nog := zeef(nog, lambda f, k, p: f.basis(k))):
            return uit
        wijken, buurt = self.locatie.bepaal(w)
        w.labels = []

        def controle(filt: Filter, k: Woning, p) -> str | None:
            # harde eisen, wijk, en wat dezelfde woning op een andere site liet zien
            return (filt.basis(k) or filt.wijk(k, wijken, buurt, definitief=True)
                    or oordeel_elders(k, self.opslag.elders(w, dagen, p)))

        if not (nog := zeef(nog, controle)):
            return uit
        # 3. woning uit een mail: de volledige advertentie op een andere site lezen (één keer, voor iedereen)
        if w.bron in ALERTBRONNEN:
            elders = self.opslag.elders(w, dagen)
            if not (elders and self._lees_elders(w, elders)):
                # nog niet elders gelezen: meteen bij Rentola opzoeken, die neemt het meeste van Pararius over (met tekst)
                self._zoek_op_rentola(w)
        gratis_bij = None
        if w.bron in BETAALD_REAGEREN:
            gratis_bij = self.opslag.gratis_bij(w, dagen, tuple(BETAALD_REAGEREN))
            if gratis_bij and gratis_bij[0] in ALERTBRONNEN:
                # dezelfde woning uit jouw mail: niet die link (logt in op jouw account; zo reageerde je broer op
                # 9 dec 2026 vanuit jouw account), maar de gewone advertentielink of de zoekpagina waar hij tussen staat
                uit_mail = copy.copy(w)
                uit_mail.bron, uit_mail.url = gratis_bij
                gratis_bij = (gratis_bij[0], openbare_link(uit_mail))
        # 4. per profiel het eindoordeel, op een verse kopie (met de tekst die er nu bij is)
        for p, filt in nog.items():
            k = kopie()
            reden = controle(filt, k, p) or filt.tekst(k)
            if not reden and eerste and k.geplaatst and k.geplaatst < datetime.now() - timedelta(hours=s["eerste_scan_max_uren"]):
                reden = "eerste scan: te oud"
            if not reden:
                k.gratis_bij = gratis_bij
                k.onzeker = onzeker_reden(k)  # wordt dan als kort 'zelf checken'-bericht gemeld
            uit[p] = (reden, k)
        return uit

    def _zoek_op_rentola(self, w: Woning) -> bool:
        """Woning uit een mail: dezelfde woning (straat, prijs, m²) bij Rentola zoeken en daar de tekst lezen."""
        rentola = self._bronnen.get("Rentola")
        if rentola is None or not w.prijs or not w.straat:
            return False
        try:
            kandidaten = rentola.zoek_prijs(self.web, w.prijs)
        except Exception as e:
            log.debug("Rentola-zoektocht voor %s mislukt: %s", w.straat, e)
            return False
        nummer = re.match(r"\d+", w.huisnummer or "")
        for k in kandidaten:
            if k.prijs != w.prijs or not zelfde_straat(w.straat, k.straat) or (w.m2 and k.m2 and abs(w.m2 - k.m2) > 3):
                continue
            if nummer and (knr := re.match(r"\d+", k.huisnummer or "")) and knr.group(0) != nummer.group(0):
                continue
            return self._lees_elders(w, ("Rentola", False, "", k.url))
        return False

    def _lees_elders(self, w: Woning, elders: tuple) -> bool:
        """Leest de volledige advertentie van dezelfde woning op een andere site en voegt de tekst toe aan de mailwoning."""
        andere_bron, _, _, url = elders
        bron = self._bronnen.get(andere_bron)
        if bron is None or not url:
            return False
        kopie = Woning(bron=andere_bron, id="controle", url=url, plaats=w.plaats)
        try:
            bron.details(self.web, kopie)
        except Exception as e:
            log.debug("Advertentie bij %s niet te lezen: %s", andere_bron, e)
            return False
        if not kopie.omschrijving:
            return False
        w.omschrijving = f"{w.omschrijving} {kopie.omschrijving}"
        # het aantal slaapkamers uit de volledige advertentie is betrouwbaarder dan 'kamers' uit de alert
        if kopie.slaapkamers is not None:
            w.slaapkamers = kopie.slaapkamers
        w.labels.append(f"✅ voorwaarden gecontroleerd via {andere_bron}")
        return True


def rapport(opslag: Opslag | None = None):
    """Overzicht uit het geheugen, voor de evaluatie. Links uit e-mailalerts loggen in op het account: die niet tonen."""
    opslag = opslag or Opslag(MAP / "data" / "woningzoeker.db")
    gemeld = opslag.db.execute(
        "SELECT tijd, bron, COALESCE(titel, ''), prijs, url FROM gezien WHERE gemeld = 1 ORDER BY tijd"
    ).fetchall()
    print(f"GEMELD: {len(gemeld)}")
    for tijd, bron, titel, prijs, url in gemeld:
        link = "(link uit de mail, niet getoond)" if bron in ALERTBRONNEN else url
        print(f"MELDING\t{tijd[:16]}\t{bron}\t{titel}\t{prijs}\t{link}")
    redenen = Counter()
    for (reden,) in opslag.db.execute("SELECT COALESCE(reden, '') FROM gezien WHERE gemeld = 0"):
        redenen[soort_reden(reden)] += 1
    print("AFGEWEZEN:", sum(redenen.values()))
    for soort, n in redenen.most_common(25):
        print(f"REDEN\t{n}\t{soort}")
    for profiel, gemeld, bekeken in opslag.per_profiel():
        print(f"PROFIEL\t{profiel}\t{gemeld or 0} gemeld\t{bekeken} beoordeeld")
    for dagen in (7, 30):
        totaal, direct, verzamel = opslag.dekking(dagen, ALERTBRONNEN, tuple(BETAALD_REAGEREN))
        if totaal:
            print(f"DEKKING\t{dagen} dagen\t{totaal} mailwoningen\tdirect bij een makelaar gezien: {direct} ({direct / totaal:.0%})"
                  f"\talleen via Rentola/Kamernet/Kamer.nl: {verzamel} ({verzamel / totaal:.0%})")


def test_makelaars():
    from .bronnen.makelaar import Makelaar

    web = Web()
    lijst = yaml.safe_load((MAP / "makelaars.yaml").read_text(encoding="utf-8"))["makelaars"]
    for m in lijst:
        b = Makelaar(**m)
        try:
            ws = b.zoek(web)
            status = "OK " if b.gezond(ws) else "?? "
            print(f"{status} {b.naam:22} {b.aantal_links:3} links, {len(ws):3} beschikbaar")
            for w in ws[:2]:
                print(f"       €{w.prijs} | {w.m2} m² | {w.straat} {w.huisnummer} | {w.url}")
        except Exception as e:
            print(f"FOUT {b.naam:22} {type(e).__name__}: {e}")


def test_gmail():
    from .bronnen.gmail import Gmail

    g = Gmail()
    if not g.adres or not g.wachtwoord:
        sys.exit("GMAIL_ADRES en GMAIL_APP_WACHTWOORD ontbreken in .env")
    # alleen lokaal: een kopie van de alerts, om de inlezer op de echte opmaak af te stemmen (data/ staat niet op GitHub)
    map_ = MAP / "data" / "alerts"
    map_.mkdir(parents=True, exist_ok=True)
    berichten = list(g.berichten())
    print(f"{len(berichten)} alertmail(s) van Pararius/Funda/Huurwoningen.nl in de afgelopen dagen:\n")
    for i, bericht in enumerate(berichten, 1):
        ws = g.uit_bericht(bericht)
        print(f"{i:2}. {bericht['Date'][:22]} | {str(bericht['From'])[:35]:35} | {str(bericht['Subject'])[:55]} → {len(ws)} woning(en) herkend")
        for w in ws:
            print(f"      €{w.prijs} {w.prijs_soort or '?'} | {w.m2} m² | kamers {w.kamers} slpk {w.slaapkamers} | {w.straat} {w.huisnummer} {w.postcode} | {w.url}")
        (map_ / f"alert-{i:02}.eml").write_bytes(bericht.as_bytes())
    if berichten:
        print(f"\nKopieën bewaard in {map_}")


def main():
    p = argparse.ArgumentParser(prog="woningzoeker")
    p.add_argument("--loop", action="store_true", help="blijf scannen")
    p.add_argument("--droog", action="store_true", help="toon matches hier, stuur niets en onthoud niets")
    p.add_argument("--test", action="store_true", help="stuur een testbericht naar Telegram")
    p.add_argument("--test-makelaars", action="store_true", help="controleer makelaars.yaml")
    p.add_argument("--test-gmail", action="store_true", help="toon wat er uit de e-mailalerts gelezen wordt")
    p.add_argument("--rapport", action="store_true", help="overzicht van wat er gemeld en afgewezen is")
    p.add_argument("--weekoverzicht", action="store_true", help="stuur het weekoverzicht nu naar je eigen groep")
    args = p.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    (MAP / "data").mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(message)s",
        datefmt="%d-%m %H:%M:%S",
        handlers=[
            logging.StreamHandler(sys.stdout),
            RotatingFileHandler(MAP / "data" / "woningzoeker.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8"),
        ],
    )
    laad_env()
    if args.test_makelaars:
        return test_makelaars()
    if args.rapport:
        return rapport()
    if args.test_gmail:
        return test_gmail()

    cfg = laad_config()
    profielen, profiel_fout = profielen_laden(cfg)
    melder, token = None, None
    if not args.droog:
        token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), profielen[0].chat_id
        if not token or not chat:
            if os.environ.get("GITHUB_ACTIONS") == "true":
                log.warning("Telegram is nog niet gekoppeld (secrets ontbreken); deze scan wordt overgeslagen.")
                return
            sys.exit("TELEGRAM_BOT_TOKEN en TELEGRAM_CHAT_ID ontbreken. Draai eerst: python setup_telegram.py")
        melder = Telegram(token, chat)
    if args.weekoverzicht:
        if not melder:
            sys.exit("--weekoverzicht verstuurt naar Telegram en kan niet samen met --droog")
        return Zoeker(cfg, melder, profielen, token).stuur_weekoverzicht()
    if args.test:
        melder.tekst("✅ De woningzoeker kan je berichten sturen.")
        print("Testbericht verstuurd.")
        return

    zoeker = Zoeker(cfg, melder, profielen, token)
    zoeker.profiel_fout = profiel_fout
    if len(profielen) > 1:
        log.info("Profielen: %s", ", ".join(p.naam for p in profielen))
    if args.loop and melder:
        melder.tekst("🟢 Woningzoeker gestart. Je krijgt hier een bericht zodra er een passende woning online komt.")
    while True:
        try:
            zoeker.scan(droog=args.droog)
        except Exception:
            log.exception("Scan mislukt")
        if not args.loop:
            break
        try:
            zoeker.cfg = laad_config()  # wijzigingen in config.yaml en de profielen gelden direct
            zoeker.profielen, zoeker.profiel_fout = profielen_laden(zoeker.cfg)
            zoeker.melders.clear()
        except Exception as e:
            log.error("config.yaml kon niet gelezen worden, oude instellingen blijven gelden: %s", e)
        s = zoeker.cfg["scan"]
        minuten = s["nacht_interval_minuten"] if datetime.now().hour < 7 else s["interval_minuten"]
        log.info("Volgende scan over %d minuten.", minuten)
        time.sleep(minuten * 60)


if __name__ == "__main__":
    main()
