"""Profielen: wie zoekt wat, en naar welke Telegram-groep de meldingen gaan (uitleg: docs/profielen.md).

Eén zoeker bekijkt alle sites één keer en beoordeelt elke advertentie per profiel. De profielen staan niet in deze
openbare repository, maar in de GitHub-secret PROFIELEN of lokaal in profielen.yaml (staat in .gitignore).
Zonder profielen is er één profiel: config.yaml met TELEGRAM_CHAT_ID, zoals de zoeker altijd werkte.

Het eerste profiel is het hoofdprofiel: zijn geheugen is dat van vóór de profielen, en zijn groep krijgt ook de
berichten over storingen. Zet daar dus altijd je eigen groep neer.
"""

import copy
import logging
from dataclasses import dataclass

import yaml

from .filters import STANDAARD_EISEN

log = logging.getLogger(__name__)

VELDEN = {"naam", "chat_id", "actief", "zoeken", "huurtoeslag", "eisen"}


@dataclass
class Profiel:
    naam: str
    cfg: dict  # config.yaml, met de eigen zoekwensen en eisen van dit profiel eroverheen
    chat_id: str
    hoofd: bool = False

    @property
    def sleutel(self) -> str | None:
        """Hoe het geheugen dit profiel kent: None voor het hoofdprofiel, anders de naam."""
        return None if self.hoofd else self.naam


def samenvoegen(basis: dict, eigen: dict) -> dict:
    """config.yaml met de instellingen van één profiel erover. 'zoeken' en 'huurtoeslag' per onderdeel:
    een profiel met alleen een eigen budget houdt de wijken uit config.yaml."""
    cfg = copy.deepcopy(basis)
    for deel in ("zoeken", "huurtoeslag"):
        if eigen.get(deel):
            cfg[deel] = {**(cfg.get(deel) or {}), **eigen[deel]}
    if eigen.get("eisen") is not None:
        cfg["eisen"] = dict(eigen["eisen"])
    return cfg


def laad_profielen(cfg: dict, tekst: str | None, chat_standaard: str = "") -> list[Profiel]:
    """Profielen uit YAML-tekst (een lijst, of {profielen: [...]}). Zonder tekst: alleen het hoofdprofiel."""
    if not (tekst or "").strip():
        return [Profiel("standaard", cfg, chat_standaard or "", hoofd=True)]
    data = yaml.safe_load(tekst)
    lijst = data.get("profielen") if isinstance(data, dict) else data
    if not isinstance(lijst, list) or not lijst:
        raise ValueError("geen lijst met profielen gevonden")
    uit, namen = [], set()
    for i, p in enumerate(lijst):
        if not isinstance(p, dict) or not p.get("naam"):
            raise ValueError(f"profiel {i + 1} heeft geen naam")
        naam = str(p["naam"]).strip()
        if naam in namen:
            raise ValueError(f"de naam {naam} staat er twee keer in")
        namen.add(naam)
        if onbekend := set(p) - VELDEN:
            log.warning("Profiel %s: onbekende velden %s worden overgeslagen", naam, ", ".join(sorted(onbekend)))
        if onbekend := set(p.get("eisen") or {}) - set(STANDAARD_EISEN):
            log.warning("Profiel %s: onbekende eisen %s worden overgeslagen", naam, ", ".join(sorted(onbekend)))
        hoofd = i == 0
        if p.get("actief") is False and not hoofd:
            continue
        chat = str(p.get("chat_id") or (chat_standaard if hoofd else "") or "").strip()
        if not chat:
            raise ValueError(f"profiel {naam} heeft geen chat_id")
        uit.append(Profiel(naam, samenvoegen(cfg, p), chat, hoofd=hoofd))
    return uit
