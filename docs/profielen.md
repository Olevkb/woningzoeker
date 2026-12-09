# Profielen: één zoeker voor meerdere mensen

Sinds 7 december 2026 kan de zoeker voor meerdere mensen tegelijk zoeken. Hij bekijkt elke site één keer en
beoordeelt elke advertentie per profiel. Elk profiel heeft zijn eigen eisen en zijn eigen Telegram-groep; de bot
is voor iedereen dezelfde.

## Waar de profielen staan

- **Op GitHub:** in de secret `PROFIELEN` (Settings → Secrets → Actions). Niet in de repository zelf: die is openbaar.
- **Lokaal:** in `profielen.yaml` naast `config.yaml` (staat in `.gitignore`).
- Geen profielen? Dan draait alleen het hoofdprofiel: `config.yaml` met de groep uit `TELEGRAM_CHAT_ID`, zoals altijd.

Het **eerste profiel is het hoofdprofiel**: dat is jouw eigen groep. Het gebruikt het geheugen van vóór de profielen
en krijgt ook de berichten over storingen en gewijzigde voorwaarden van makelaars. Laat daar `chat_id` weg: dan
geldt `TELEGRAM_CHAT_ID`.

Is `PROFIELEN` niet te lezen (bv. een tikfout), dan draait alleen het hoofdprofiel en krijg je daar één bericht over.

## Een profiel toevoegen

Afgesproken werkwijze (7 december): profielen maken we samen met Claude, omdat wensen vaak niet precies op wijken
vallen ("De Pijp, maar niet ten zuiden van de Ceintuurbaan").

1. **Jij:** maak in Telegram een groep met de persoon (of de mensen) en voeg de bot toe. Naam van de groep:
   `Woningzoeker · <voornaam>` (alleen de leden zien die). Alleen-lezen: groep → Bewerken → Rechten → "Berichten
   sturen" uit, en maak de bot beheerder (alle beheerrechten mogen uit). Doe dit vóór het koppelen: Telegram geeft
   een groep bij zulke instellingen soms een nieuw ID.
2. **Jij:** stuur Claude de antwoorden op de vragenlijst hieronder, in je eigen woorden.
3. **Claude:** koppelt de groep (`python setup_telegram.py --profiel broer`, in de map van de woningzoeker op je
   laptop), zet de wensen om in een profiel met de officiële wijk- en buurtnamen, kijkt met een droge run wat het
   profiel de afgelopen dagen gekregen zou hebben, en zet het aan met `python setup_telegram.py --profielen`.
4. Bij de volgende scan krijgt de groep een welkomstbericht en de passende woningen die de zoeker de afgelopen
   48 uur al zag (maximaal 60 advertenties per scan, dus het kan een paar scans duren). Daarna alleen nieuwe.
5. **Jij:** zet voor de nieuwe zoekopdracht ook alerts aan op Pararius en Funda, op hetzelfde Gmail-adres. De
   bestaande alerts zijn op jouw eigen zoekopdracht afgestemd; zonder eigen alerts mist het profiel de mailwoningen.
   Claude maakt de links, verdeeld over zones (zie de limieten hieronder).

Bij het koppelen worden de hoofdgroep en de groepen van andere profielen overgeslagen. Zijn er twee nieuwe groepen,
zet dan de naam van de groep erachter: `python setup_telegram.py --profiel broer "Huis broer"`.

**Limieten van de mailalerts** (gezien op 8 december 2026):

- Een Pararius-mail toont **maximaal 5 woningen**, een Funda-mail **maximaal 10**. De rest staat alleen achter
  "Bekijk alle woningen", en die ziet de zoeker niet. Daarom wordt een groot gebied opgesplitst in zones: bij Pararius
  één stadsdeel of wijk per zoekopdracht, bij Funda een lijst buurten per zoekopdracht. Een woning die in meer mails
  staat, wordt één keer gemeld; woningen buiten het gebied van een profiel filtert de zoeker zelf weg.
- Funda bewaart **maximaal 5 zoekopdrachten per account**. Meer nodig? Maak een extra Funda-account aan op een
  plus-adres van hetzelfde Gmail, bijvoorbeeld `jouwnaam+broer@gmail.com`. Die mails komen in dezelfde inbox, en de
  zoeker haalt mails op afzender op, niet op ontvanger. Of Funda meerdere accounts goedvindt: voor eigen rekening.
- De eerste mail na het aanmaken bevat vaak alles wat er al online staat. Kijk daarna een paar dagen naar de
  onderwerpregels: blijven de aantallen ruim onder de 5 (Pararius) of 10 (Funda), dan kunnen zones samen en heb je
  plekken over.
- Zoekopdrachten van het ene profiel leveren ook woningen op voor de andere profielen, als die bij hun eisen passen.

**Gedeelde zoekopdrachten** (sinds 9 december 2026, bij drie profielen): de zoekopdrachten horen niet meer bij één
profiel, maar bij een gebied. Bij Funda zijn er 5 zones (Centrum; Oud-Zuid; De Pijp, Rivierenbuurt, Zuidas en
Buitenveldert; West; Oost) die samen de buurten van alle profielen dekken. De prijsgrens per zone is het hoogste budget
(incl. servicekosten) van de profielen die daar zoeken. Komt er een profiel bij, dan kijkt Claude of zijn buurten en
budget al gedekt zijn, en past anders de zone of de prijsgrens aan. Nadeel: in een zone met een hoge grens staan ook
woningen die voor een profiel met een kleiner budget te duur zijn, en die nemen plekken in de mail in. Raken de
Funda-mails vaak vol (10), dan een zone splitsen en een andere samenvoegen.

## Wat er in een profiel staat

Alles is optioneel behalve `naam` (en `chat_id`, behalve bij het hoofdprofiel). Wat er niet staat, komt uit
`config.yaml`.

```yaml
profielen:
  - naam: hoofd                # jouw groep; chat_id uit TELEGRAM_CHAT_ID

  - naam: broer                # bijnaam: hij komt in het logboek van GitHub, en dat is openbaar
    chat_id: "-1001234567890"  # wordt ingevuld door setup_telegram.py --profiel
    zoeken:                    # zelfde velden als 'zoeken' in config.yaml; per veld vervangen
      budget:
        1: 1600                # één bedrag = voor kale huur, incl. service en incl. alles hetzelfde
      min_slaapkamers: 1
      min_kamers: 2
      min_m2: 30
      gemeubileerd: label      # of: uitsluiten
      tijdelijk: uitsluiten    # standaard: label (⏳); uitsluiten = 'bepaalde tijd', 'tijdelijk huurcontract', einddatum vallen af
      soorten_uitsluiten: [kamer, parkeerplaats, garage, berging, woonboot ligplaats]  # studio mag dan wel
      wijken: [Oude Pijp, Nieuwe Pijp, Zuid Pijp]   # hele wijken
      buurten:                 # plus losse buurten uit wijken die maar voor een deel meedoen
        Slotervaart-Noord: [Jacob Geelbuurt, Oostoever Sloterplas]
      buurten_uitsluiten: []   # anders gelden die van config.yaml (Westerdokseiland, ...)
    huurtoeslag:
      per_maand: 0
    eisen:
      studenten: false         # true = advertenties die studenten weren vallen af
      delers: false            # true = 'geen woningdelers', 'alleen stellen' vallen af
      garantsteller: false     # true = 'geen garantsteller', 'eigen inkomen vereist' vallen af
      huurtoeslag: false       # true = 'huurtoeslag niet mogelijk' valt af
      personen: 1              # 2 of meer: woningen 'voor 1 persoon' vallen af

  - naam: oud-profiel
    chat_id: "-1009876543210"
    actief: false              # tijdelijk uit
```

Zonder `eisen` gelden ze allemaal (zo zoekt het hoofdprofiel). De regels zelf staan in `config.yaml` onder
`tekst.uitsluiten`, in groepen: `altijd` (koop, short stay, onzelfstandig, ...) geldt voor iedereen.

**Gebied.** Een gebied dat iemand met straten beschrijft ("van de Johan Huizingalaan tot de Nassaukade") zet Claude om
in buurten: de officiële buurtgrenzen (CBS, via PDOK) naast de lijn uit de beschrijving, met een kaart om na te kijken.
Een buurt doet mee als hij grotendeels binnen de lijn ligt; twijfelgevallen staan apart op de kaart. Een advertentie
waarvan alleen de wijk bekend is (geen buurt) in een wijk die maar deels meedoet, komt door met "📍 buurt onbekend".

**Budget en personen.** Het budget is per aantal bewoners. Het kleinste aantal in het budget is het minimum: met
`budget: {1: 1600}` zoekt het profiel voor één persoon; met `{2: 2600, 3: 3250}` voor 2 of 3 personen (één per
slaapkamer). `personen` zegt hoeveel mensen er sowieso gaan wonen: een advertentie met 'max 1 persoon' valt af als
dat er meer zijn.

## Vragenlijst voor een nieuw profiel

1. In welke wijken of buurten wil je wonen? (Amsterdam; andere steden scant de zoeker nog niet)
2. Met hoeveel mensen ga je wonen, en is het een stel of zijn het woningdelers?
3. Wat is de maximale huur, en is dat kaal, inclusief servicekosten of inclusief alles? Krijg je huurtoeslag?
4. Hoeveel slaapkamers en m² minimaal? Mag een studio?
5. Studeer je, werk je, of allebei? Heb je een garantsteller nodig om aan de inkomenseis te voldoen?
6. Gemeubileerd: niet melden, of melden met een label? Tijdelijk contract ok?
7. Huisdieren, of andere dingen die een advertentie kunnen uitsluiten?

## Wat komt waar

| | Jouw groep (hoofdprofiel) | Groep van een profiel |
|---|---|---|
| Woningen | die bij jouw eigen eisen passen | die bij hun eisen passen |
| Correcties ("❌ toch niet geschikt"), gratis route | ja | ja |
| "🟢 Nog actief" | elke dag | elke zondagavond, met het aantal woningen van die week |
| 📊 Weekoverzicht per profiel | elke zondagavond | nee |
| Storingen, gewijzigde voorwaarden, problemen met profielen | ja | nee |

Het weekoverzicht laat per profiel zien wat er gemeld is (max. 10 per profiel), waarom de rest vooral afviel,
of er berichten niet aankwamen, en welke sites op dat moment niet werken. Meteen een overzicht? Start in het tabblad
Actions een scan met modus `weekoverzicht`.

De links in jouw Pararius- en Funda-mails loggen in op jouw account. Die worden nergens bewaard of verstuurd, ook
niet naar jouw eigen groep (op 9 december reageerde iemand zo per ongeluk vanuit jouw account). Bij Pararius maakt de
zoeker er een gewone advertentielink van (het nummer staat in het foto-adres); bij Funda kan dat niet, daar staat de
zoekpagina van die straat op Funda. Wie wil reageren, logt op de site met zijn eigen account in.

## Privacy

- Wat in het logboek van GitHub staat, is openbaar. Daarom staan daar alleen de bijnaam en de gemelde woningen van
  een profiel, niet de afgewezen woningen met hun reden (die verraden het budget). Gebruik geen echte namen.
- De chat-ID's en eisen staan alleen in de secret en in `profielen.yaml` op je eigen laptop.
- De meldingen van een profiel gaan alleen naar de groep van dat profiel.
