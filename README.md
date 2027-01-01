[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)

# lahella-cli: Päivitä lähellä.fi-tietosi automaattisesti

Ylläpidä tapahtumatietoja tekstitiedostona ja synkronoi 
[Lähellä.fi](https://lahella.fi):hin automaattisesti.

## Mikä on Lähellä.fi?

[Lähellä.fi](https://lahella.fi) on hakemisto monenlaisesta
kolmannen sektorin harrastus- ja vapaaehtoistekemisestä.
Järjestöt voivat ilmoittaa siellä maksutta,
ja jos tähdet ovat oikeassa asennossa, tiedot päätyvät myös
[suomi.fi:n organisaatiohakemistoon](https://www.suomi.fi/organisaatio/)
ja erilaisiin
[hyvinvointialueiden luetteloihin](https://hyte.fi/hyvinvointialueet-ja-kunnat-hyodyntavat-lahella-fi-tietoa-nettisivuillaan/).
Varsinkin terveyteen ja hyvinvointiin liittyvien
järjestöjen kannattaa lisätä tietonsa hakemistoihin,
joista apua itselleen hakeva potilas tai potilaalleen hakeva lääkäri voi ne löytää.
Mutta mitä enemmän harrastuksia ja vapaaehtoistoimintaa Lähellässä on,
sitä hyödyllisempi siitä tulee kaikille.

## Minkä ongelman lahella-cli ratkaisee?

Jos yhdistykselläsi tai seurallasi on useita toistuvia tapahtumia,
kuten eri paikoissa ja eri aikoina tapahtuvia kursseja tai treenejä,
kaikkien pitäminen ajan tasalla lähellä.fi:ssä on työlästä ja virhealtista.
Varsinkin jos kursseista on valmis koneluettava lista ilmoittautumisjärjestelmää
tai kotisivuja varten, tuntuu hölmöltä
[klikkailla ja naputella](https://www.youtube.com/watch?v=TKdZxuLYeiU)
tiedot selaimessa
lähellä.fi:hin. Päivitykset ja korjaukset jäävät helposti tekemättä.

Monella järjestöllä on teknisesti taitavia vapaaehtoisia.
Jos olet tällainen, olet varmaan miettinyt tekoälyavustimien käyttöä ilmoittamiseen.
Ne toimivat, mutta selainintegraatio syö paljon tokeneita eikä tulokseen välttämättä
uskalla luottaa. Eri kerroilla voi tulla eri lopputulos.
Sen sijaan `lahella-cli` on täysin deterministinen ohjelma
(vaikka tekoälyavusteisesti tehty),
jolla synkronoit tekstimuodossa olevat tapahtumatiedot lähellä.fi-sivulle.

Etuja:
- komentorivityökalu: käytä shelliä webbilomakkeiden sijaan
- eräajo: päivitä kaikki tapahtumat kerralla
- versiohistoria: kuvaukset ovat rakenteista tekstiä, laita ne gitiin
- yhdenmukaisuus: kirjoita toistuvat tekstit, paikat, hinnat jne. vain kerran
  ja viittaa niihin tapahtumista.

Tämä luultavasti ei kannata, jos:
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
samassa kansiossa ja pyydä sitä hoitamaan homma.
Komento kopioi assistentin ohjeet kansioihin
`.claude/skills` (Claude Code) ja `.agents/skills` (Codex ja muut).
Kun päivität lahella-cli:n, päivitä ohjeetkin: `lahella install-skill --force`.

