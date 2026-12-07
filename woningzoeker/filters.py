"""Bepaalt of een woning aan jullie eisen voldoet (uitleg: docs/eisen.md, instellingen: config.yaml)."""

import re
from datetime import datetime, timedelta

from . import tekst as t
from .model import PRIJSSOORTEN, Woning

GEEN_WONING = {"kamer", "studio", "parkeerplaats", "garage", "berging", "woonboot ligplaats"}
MIDDENHUUR = (932.93, 1228.07)  # 2026; daarvoor is in Amsterdam een huisvestingsvergunning nodig
SHORT_STAY = timedelta(days=183)
LATER_BESCHIKBAAR = timedelta(days=60)

_FEE = re.compile(r"bemiddelingskosten|makelaarskosten|contractkosten|agency fee|agent'?s? fee|placement fee|booking fee", re.I)
_GEEN_FEE_VOOR = re.compile(r"\b(geen|no|zonder|without|free of|gratis)\b[^.]{0,15}$", re.I)
_GEEN_FEE_NA = re.compile(r"^\s*:?\s*(geen|nvt|n\.v\.t\.|none|nihil|€\s?0\b)", re.I)
_GEMEUBILEERD = re.compile(r"(?<!on)gemeubileerd|(?<!un)(?<!un-)(?<!semi-)(?<!semi )furnished", re.I)
_OOK_ONGEMEUBILEERD = re.compile(r"ongemeubileerd|unfurnished|gestoffeerd|upholstered|\bkaal\b|\bshell\b", re.I)
_DUUR = re.compile(r"(?:huurperiode|rental period|tijdelijk|temporary|contract|lease)[^.]{0,40}?\b(\d{1,2})\s*(maanden|months|jaar|years)\b", re.I)


# 'Geen studenten' in welke woorden ook. Echte zinnen die de vaste lijst miste (nov 2026):
# "Woningdelers en studenten behoren NIET tot onze doelgroep", "Woning wordt niet verhuurd aan studenten",
# "NIET BESCHIKBAAR VOOR STUDENTEN EN NIET BESCHIKBAAR VOOR DELEN", "(not with guarantors though)".
_WIE = (r"(?:students?|studenten|woningdel\w*|delers|sharers?|sharing|house ?shar\w*|garantst\w*|guarantors?|"
        r"ouderverklaring|friends-?contract\w*|(?:voor|om te|to) delen)")
_NEG = r"(?:niet|geen|not|no|nooit|never)"
# een woord zonder leesteken: 'Pets:' begint een nieuw kenmerk (Hausing: 'Students: allowed with guarantors Pets: not allowed')
_WOORD = r"(?:[^\s:.!?;,()]+\s+)"
_NIET_WELKOM = [
    # ontkenning eerst: 'niet beschikbaar voor studenten', 'geen woningdelers', 'not with guarantors'
    re.compile(rf"\b{_NEG}\s+{_WOORD}{{0,4}}{_WIE}\b", re.I),
    # ontkenning erna: 'studenten behoren niet tot onze doelgroep', 'Students: not allowed', 'delen niet mogelijk'
    re.compile(rf"\b(?:{_WIE}|delen):?\s+{_WOORD}{{0,3}}{_NEG}\s+{_WOORD}{{0,2}}(?:toegestaan|welkom|allowed|welcome|"
               r"accepted|geaccepteerd|mogelijk|possible|permitted|tot (?:onze|de) doelgroep|verstrekt|in aanmerking|eligible|"
               r"considered|gewenst)\b", re.I),
]
# wat wél mag: 'geen probleem voor studenten', 'garantsteller niet nodig', 'not only for students'
_GEEN_BEZWAAR = re.compile(r"geen (?:probleem|bezwaar)|no (?:problem|objection)|not a problem|niet (?:alleen|uitgesloten)|"
                           r"not (?:only|just|excluded)|\b(?:nodig|needed|vereist|required|necessary|noodzakelijk|verplicht)\b|"
                           r"discrimin", re.I)
_ZINSGRENS = ".!?;•|()"


_GROEP_VAN = [(re.compile(r"student|ouderverklaring", re.I), "studenten"), (re.compile(r"garant|guarant", re.I), "garantsteller")]


def niet_welkom(tekst: str, groepen=None) -> str:
    """Het stukje tekst dat zegt dat studenten, delers of garantstellers niet welkom zijn, of ''.

    groepen: alleen voor deze groepen kijken (studenten, delers, garantsteller); None = allemaal.
    """
    for p in _NIET_WELKOM:
        for m in p.finditer(tekst):
            groep = next((g for patroon, g in _GROEP_VAN if patroon.search(m.group(0))), "delers")
            if groepen is not None and groep not in groepen:
                continue
            begin = max(tekst.rfind(c, 0, m.start()) for c in _ZINSGRENS) + 1
            eind = min([i for i in (tekst.find(c, m.end()) for c in _ZINSGRENS) if i >= 0] or [len(tekst)])
            if not _GEEN_BEZWAAR.search(tekst[begin:eind]):
                return m.group(0).strip()
    return ""


# Alleen duidelijke zinnen: los 'tijdelijk' of 'temporary' blijft een label (⏳), want dat staat ook in
# 'tijdelijk niet beschikbaar' of 'temporary parking permit'.
_TIJDELIJK = re.compile(r"\btijdelijke? (?:huur(?:contract|overeenkomst)?|contract|overeenkomst|verhuur)\b|(?<!on)bepaalde tijd|"
                        r"\bfixed[- ]term\b|\btemporary (?:rental |lease |tenancy )?(?:contract|lease|rental|tenancy|agreement)\b|"
                        r"diplomatenclausule|diplomat(?:'s|ic)? clause", re.I)
_NIET_TIJDELIJK = re.compile(r"\b(?:geen|no|not|niet|zonder|without|nooit|never)\b[^.]{0,12}$", re.I)


def tijdelijk_contract(tekst: str, w: Woning) -> str:
    """Waarom het een tijdelijk contract is (einddatum of het stukje tekst), of ''."""
    if w.einddatum:
        return f"tot {w.einddatum:%d-%m-%Y}"
    for m in _TIJDELIJK.finditer(tekst):
        if not _NIET_TIJDELIJK.search(tekst[max(0, m.start() - 25): m.start()]):
            return f"'{m.group(0)}'"
    return ""


# Wat een profiel nodig heeft. Zonder profiel gelden alle groepen (zo werkte de zoeker voor één groep vrienden).
STANDAARD_EISEN = {"studenten": True, "delers": True, "garantsteller": True, "huurtoeslag": True, "personen": 2}


def _patronen(lijst):
    return [re.compile(p, re.I) for p in (lijst or [])]


def _labels(mapping):
    return [(re.compile(p, re.I), label) for p, label in (mapping or {}).items()]


def _volgorde(label: str) -> int:
    return 0 if label.startswith("⚠️") else 1 if label.startswith("🚩") else 2


class Filter:
    def __init__(self, cfg: dict):
        z = cfg["zoeken"]
        self.plaats = (z.get("plaats") or "").lower()
        # per aantal bewoners: {kaal, service, alles}, of één bedrag dat voor alle drie geldt
        self.budget = {int(n): g if isinstance(g, dict) else dict.fromkeys(PRIJSSOORTEN, g) for n, g in z["budget"].items()}
        self.max_bewoners = max(self.budget)
        self.min_bewoners = min(self.budget)
        self.geen_woning = {x.lower() for x in z.get("soorten_uitsluiten") or GEEN_WONING}
        self.min_slaapkamers = z.get("min_slaapkamers", 0)
        self.min_kamers = z.get("min_kamers", 0)
        self.min_m2 = z.get("min_m2", 0)
        self.gemeubileerd = z.get("gemeubileerd", "label")
        self.wijken = {x.lower() for x in z.get("wijken") or []}
        self.buurten_uit = {x.lower() for x in z.get("buurten_uitsluiten") or []}
        # wijken waar maar een deel van meedoet: {wijk: [buurten]} (profiel met een eigen gebied, dec 2026)
        self.deels = {str(wk).lower(): {b.lower() for b in lijst or []} for wk, lijst in (z.get("buurten") or {}).items()}
        self.tijdelijk = z.get("tijdelijk", "label")
        self.toeslag = (cfg.get("huurtoeslag") or {}).get("per_maand", 0)
        tk = cfg.get("tekst") or {}
        eisen = {**STANDAARD_EISEN, **(cfg.get("eisen") or {})}
        self.groepen = {"altijd"} | {g for g in ("studenten", "delers", "garantsteller", "huurtoeslag") if eisen[g]}
        if eisen["personen"] >= 2:
            self.groepen.add("samen")
        self.garantsteller_nodig = bool(eisen["garantsteller"])
        self.personen = int(eisen["personen"])
        uitsluiten = tk.get("uitsluiten") or {}
        if isinstance(uitsluiten, list):  # oude config: één lijst, geldt altijd
            uitsluiten = {"altijd": uitsluiten}
        self.uitsluiten = [p for groep, lijst in uitsluiten.items() if groep in self.groepen for p in _patronen(lijst)]
        self.inkomenseis = _patronen(tk.get("inkomenseis"))
        self.garantsteller = _patronen(tk.get("garantsteller"))
        self.oplichting = _patronen(tk.get("oplichting"))
        self.labels = _labels(tk.get("pluspunten")) + _labels(tk.get("letop")) + _labels(tk.get("rode_vlaggen"))
        self.beleid = cfg.get("makelaarbeleid") or {}

    # --- budget ---

    def bewoners(self, w: Woning) -> int:
        """Hoeveel mensen er maximaal kunnen wonen: één per slaapkamer (minimaal het kleinste aantal uit het budget)."""
        slpk = w.slaapkamers if w.slaapkamers is not None else (w.kamers - 1 if w.kamers else self.min_bewoners)
        return max(self.min_bewoners, min(slpk, self.max_bewoners))

    def grens(self, bewoners: int, soort: str | None) -> int:
        return self.budget[bewoners][soort or "kaal"]

    def nodig_bewoners(self, w: Woning) -> int | None:
        """Met hoeveel bewoners de woning binnen het budget valt, of None als dat nooit lukt."""
        for n in range(self.min_bewoners, self.bewoners(w) + 1):
            if n in self.budget and w.prijs <= self.grens(n, w.prijs_soort):
                return n
        return None

    def per_persoon(self, w: Woning, bewoners: int) -> float:
        return (w.prijs - self.toeslag) / bewoners

    # --- harde eisen ---

    def basis(self, w: Woning, voorlopig: bool = False) -> str | None:
        """Snelle controle op de harde eisen. Geeft de reden van afwijzing, of None als hij door mag.

        voorlopig: controle op alleen de gegevens uit de lijst; wat ontbreekt (zoals de prijs) komt misschien nog
        van de advertentiepagina, dus dat is nog geen reden om af te wijzen.
        """
        if self.plaats and w.plaats and w.plaats.lower() != self.plaats:
            return f"ligt in {w.plaats}"
        if w.soort in self.geen_woning:
            return f"is een {w.soort}"
        if w.status:
            return w.status
        beleid = self.beleid.get(w.bron) or {}
        if beleid.get("uitsluiten") and self.geldt(beleid.get("geldt_voor")):
            return f"voorwaarden: {w.bron}: {beleid['uitsluiten']}"
        if w.afgewezen and self.geldt([w.afgewezen_voor] if w.afgewezen_voor else None):
            return f"voorwaarden: {w.afgewezen}"
        if w.prijs is None:
            return None if voorlopig else "geen prijs"
        onbekend = w.slaapkamers is None and w.kamers is None
        if voorlopig and onbekend and w.prijs <= self.grens(self.max_bewoners, w.prijs_soort):
            pass  # misschien 3 of 4 slaapkamers: eerst de advertentie lezen (ViaDaan, Veerstraat €3000, 8 nov)
        elif self.nodig_bewoners(w) is None:
            n = self.bewoners(w)
            return f"te duur (€{w.prijs} {w.prijs_soort or 'kaal'}, max €{self.grens(n, w.prijs_soort)} bij {n} slaapkamers)"
        if w.slaapkamers is not None:
            if w.slaapkamers < self.min_slaapkamers:
                return f"{w.slaapkamers} slaapkamer(s)"
        elif w.kamers is not None:
            if w.kamers < self.min_kamers:
                return f"{w.kamers} kamer(s)"
        elif not voorlopig:
            # de advertentiepagina is gelezen en nog steeds geen aantal kamers: dan is 2 slaapkamers niet zeker
            return "aantal slaapkamers onbekend"
        if w.m2 is not None and 0 < w.m2 < self.min_m2:
            return f"te klein ({w.m2} m²)"
        if w.inschrijving is False:
            return "inschrijven niet mogelijk"
        if w.max_personen is not None and w.max_personen < self.personen:
            return f"max {w.max_personen} persoon"
        if w.beschikbaar and w.einddatum and w.einddatum - w.beschikbaar < SHORT_STAY:
            return f"short stay (tot {w.einddatum:%d-%m-%Y})"
        return None

    def geldt(self, groepen) -> bool:
        """Geldt een regel voor deze groepen voor dit profiel? Geen groepen genoemd = altijd."""
        return not groepen or any(g in self.groepen for g in groepen)

    def _buurt_past(self, wijk: str, buurt: str) -> bool:
        if wijk.lower() in self.wijken:
            return buurt.lower() not in self.buurten_uit
        return buurt.lower() in self.deels.get(wijk.lower(), ())

    def wijk(self, w: Woning, wijken: list[str], buurt: str, definitief: bool) -> str | None:
        if not wijken:
            return "wijk onbekend" if definitief else None
        goed = [x for x in wijken if x.lower() in self.wijken or x.lower() in self.deels]
        if not goed:
            return f"wijk {', '.join(wijken[:3])}"
        # binnen de goede wijken: welke buurten zijn mogelijk, en welke daarvan doen mee
        paren = [p for p in w.buurten if p[0].lower() in self.wijken or p[0].lower() in self.deels] \
            or ([(goed[0], buurt)] if buurt else [])
        toegestaan = [p for p in paren if self._buurt_past(*p)]
        if paren and not toegestaan:
            return f"buurt {paren[0][1]}"
        w.wijk, w.buurt = toegestaan[0] if toegestaan else (goed[0], buurt)
        if len(wijken) > 1:
            w.labels.append("📍 straat loopt door meerdere wijken, check het adres")
        elif len(toegestaan) < len(paren):
            uit = ", ".join(sorted({p[1] for p in paren} - {p[1] for p in toegestaan}))
            w.labels.append(f"📍 straat loopt deels door {uit}, check het adres")
        elif not paren and goed[0].lower() in self.deels:
            w.labels.append("📍 buurt onbekend: ligt misschien buiten jullie gebied, check het adres")
        return None

    # --- tekst van de advertentie ---

    def tekst(self, w: Woning) -> str | None:
        """Past de uitsluitingen uit config.yaml toe en zet de labels. Geeft de reden van afwijzing of None."""
        # dubbele spaties en regeleindes plat maken: 'No  students' moet ook herkend worden
        tekst = re.sub(r"\s+", " ", w.omschrijving or "")
        for p in self.uitsluiten:
            if m := p.search(tekst):
                return f"tekst: '{m.group(0)}'"
        if zin := niet_welkom(tekst, self.groepen):
            return f"tekst: '{zin}'"
        if self.tijdelijk == "uitsluiten" and (zin := tijdelijk_contract(tekst, w)):
            return f"tijdelijk contract ({zin})"

        labels = list(w.labels) + [o for o in w.opmerkingen if o not in w.labels]
        if label := (self.beleid.get(w.bron) or {}).get("label"):
            labels.append(label)
        if _GEMEUBILEERD.search(tekst):
            if _OOK_ONGEMEUBILEERD.search(tekst):
                labels.append("🛋 gemeubileerd, mogelijk ook zonder meubels: vraag het na")
            elif self.gemeubileerd == "uitsluiten":
                return "gemeubileerd"
            else:
                labels.append("🛋 gemeubileerd")
        self._inkomen(tekst, labels)
        for p, label in self.labels:
            if p.search(tekst) and label not in labels:
                labels.append(label)
        if "⏳ tijdelijk contract" in labels:
            duur = f"tot {w.einddatum:%d-%m-%Y}" if w.einddatum else ""
            if not duur and (m := _DUUR.search(tekst)):
                duur = f"{m.group(1)} {m.group(2)}"
            if duur:
                labels[labels.index("⏳ tijdelijk contract")] = f"⏳ tijdelijk contract ({duur})"

        n = self.nodig_bewoners(w) or self.min_bewoners
        if n > self.min_bewoners:
            labels.append(f"👥 alleen betaalbaar met {n} personen" + (" (verhuurder heeft dan een omzettingsvergunning nodig)" if n > 2 else ""))
        if (w.prijs_soort in (None, "kaal") and MIDDENHUUR[0] <= w.prijs <= MIDDENHUUR[1]) or re.search(r"middenhuur|middeldure huur|mid-?rent", tekst, re.I):
            labels.append("🏷 middenhuur: je hebt een huisvestingsvergunning van de gemeente nodig")
        if w.prijs < MIDDENHUUR[0]:
            labels.append("🚩 erg lage huur: waarschijnlijk sociale huur of een kamer, check of de advertentie klopt")
        if w.beschikbaar and w.beschikbaar - datetime.now() > LATER_BESCHIKBAAR:
            labels.append(f"📅 pas beschikbaar per {w.beschikbaar:%d-%m-%Y}")
        if (borg := t.borg_maanden(tekst, w.prijs)) and borg > 2.05:
            labels.append(f"🚩 waarborgsom {borg:.1f}× de huur: meer dan 2 maanden is niet toegestaan")
        if any(not _GEEN_FEE_VOOR.search(tekst[max(0, m.start() - 30): m.start()]) and not _GEEN_FEE_NA.search(tekst[m.end(): m.end() + 20])
               for m in _FEE.finditer(tekst)):
            labels.append("🚩 bemiddelingskosten voor de huurder: meestal niet toegestaan")
        if any(p.search(tekst) for p in self.oplichting):
            labels.append("🚩 signalen van oplichting: betaal nooit vóór bezichtiging en sleutels")
        w.labels = sorted(dict.fromkeys(labels), key=_volgorde)
        return None

    def _inkomen(self, tekst: str, labels: list[str]):
        """Inkomenseis met garantsteller → 🤝; zonder vermelding van garantsteller → grote waarschuwing."""
        eis = next((m for p in self.inkomenseis if (m := p.search(tekst))), None)
        garant = any(p.search(tekst) for p in self.garantsteller)
        if eis:
            keer = eis.group(1) if eis.lastindex and re.fullmatch(r"[\d.,]+", eis.group(1) or "") else ""
            eis_tekst = f"{keer}× huur" if keer else "genoemd"
            if garant:
                labels.append(f"🤝 garantsteller mogelijk (inkomenseis {eis_tekst})")
            elif self.garantsteller_nodig:
                labels.append(f"⚠️ INKOMENSEIS {eis_tekst.upper()} – GARANTSTELLER NIET GENOEMD, VRAAG DIT EERST NA")
            else:
                labels.append(f"💼 inkomenseis {eis_tekst}")
        elif garant:
            labels.append("🤝 garantsteller mogelijk")
