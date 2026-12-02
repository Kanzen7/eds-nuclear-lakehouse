"""Normalisasi nama negara menjadi ISO 3166-1 alpha-3 dan region."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

import pycountry


@dataclass(frozen=True, slots=True)
class CountryMapping:
    """Hasil pemetaan negara; entitas tanpa region terpetakan bernilai None."""

    country_name: str
    iso_alpha3: str
    region_name: str | None


def _normalize(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    ascii_like = "".join(char for char in decomposed if not unicodedata.combining(char))
    return "".join(char for char in ascii_like.casefold() if char.isalnum())


_REGION_CODES: dict[str, str] = {}


def _add_region(region_name: str, codes: str) -> None:
    for code in codes.split():
        _REGION_CODES[code] = region_name


_add_region(
    "Eropa",
    "ALB AND AUT BEL BIH BGR BLR CHE CYP CZE DEU DNK ESP EST FIN FRA GBR GRC HRV "
    "ALA FRO GGY GIB HUN IMN IRL ISL ITA JEY LIE LTU LUX LVA MCO MDA MKD MLT MNE "
    "NLD NOR POL PRT ROU RUS SMR SRB SVK SVN SWE SJM UKR VAT",
)
_add_region(
    "Amerika Utara",
    "ABW AIA ATG BES BHS BLM BLZ BMU BRB CAN CRI CUB CUW CYM DMA DOM GLP GRD GRL "
    "GTM HND HTI JAM KNA LCA MAF MEX MSR MTQ NIC PAN PRI SLV SPM SXM TCA TTO USA "
    "VCT VGB VIR",
)
_add_region(
    "Asia",
    "AFG ARE ARM AZE BGD BHR BRN BTN CHN CCK CXR GEO HKG IDN IND IRN IRQ ISR JOR JPN "
    "KAZ KGZ KHM KOR KWT LAO LBN LKA MAC MDV MMR MNG MYS NPL OMN PAK PHL PSE PRK "
    "QAT SAU SGP SYR THA TJK TKM TLS TUR TWN UZB VNM YEM",
)
_add_region(
    "Afrika",
    "AGO ATF BDI BEN BFA BWA CAF CIV CMR COD COG COM CPV DJI DZA EGY ERI ESH ETH GAB "
    "GHA GIN GMB GNB GNQ IOT KEN LBR LBY LSO MAR MDG MLI MOZ MRT MUS MWI MYT NAM NER "
    "NGA REU RWA SDN SEN SHN SLE SOM SSD STP SWZ SYC TCD TGO TUN TZA UGA ZAF ZMB ZWE",
)
# Region tambahan menjaga klasifikasi tetap benar untuk negara di luar empat
# kawasan yang menjadi fokus utama analisis prototipe.
_add_region(
    "Amerika Selatan",
    "ARG BOL BRA CHL COL ECU FLK GUF GUY PER PRY SGS SUR URY VEN",
)
_add_region(
    "Oseania",
    "ASM AUS COK FJI FSM GUM KIR MHL MNP NCL NFK NIU NRU NZL PCN PLW PNG PYF SLB "
    "TKL TON TUV UMI VUT WLF WSM",
)
_add_region("Antarktika", "ATA BVT HMD")


_NON_COUNTRY_LABELS = {
    "africa",
    "africaei",
    "africaeia",
    "africaember",
    "asean",
    "aseanember",
    "asia",
    "asiaandoceaniaeia",
    "asiaember",
    "asiapacificei",
    "australiaandnewzealandeia",
    "centralamericaei",
    "centralandsouthamericaeia",
    "cisei",
    "easternafricaei",
    "easterneuropeandeurasiaeia",
    "eu",
    "eu27",
    "eu27countries",
    "euember",
    "eurasiaeia",
    "europe",
    "europeei",
    "europeeia",
    "europeember",
    "europeanunion",
    "europeanunion27",
    "g20",
    "g20ember",
    "g7",
    "g7ember",
    "global",
    "highincomecountries",
    "latinamericaandcaribbeanember",
    "lowermiddleincomecountries",
    "lowincomecountries",
    "middleafricaei",
    "middleeastei",
    "middleeasteia",
    "middleeastember",
    "nonoecd",
    "nonoecdei",
    "nonoecdeia",
    "nonopec",
    "nonopecei",
    "nonopeceia",
    "northamerica",
    "northamericaei",
    "northamericaember",
    "oceania",
    "oceaniaember",
    "oecd",
    "oecdei",
    "oecdeia",
    "oecdember",
    "oecdtotal",
    "opec",
    "opecei",
    "opeceia",
    "other",
    "persiangulfeia",
    "restofworld",
    "restofworldei",
    "restoftheworld",
    "southamerica",
    "southandcentralamericaei",
    "total",
    "unknown",
    "uppermiddleincomecountries",
    "westernafricaei",
    "westerneuropeeia",
    "world",
}

_NON_COUNTRY_SUFFIXES = ("ember", "incomecountries")

_ALIASES: dict[str, str] = {
    _normalize(alias): alpha3
    for alpha3, aliases in {
        "USA": (
            "United States of America",
            "United States",
            "US",
            "U.S.A.",
            "America",
        ),
        "RUS": ("Russian Federation", "Russia"),
        "KOR": (
            "Korea, Republic of",
            "Korea,Rep.of",
            "Korea, Rep. of",
            "Republic of Korea",
            "Korea (South)",
            "South Korea",
        ),
        "PRK": (
            "Korea, Democratic People's Republic of",
            "Democratic People's Republic of Korea",
            "North Korea",
        ),
        "GBR": (
            "United Kingdom",
            "UK",
            "Great Britain",
            "United Kingdom of Great Britain and Northern Ireland",
        ),
        "FRA": ("France",),
        "CHN": (
            "China",
            "People's Republic of China",
            "PR China",
            "Mainland China",
        ),
        "DEU": ("Germany", "Federal Republic of Germany"),
        "JPN": ("Japan",),
        "IND": ("India",),
        "FIN": ("Finland",),
        "NOR": ("Norway",),
        "POL": ("Poland",),
        "ZAF": ("South Africa", "Republic of South Africa"),
        "CZE": ("Czech Republic", "Czech Rep.", "Czechia"),
        "TUR": ("Turkey", "Turkiye", "Türkiye"),
        "NLD": (
            "Holland",
            "The Netherlands",
            "Netherlands",
            "Netherlands, Kingdom of the",
        ),
        "ARE": ("UAE", "United Arab Emirates"),
        "IRN": (
            "Iran",
            "Iran, Islamic Republic of",
            "Iran (Islamic Republic of)",
            "Iran,Isl.Rep",
            "Iran, Isl. Rep.",
        ),
        "CIV": ("Ivory Coast", "Cote d'Ivoire", "Côte d'Ivoire"),
        "BOL": ("Bolivia", "Bolivia (Plurinational State of)"),
        "VEN": ("Venezuela", "Venezuela (Bolivarian Republic of)"),
        "TWN": ("Taiwan", "Taiwan, China", "Taiwan,China"),
        "BRN": ("Brunei", "Brunei Darussalam"),
        "CPV": ("Cape Verde", "Cabo Verde"),
        "CUW": ("Curacao", "Curaçao"),
        "COD": (
            "Democratic Republic of Congo",
            "Democratic Republic of the Congo",
            "DR Congo",
        ),
        "TLS": ("East Timor", "Timor-Leste"),
        "FLK": ("Falkland Islands", "Falkland Islands (Malvinas)"),
        "FSM": ("Micronesia (country)", "Micronesia", "Micronesia, Federated States of"),
        "PSE": ("Palestine", "State of Palestine", "Palestine, State of"),
        "REU": ("Reunion", "Réunion"),
        "SHN": ("Saint Helena", "Saint Helena, Ascension and Tristan da Cunha"),
        "VIR": ("United States Virgin Islands", "US Virgin Islands"),
    }.items()
    for alias in aliases
}


def map_country(value: str | None) -> CountryMapping | None:
    """Petakan variasi nama atau kode negara; label agregat menghasilkan ``None``."""
    if not isinstance(value, str) or not value.strip():
        return None

    key = _normalize(value)
    if (
        not key
        or key in _NON_COUNTRY_LABELS
        or key.startswith("other")
        or any(key.endswith(suffix) for suffix in _NON_COUNTRY_SUFFIXES)
    ):
        return None

    country = None
    alpha3 = _ALIASES.get(key)
    if alpha3:
        country = pycountry.countries.get(alpha_3=alpha3)
    if country is None:
        try:
            country = pycountry.countries.lookup(value.strip())
        except LookupError:
            return None

    return CountryMapping(
        country_name=country.name,
        iso_alpha3=country.alpha_3,
        region_name=_REGION_CODES.get(country.alpha_3),
    )


def map_country_to_iso3(value: str | None) -> str | None:
    """Kembalikan kode ISO alpha-3, atau ``None`` untuk input non-negara."""
    mapping = map_country(value)
    return mapping.iso_alpha3 if mapping else None


def get_region_name(value: str | None) -> str | None:
    """Kembalikan nama region berbahasa Indonesia untuk negara yang dikenal."""
    mapping = map_country(value)
    return mapping.region_name if mapping else None
