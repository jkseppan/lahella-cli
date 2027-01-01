[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)

# lahella-cli: Päivitä lähellä.fi-tietosi automaattisesti

Ylläpidä tapahtumatietoja tekstitiedostona ja synkronoi 
[Lähellä.fi](https://lahella.fi):hin automaattisesti.

*In English:* keep your organisation's activity listings on
[Lähellä.fi](https://lahella.fi), a Finnish directory of hobby and volunteer activities,
in sync with a text file. [Read more](#in-english).

## Mikä on Lähellä.fi?

[Lähellä.fi](https://lahella.fi) on järjestöjen oma, maksuton hakemisto
kolmannen sektorin harrastus- ja vapaaehtoistoiminnalle.
Monelle järjestölle luontainen ilmoitusalusta on Facebook (tai muu vastaava),
mutta siellä näkyvyydestä päättää amerikkalaisen somejätin algoritmi
ja lukija tarvitsee tilin.
Lähellä.fi on kotimainen ja avoin kaikille ilman kirjautumista.

Lisäksi Lähellä.fi:n tiedot voivat levitä edelleen
[Suomi.fi-palveluun](https://www.suomi.fi/organisaatio/) ja
[hyvinvointialueiden sivuille](https://hyte.fi/hyvinvointialueet-ja-kunnat-hyodyntavat-lahella-fi-tietoa-nettisivuillaan/).
Tästä on hyötyä varsinkin terveyttä ja hyvinvointia edistäville järjestöille,
kuten matalan kynnyksen liikuntaseuroille ja potilasyhdistyksille:
toimintasi löytää myös potilas tai hänen lääkärinsä,
joka etsii hoidon tueksi vaikkapa tasapainoharjoittelua.

Mitä enemmän toimintaa Lähellässä on, sitä hyödyllisempi se on kaikille.
Ilmoitusten ylläpito on kuitenkin työlästä, joten se saattaa vapaaehtoisvoimin
toimivissa järjestöissä jäädä toiselle sijalle.

## Minkä ongelman lahella-cli ratkaisee?

Jos yhdistykselläsi tai seurallasi on useita toistuvia tapahtumia,
kuten eri paikoissa ja eri aikoina tapahtuvia kursseja tai treenejä,
kaikkien pitäminen ajan tasalla lähellä.fi:ssä on työlästä ja virhealtista.
Varsinkin jos kursseista on valmis koneluettava lista ilmoittautumisjärjestelmää
tai kotisivuja varten, tuntuu hölmöltä
[klikkailla ja naputella](https://www.youtube.com/watch?v=TKdZxuLYeiU)
tiedot selaimessa lähellä.fi:hin.
Päivitykset ja korjaukset jäävät helposti tekemättä.

Monella järjestöllä on teknisesti taitavia vapaaehtoisia.
Jos olet tällainen, olet varmaan miettinyt tekoälyavustimien käyttöä ilmoittamiseen.
Ne toimivat, mutta selainintegraatio syö paljon tokeneita eikä tulokseen välttämättä
uskalla luottaa. Eri kerroilla voi tulla eri lopputulos.
Sen sijaan `lahella-cli` on täysin deterministinen ohjelma
(vaikka tekoälyavusteisesti tehty),
jolla synkronoit tekstimuodossa olevat tapahtumatiedot lähellä.fi-sivulle.
Tekoäly voi silti tehdä hankalimman osuuden,
joka on nyt YAML-tiedoston tuottaminen eikä enää verkkolomakkeen täyttäminen
(ks. [_Tehokäyttö oikeasti_](#tehokäyttö-oikeasti)).

Etuja:
- komentorivityökalu: käytä shelliä webbilomakkeiden sijaan
- eräajo: päivitä kaikki tapahtumat kerralla
- versiohistoria: kuvaukset ovat rakenteista tekstiä, laita ne gitiin
- yhdenmukaisuus: kirjoita toistuvat tekstit, paikat, hinnat jne. vain kerran
  ja viittaa niihin tapahtumista
- omistajuus: tiedot ovat omalla tietokoneellasi, eivät vain jonkun muun pilvipalvelimella.

Sen sijaan `lahella-cli` ei ole sinulle, jos:
- et ymmärtänyt edellistä listaa tai vakuuttunut sen eduista
- et pidä rakenteisista YAML-tiedostoista
- ilmoitat vain yhdestä tapahtumasta.

Työkalu on täysin epävirallinen ja käytät sitä omalla vastuullasi.
Koodi kannattaa katselmoida mielellään itse mutta vähintään
tekoälyn avulla ennen kuin syötät sille salasanojasi!

## Asennus ja käyttöönotto

- [Ota lähellä.fi käyttöön](https://www.lahella.fi/forms/create-group) ja
  [tee ainakin yksi toimintailmoitus](https://www.youtube.com/watch?v=TKdZxuLYeiU).
- Selvitä järjestösi tunniste lähellä.fi:ssä:
  kirjaudu sivulla [hallinta.lahella.fi](https://hallinta.lahella.fi) ja mene osoitteeseen
  <https://hallinta.lahella.fi/en-GB/groups>: kopioi linkin `_key`-parametri talteen.
- Asenna lahella-cli: `uv tool install --with-executables-from playwright lahella-cli`
  - Kaikilla on varmaan jo `uv` mutta jos ei ollut, niin
    [asenna](https://docs.astral.sh/uv/getting-started/installation/).
  - Asenna Playwrightin Chromium: `playwright install chromium`
- Tee ilmoituksia varten hakemisto, aja siinä komennot `git init`, `lahella init` ja `lahella login`. 
- Lataa ilmoituksesi: `lahella download -o events.yaml`.
- Tutki tiedostoa `events.yaml`, muokkaa sitä sopivalla tavalla,
  kokeile `lahella validate` ja sitten `lahella push`.

## Komennot

| Komento | Mitä se tekee |
|---------|--------------|
| `lahella init` | Kysyy sähköpostiosoitteesi ja järjestösi tunnisteen, tallentaa ne tiedostoon `auth.yaml` ja luo tiedostot `lahella-schema.json` ja `example.yaml` |
| `lahella login` | Kirjautuu sisään ja tallentaa tiedot käyttöjärjestelmäsi avainketjuun |
| `lahella auth` | Kokeilee onko sisäänkirjautuminen vielä voimassa ja päivittää sen tarvittaessa |
| `lahella list` | Listaa palvelimella olevat tapahtumat |
| `lahella download` | Lataa tapahtumat palvelimelta koneellesi |
| `lahella validate` | Varmistaa tapahtumatiedoston eheyden |
| `lahella pull` | Päivittää muutokset palvelimelta koneellesi |
| `lahella push` | Päivittää muutokset koneeltasi palvelimelle |
| `lahella create` | Tekee uuden tapahtuman palvelimelle tiedoston `events.yaml` perusteella |
| `lahella delete` | Poistaa tapahtuman palvelimelta sen tunnisteen perusteella |
| `lahella install-skill` | Asentaa tekoälyassistentille ohjeet ("skill") tämän työkalun käyttöön |

Tavallisiin päivityksiin sopii `lahella pull` ja `lahella push`,
mutta uusien tapahtumien luomiseen tarvitaan `lahella create`
ja tapahtumien poistamiseen `lahella delete`.
Poistettava tapahtuma valitaan palvelimen tunnisteella,
jonka `lahella list` näyttää hakasulkeissa.
Tiedostossa `events.yaml` vielä olevia tapahtumia ei poisteta,
joten poista tapahtuma ensin tiedostosta.

Uudet tapahtumat luodaan luonnoksina ja niiden julkaiseminen vaatii selaimen käyttöä.
Päivitykset pushilla eivät koskaan muuta julkaisustatusta.

## Tiedostoformaatti

`events.yaml` on YAMLia, joka on [periaatteessa helppo oppia](https://learnxinyminutes.com/yaml/).
Tietomalli mukailee Lähellä.fi:n API-kutsuja ja `lahella init`
kirjoittaa skeeman tiedostoon `lahella-schema.json`, josta yhteensopiva editori
osaa poimia tiedot syntaksi tarkastukseen tai jopa automaattitäydennykseen.
Kuvaukset ja muut pidemmät tekstikentät ovat rajoitettua HTML:ää.

## Tehokäyttö

Jos tapahtumilla on **yhteisiä paikkoja, kuvauksia tms.,**
kirjoita nämä YAML-tiedostoon vain kerran ja käytä YAMLin ankkureita ja viittauksia.
Esimerkki:

```yaml
defaults:
  event: &event_defaults
    type: hobby
    required_locales: [fi]
    categories:
      themes: [ht_hyvinvointi, ht_urheilu]
      formats: [hm_harrastukset]
      locales: [fi-FI]
    demographics:
      age_groups: ["ageGroup/range:18-29", "ageGroup/range:30-64", "ageGroup/range:65-99"]
      gender: [gender/gender]
    pricing:
      type: paid
      info:
        fi: <p dir="ltr">Kausimaksu 50 euroa. Ensimmäinen kerta on ilmainen.</p>
    registration:
      url: https://example.com/ilmoittautuminen
    contacts:
      list:
        - type: email
          value: info@example.com
  texts:
    varusteet: &varusteet
      <p dir="ltr">Ota mukaan joustavat vaatteet ja juomapullo.</p>
    seura: &seura
      <p dir="ltr">Seuramme on toiminut vuodesta 1987. Ohjaajamme ovat koulutettuja.</p>
  location: &common_location
    type: place
    accessibility: [ac_unknow]
  address: &helsinki
    city: Helsinki
    state: Uusimaa
    country: FI
  schedule: &kevatkausi
    start_date: "2027-01-11"
    end_date: "2027-05-28"

events:
  - <<: *event_defaults
    title:
      fi: Aamuvenyttely
    summary:
      fi: <p dir="ltr">Rauhallinen venyttely ennen työpäivää.</p>
    description:
      fi:
        - <p dir="ltr">Herättelemme kehon kevyillä venytyksillä. Sopii kaikille.</p>
        - *seura
    location:
      <<: *common_location
      address:
        <<: *helsinki
        street: Jokukatu 1 A
        postal_code: "00100"
        coordinates: [24.9414, 60.1688]
    schedule:
      <<: *kevatkausi
      weekly:
        - weekday: 2
          start_time: "07:30"
          end_time: "08:15"

  - <<: *event_defaults
    title:
      fi: Iltatreeni
    summary:
      fi: <p dir="ltr">Vauhdikas treeni kokeneille harrastajille.</p>
    description:
      fi:
        - <p dir="ltr">Teemme lihaskuntoa ja liikesarjoja. Tule ajoissa lämmittelemään.</p>
        - *varusteet
        - *seura
    pricing:
      type: free
    location:
      <<: *common_location
      accessibility: [ac_wheelchair, ac_itoilet]
      address:
        <<: *helsinki
        street: Muukatu 2 B
        postal_code: "00200"
        coordinates: [24.8838, 60.1746]
    schedule:
      <<: *kevatkausi
      exclude: ["2027-05-06"]
      weekly:
        - weekday: 4
          start_time: "18:00"
          end_time: "19:30"
```

Tässä kahdella tapahtumalla on yhteistä:
- `event_defaults`: tyyppi, luokittelut, kohderyhmät, hinta, ilmoittautuminen ja yhteystiedot
- `kevatkausi`: kauden alku- ja loppupäivä
- `common_location` ja `helsinki`: paikan ja osoitteen toistuvat osat
- `seura`: kuvauksen viimeinen kappale.

Kuvaus voi olla lista osia, jotka liitetään peräkkäin,
joten yhteisen kappaleen voi yhdistää tapahtuman omaan tekstiin.
(Paloista kasattujen tekstien päivittäminen `lahella pull`-komennolla
on mahdollista mutta voi mennä monimutkaiseksi.)

Tapahtumakohtaista on otsikko, tiivistelmä, kuvauksen alku, katuosoite ja viikoittainen aika.
Lisäksi Iltatreeni on maksuton, sen paikkaan pääsee pyörätuolilla,
kuvauksessa on kappale varusteista ja helatorstain kerta jää väliin.

Yhdistäminen ei ole rekursiivista: Iltatreenin `pricing` korvaa
yhteisen hinnan kokonaan, myös sen `info`-tekstin.
Siksi osoitteen yhteisillä osilla on oma ankkurinsa `helsinki`.

### Tehokäyttö oikeasti

Eihän kukaan jaksa kirjoittaa YAMLia itse vuonna 2027.
Aja tapahtumakansiossasi `lahella install-skill`, käynnistä tekoälyassistenttisi
samassa kansiossa ja pyydä sitä lisäämään kevään kurssit.

Tämä on eri asia kuin käskeä assistenttia "päivittämään ilmoitukset" selaimessa.
Assistentti ei klikkaile lomakkeita vaan muokkaa tekstitiedostoa.
Näet tulokset `git diff`illä ja voit muokata tiedostoa itse.
Lähellä.fi:hin tiedot vie edelleen `lahella push`:
se lähettää vain erot, näyttää ne pyydettäessä etukäteen
ja tarkistaa lopputuloksen, ajoi sen sitten ihminen tai kone.

Komento `lahella install-skill` kopioi assistentin ohjeet kansioihin
`.claude/skills` (Claude Code) ja `.agents/skills` (Codex ja muut).
Kun päivität lahella-cli:n, päivitä ohjeetkin: `lahella install-skill --force`.

## In English

`lahella-cli` keeps an organisation's listings on [Lähellä.fi](https://lahella.fi/en-GB)
in sync with a YAML file on your own computer.
It is unofficial, and you use it at your own risk:
review the code, yourself or at least with an AI assistant, before you give it your password.

### Why Lähellä.fi?

Lähellä.fi is a free Finnish directory of hobby and volunteer activities,
run by the non-profit sector itself.
Many organisations announce their activities on Facebook or a similar platform,
where an American company's algorithm decides who sees them and readers need an account.
Lähellä.fi is open to everyone without logging in, and its data can flow on to further directories,
where a patient or their doctor may be looking for, say, balance training to support treatment,
which is exactly where you'd want your yoga or tai chi class to be discoverable.

### Why this tool?

Keeping many recurring courses up to date through a web form is slow and error-prone,
so in a volunteer-run organisation it does not always happen.
With `lahella-cli` the master copy is a text file on your computer
that you sync over to the Lähellä service.
This is [POSSE](https://indieweb.org/POSSE)
(Publish on your Own Site, Syndicate Elsewhere) applied to event listings:
your website or registration system probably already runs on a machine-readable list of courses,
so just add Lähellä.fi as one more place to publish that list.

- Batch: update every listing with one command.
- History: kee yourn structured text files in git.
- Consistency: write shared texts, places and prices once and refer to them using YAML anchors.
- Predictability: the program is deterministic. It sends only the differences,
  shows them first and checks the result afterwards.

It is probably not for you if you have a single listing or dislike YAML.

### Getting started

- [Register your organisation](https://www.lahella.fi/en-GB/forms/create-group) on Lähellä.fi and
  [create at least one listing](https://www.youtube.com/watch?v=TKdZxuLYeiU) (video in Finnish).
- Find your organisation's id: log in at [hallinta.lahella.fi](https://hallinta.lahella.fi/en-GB),
  go to <https://hallinta.lahella.fi/en-GB/groups> and copy the `_key` parameter of the link.
- Install with [uv](https://docs.astral.sh/uv/getting-started/installation/):
  `uv tool install --with-executables-from playwright lahella-cli`,
  then `playwright install chromium`.
- Make a folder for the listings and run `git init`, `lahella init` and `lahella login` in it.
- Download your listings: `lahella download -o events.yaml`.
- Edit `events.yaml`, run `lahella validate` and then `lahella push`.

### Commands

| Command | What it does |
|---------|--------------|
| `lahella init` | Asks for your e-mail address and your organisation's id, saves them in `auth.yaml` and writes `lahella-schema.json` and `example.yaml` |
| `lahella login` | Logs in and saves the login in your system keychain |
| `lahella auth` | Checks that the login is still valid and renews it if needed |
| `lahella list` | Lists the listings on the server |
| `lahella download` | Downloads the listings to your computer |
| `lahella validate` | Checks the events file |
| `lahella pull` | Brings changes from the server into the file |
| `lahella push` | Sends changes in the file to the server |
| `lahella create` | Creates a new listing on the server from `events.yaml` |
| `lahella delete` | Deletes a listing from the server by its id |
| `lahella install-skill` | Installs instructions (a "skill") for an AI assistant |

Ordinary updates need only `pull` and `push`.
A new listing needs `create`: it is created as a draft, and publishing it takes the browser.
`push` never touches the publication status of an event.
`delete` takes the server's id, which `lahella list` shows in brackets,
and does not delete a listing that is still in `events.yaml`: remove it from the file first.

### File format

`events.yaml` follows the data model of Lähellä.fi's API.
`lahella init` writes a schema to `lahella-schema.json`,
which a compatible editor uses for checking and autocompletion.
Descriptions and other long texts are a restricted form of HTML.

The [example above](#tehokäyttö) shows how YAML anchors and merge keys
let several listings share a place, a season, a price or a paragraph.
A description can be a list of parts that are joined together.
Merging is not recursive: a listing's own `pricing` replaces the shared one entirely.

### With an AI assistant

Nobody wants to write YAML by hand.
Run `lahella install-skill` in your listings folder,
start your AI assistant there and ask it to add the spring courses.

This is not the same as telling an assistant "update my listings in Chrome, make no mistakes".
The assistant edits a text file instead of clicking through forms,
so you can read its work with `git diff` and change it yourself before invoking `lahella push`.

The instructions go to `.claude/skills` (Claude Code) and `.agents/skills` (Codex and others).
After upgrading lahella-cli, refresh them with `lahella install-skill --force`.

