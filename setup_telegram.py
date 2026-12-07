"""Koppelt de woningzoeker aan jouw Telegram.

    python setup_telegram.py           bot aanmaken en aan je eigen chat koppelen
    python setup_telegram.py --groep   meldingen voortaan naar een groep sturen (bot moet al in de groep zitten)
    python setup_telegram.py --profiel NAAM ["groepsnaam"]
                                       een groep koppelen aan een (nieuw) profiel in profielen.yaml, en de profielen
                                       doorgeven aan GitHub; jouw eigen groep blijft zoals hij is
    python setup_telegram.py --profielen
                                       profielen.yaml controleren en doorgeven aan GitHub (na het aanpassen van eisen)
"""

import getpass
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests
import yaml

MAP = Path(__file__).resolve().parent
ENV = MAP / ".env"
PROFIELEN = MAP / "profielen.yaml"
KOP = ("# Zoekprofielen (uitleg: docs/profielen.md). Staat niet op GitHub; doorgeven met: python setup_telegram.py --profielen\n"
       "# Het eerste profiel is het hoofdprofiel: jouw eigen groep (chat_id uit TELEGRAM_CHAT_ID).\n")
GH = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"


def api(token, methode, **params):
    return requests.get(f"https://api.telegram.org/bot{token}/{methode}", params=params, timeout=40).json()


def bewaar(waarden: dict):
    regels = ENV.read_text(encoding="utf-8").splitlines() if ENV.exists() else []
    regels = [r for r in regels if r.split("=", 1)[0].strip() not in waarden]
    regels += [f"{k}={v}" for k, v in waarden.items()]
    ENV.write_text("\n".join(regels) + "\n", encoding="utf-8")


def lees_env() -> dict:
    regels = ENV.read_text(encoding="utf-8").splitlines() if ENV.exists() else []
    return dict(r.split("=", 1) for r in regels if "=" in r and not r.lstrip().startswith("#"))


def groep(koppel=None, overslaan=(), titel: str = ""):
    """Zoekt de groep waar de bot in zit en stuurt de meldingen voortaan daarheen (ook op GitHub).

    overslaan: groepen die al gekoppeld zijn (bv. de hoofdgroep); titel: alleen groepen met dit in hun naam.
    """
    koppel = koppel or koppel_groep
    overslaan = {str(x) for x in overslaan if x}
    token = lees_env().get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        sys.exit("Er staat nog geen bot in .env. Draai eerst: python setup_telegram.py")
    naam = api(token, "getMe")["result"]["username"]
    print(f"Zorg dat @{naam} in de groep zit en stuur daar dit bericht:  /start@{naam}")
    print("Ik wacht maximaal 3 minuten...")
    eind, offset, weg = time.time() + 180, None, set()
    while time.time() < eind:
        gevonden = {}
        updates = api(token, "getUpdates", timeout=20, offset=offset, allowed_updates='["message","my_chat_member"]').get("result", [])
        if updates:  # verwerkt: de volgende keer wachten op nieuwe, in plaats van steeds dezelfde opnieuw te krijgen
            offset = max(u["update_id"] for u in updates) + 1
        for update in updates:
            for soort in ("message", "my_chat_member"):
                d = update.get(soort) or {}
                chat = d.get("chat") or {}
                # groep die een supergroep werd (bv. na 'alleen-lezen'), of waar de bot uit is: niet meer kiezen
                status = (d.get("new_chat_member") or {}).get("status")
                if d.get("migrate_to_chat_id") or status in ("left", "kicked"):
                    weg.add(chat.get("id"))
                elif status:
                    weg.discard(chat.get("id"))  # later opnieuw toegevoegd
                if (chat.get("type") in ("group", "supergroup") and str(chat["id"]) not in overslaan
                        and titel.lower() in (chat.get("title") or "").lower()):
                    gevonden[chat["id"]] = chat
        gevonden = {k: v for k, v in gevonden.items() if k not in weg}
        if len(gevonden) > 1:
            namen = ", ".join(f"'{c.get('title', '')}'" for c in gevonden.values())
            sys.exit(f"Meerdere groepen gevonden: {namen}. Zet de naam van de juiste groep erachter, "
                     f'bv.: python setup_telegram.py --profiel broer "{next(iter(gevonden.values())).get("title", "")}"')
        if gevonden:
            return koppel(token, next(iter(gevonden.values())))
    sys.exit("Geen groep gevonden. Zit de bot in de groep en heb je /start@" + naam + " gestuurd? Probeer het opnieuw.")


def koppel_groep(token: str, chat: dict):
    chat_id = chat["id"]
    antwoord = api(token, "sendMessage", chat_id=chat_id, text="✅ Gekoppeld! Vanaf nu komen de woningmeldingen in deze groep.")
    nieuw = (antwoord.get("parameters") or {}).get("migrate_to_chat_id")
    if nieuw:  # Telegram heeft de groep omgezet naar een supergroep, met een nieuw ID
        chat_id = nieuw
        antwoord = api(token, "sendMessage", chat_id=chat_id, text="✅ Gekoppeld! Vanaf nu komen de woningmeldingen in deze groep.")
    if not antwoord.get("ok"):
        sys.exit(f"Kon geen bericht in de groep zetten: {antwoord.get('description')}")
    bewaar({"TELEGRAM_CHAT_ID": chat_id})
    print(f"\nGekoppeld met de groep '{chat.get('title', '')}'. Opgeslagen in .env.")
    print("De scan op GitHub krijgt het nieuwe adres...")
    if subprocess.run([GH, "secret", "set", "TELEGRAM_CHAT_ID", "--body", str(chat_id)], cwd=MAP).returncode != 0:
        sys.exit("Doorgeven aan GitHub is niet gelukt. Probeer: gh secret set -f .env")
    print("Klaar! De volgende scan stuurt zijn meldingen naar de groep.")


def lees_profielen() -> list[dict]:
    if not PROFIELEN.exists():
        return [{"naam": "hoofd"}]
    data = yaml.safe_load(PROFIELEN.read_text(encoding="utf-8"))
    return (data.get("profielen") if isinstance(data, dict) else data) or [{"naam": "hoofd"}]


def profielen_naar_github():
    """Controleert profielen.yaml zoals de zoeker hem leest, en zet hem in de GitHub-secret PROFIELEN."""
    sys.path.insert(0, str(MAP))
    from woningzoeker.profielen import laad_profielen

    tekst = PROFIELEN.read_text(encoding="utf-8")
    cfg = yaml.safe_load((MAP / "config.yaml").read_text(encoding="utf-8"))
    try:
        profielen = laad_profielen(cfg, tekst, lees_env().get("TELEGRAM_CHAT_ID", "").strip() or "-")
    except Exception as e:
        sys.exit(f"profielen.yaml klopt niet: {e}")
    for p in profielen:
        print(f"  {p.naam:12} {'(hoofdprofiel) ' if p.hoofd else ''}eisen: {p.cfg.get('eisen') or 'zoals config.yaml'}")
    # als UTF-8-bytes: met text=True gebruikt Windows cp1252, en dan weigert GitHub de secret ('Chassébuurt', 7 dec)
    if subprocess.run([GH, "secret", "set", "PROFIELEN"], input=tekst.encode("utf-8"), cwd=MAP).returncode != 0:
        sys.exit("Doorgeven aan GitHub is niet gelukt. Is 'gh' ingelogd? Probeer: gh auth status")
    print("Doorgegeven aan GitHub. De volgende scan gebruikt deze profielen.")


def profiel(naam: str, titel: str = ""):
    """Koppelt een groep aan profiel 'naam' (maakt het aan als het nog niet bestaat) en geeft alles door aan GitHub.

    De hoofdgroep en groepen van andere profielen worden nooit gekozen, ook al heeft de bot daar berichten.
    """
    lijst = lees_profielen()
    al_gekoppeld = [lees_env().get("TELEGRAM_CHAT_ID", "").strip()] + [p.get("chat_id") for p in lijst]
    if lijst[0].get("naam") == naam:
        sys.exit(f"{naam} is het hoofdprofiel; die groep koppel je met: python setup_telegram.py --groep")

    def koppel(token, chat):
        tekst = f"✅ Gekoppeld aan zoekprofiel '{naam}'. Zodra de eisen erin staan, komen hier de woningmeldingen."
        antwoord = api(token, "sendMessage", chat_id=chat["id"], text=tekst)
        chat_id = (antwoord.get("parameters") or {}).get("migrate_to_chat_id") or chat["id"]
        if chat_id != chat["id"]:  # Telegram heeft de groep omgezet naar een supergroep, met een nieuw ID
            antwoord = api(token, "sendMessage", chat_id=chat_id, text=tekst)
        if not antwoord.get("ok"):
            sys.exit(f"Kon geen bericht in de groep zetten: {antwoord.get('description')}")
        p = next((x for x in lijst if x.get("naam") == naam), None)
        if p is None:
            p = {"naam": naam, "actief": False}  # pas aan als de eisen erin staan
            lijst.append(p)
        p["chat_id"] = str(chat_id)
        PROFIELEN.write_text(KOP + yaml.safe_dump({"profielen": lijst}, allow_unicode=True, sort_keys=False), encoding="utf-8")
        print(f"\nGroep '{chat.get('title', '')}' gekoppeld aan profiel {naam} (opgeslagen in profielen.yaml).")
        if p.get("actief") is False:
            print("Het profiel staat nog uit (actief: false) tot de eisen erin staan.")
        profielen_naar_github()

    groep(koppel, overslaan=al_gekoppeld, titel=titel)


def main():
    print(
        "Stap 1: open Telegram op je telefoon en zoek @BotFather (met blauw vinkje).\n"
        "Stap 2: stuur /newbot, kies een naam (bv. 'Mijn Woningzoeker') en een gebruikersnaam die eindigt op 'bot'.\n"
        "Stap 3: BotFather stuurt je een token, zoiets als 123456789:ABCdef...\n"
    )
    token = getpass.getpass("Plak hier het token en druk op Enter (je ziet niets tijdens het plakken, dat klopt): ").strip()
    mij = api(token, "getMe")
    if not mij.get("ok"):
        sys.exit("Dat token werkt niet. Kopieer het nog eens precies uit het bericht van BotFather.")
    naam = mij["result"]["username"]
    print(f"\nGelukt, je bot heet @{naam}.")
    print(f"Stap 4: open in Telegram de chat met @{naam}, druk op Start en stuur een bericht (bv. 'hoi').")
    print("Ik wacht maximaal 3 minuten op je bericht...")

    eind = time.time() + 180
    while time.time() < eind:
        for update in api(token, "getUpdates", timeout=20).get("result", []):
            chat = (update.get("message") or {}).get("chat") or {}
            if chat.get("id"):
                bewaar({"TELEGRAM_BOT_TOKEN": token, "TELEGRAM_CHAT_ID": chat["id"]})
                api(token, "sendMessage", chat_id=chat["id"], text="✅ Gekoppeld! Hier komen je woningmeldingen.")
                print(f"\nGekoppeld met {chat.get('first_name', 'jou')}. Opgeslagen in .env, je krijgt nu een testbericht.")
                return
    sys.exit("Geen bericht ontvangen. Draai het script opnieuw en stuur je bot een bericht.")


if __name__ == "__main__":
    if "--groep" in sys.argv:
        groep()
    elif "--profiel" in sys.argv:
        i = sys.argv.index("--profiel")
        if i + 1 >= len(sys.argv):
            sys.exit("Geef de naam van het profiel, bv.: python setup_telegram.py --profiel broer")
        titel = sys.argv[i + 2] if i + 2 < len(sys.argv) and not sys.argv[i + 2].startswith("--") else ""
        profiel(sys.argv[i + 1], titel)
    elif "--profielen" in sys.argv:
        profielen_naar_github()
    else:
        main()
