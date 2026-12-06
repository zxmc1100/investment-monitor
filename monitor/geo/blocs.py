"""Alliances and blocs: who is a member, as each organisation's own member list says (facts, kept by hand —
Wikidata's lists were checked and found wrong: NATO short of Denmark and the Netherlands, Australia in ASEAN).
Each bloc names the page its members were taken from and the day they were checked, so every membership the
map paints can be traced. A change of membership is a one-line edit here.

ALIGN puts a country in a camp by its memberships alone — no score: WESTERN if it belongs only to blocs of the
first set, EASTERN only to the second, BOTH when it belongs to some of each, NONE otherwise.
"""
from __future__ import annotations

CHECKED = "2026-12-06"

# id: (name, kind, members, source page, note)
BLOCS: dict[str, tuple[str, str, tuple[str, ...], str, str]] = {
    "NATO": ("North Atlantic Treaty Organization", "security",
             ("ALB", "BEL", "BGR", "CAN", "HRV", "CZE", "DNK", "EST", "FIN", "FRA", "DEU", "GRC", "HUN", "ISL", "ITA",
              "LVA", "LTU", "LUX", "MNE", "NLD", "MKD", "NOR", "POL", "PRT", "ROU", "SVK", "SVN", "ESP", "SWE", "TUR",
              "GBR", "USA"), "https://www.nato.int/cps/en/natohq/nato_countries.htm", ""),
    "UNION": ("Union State of Russia and Belarus", "political", ("RUS", "BLR"), "https://www.postkomsg.com/",
              "the 1999 treaty; common defence space since 2023"),
    "EU": ("European Union", "political",
           ("AUT", "BEL", "BGR", "HRV", "CYP", "CZE", "DNK", "EST", "FIN", "FRA", "DEU", "GRC", "HUN", "IRL", "ITA",
            "LVA", "LTU", "LUX", "MLT", "NLD", "POL", "PRT", "ROU", "SVK", "SVN", "ESP", "SWE"),
           "https://european-union.europa.eu/principles-countries-history/eu-countries_en", ""),
    "G7": ("Group of Seven", "economic", ("CAN", "FRA", "DEU", "ITA", "JPN", "GBR", "USA"),
           "https://www.g7italy.it/en/the-g7/", "the EU takes part, not a member"),
    "FVEY": ("Five Eyes", "intelligence", ("AUS", "CAN", "NZL", "GBR", "USA"),
             "https://www.dni.gov/index.php/ncsc-how-we-work/217-about/organization/icig-pages/2660-icig-fiorc", ""),
    "AUKUS": ("AUKUS", "security", ("AUS", "GBR", "USA"), "https://www.defence.gov.au/about/taskforces/aukus", ""),
    "QUAD": ("Quadrilateral Security Dialogue", "security", ("AUS", "IND", "JPN", "USA"),
             "https://www.dfat.gov.au/international-relations/regional-architecture/quad", ""),
    "MNNA": ("US major non-NATO allies", "security",
             ("ARG", "AUS", "BHR", "BRA", "COL", "EGY", "ISR", "JPN", "JOR", "KEN", "KWT", "MAR", "NZL", "PAK", "PHL",
              "QAT", "SAU", "KOR", "THA", "TUN"),
             "https://www.state.gov/major-non-nato-ally-status/",
             "Taiwan is treated as one by law without the title; Saudi Arabia designated November 2025"),
    "BRICS": ("BRICS", "economic", ("BRA", "RUS", "IND", "CHN", "ZAF", "EGY", "ETH", "IRN", "ARE", "IDN"),
              "https://brics.br/en/about-brics",
              "Saudi Arabia invited, never confirmed; partner countries are not members"),
    "SCO": ("Shanghai Cooperation Organisation", "security",
            ("CHN", "RUS", "IND", "PAK", "KAZ", "KGZ", "TJK", "UZB", "IRN", "BLR"), "https://eng.sectsco.org/", ""),
    "CSTO": ("Collective Security Treaty Organization", "security", ("ARM", "BLR", "KAZ", "KGZ", "RUS", "TJK"),
             "https://en.odkb-csto.org/", "Armenia froze its participation in 2024"),
    "EAEU": ("Eurasian Economic Union", "economic", ("ARM", "BLR", "KAZ", "KGZ", "RUS"),
             "https://eaeunion.org/", ""),
    "G20": ("Group of Twenty", "economic",
            ("ARG", "AUS", "BRA", "CAN", "CHN", "FRA", "DEU", "IND", "IDN", "ITA", "JPN", "KOR", "MEX", "RUS", "SAU",
             "ZAF", "TUR", "GBR", "USA"), "https://g20.org/about-g20/", "the EU and the African Union also sit"),
    "OPEC": ("Organization of the Petroleum Exporting Countries", "commodity",
             ("DZA", "COG", "GNQ", "GAB", "IRN", "IRQ", "KWT", "LBY", "NGA", "SAU", "ARE", "VEN"),
             "https://www.opec.org/opec_web/en/about_us/25.htm", ""),
    "OPEC+": ("OPEC+ (OPEC and the Declaration of Cooperation)", "commodity",
              ("DZA", "COG", "GNQ", "GAB", "IRN", "IRQ", "KWT", "LBY", "NGA", "SAU", "ARE", "VEN",
               "AZE", "BHR", "BRN", "KAZ", "MYS", "MEX", "OMN", "RUS", "SDN", "SSD"),
              "https://www.opec.org/opec_web/en/press_room/7378.htm", "Brazil signed the cooperation charter only"),
    "ASEAN": ("Association of Southeast Asian Nations", "economic",
              ("BRN", "KHM", "IDN", "LAO", "MYS", "MMR", "PHL", "SGP", "THA", "VNM", "TLS"),
              "https://asean.org/member-states/", "Timor-Leste joined October 2025"),
    "GCC": ("Gulf Cooperation Council", "economic", ("BHR", "KWT", "OMN", "QAT", "SAU", "ARE"),
            "https://www.gcc-sg.org/", ""),
    "MERCOSUR": ("Mercosur", "economic", ("ARG", "BRA", "PRY", "URY", "BOL"), "https://www.mercosur.int/",
                 "Venezuela suspended since 2016"),
    "USMCA": ("US-Mexico-Canada Agreement", "trade", ("USA", "MEX", "CAN"), "https://ustr.gov/usmca", ""),
    "CPTPP": ("Comprehensive and Progressive Agreement for Trans-Pacific Partnership", "trade",
              ("AUS", "BRN", "CAN", "CHL", "JPN", "MYS", "MEX", "NZL", "PER", "SGP", "VNM", "GBR"),
              "https://www.dfat.gov.au/trade/agreements/in-force/cptpp", ""),
    "RCEP": ("Regional Comprehensive Economic Partnership", "trade",
             ("BRN", "KHM", "IDN", "LAO", "MYS", "MMR", "PHL", "SGP", "THA", "VNM", "AUS", "CHN", "JPN", "KOR", "NZL"),
             "https://rcepsec.org/", ""),
    "AES": ("Alliance of Sahel States", "security", ("MLI", "BFA", "NER"), "https://www.aes-sahel.org/",
            "the three left ECOWAS in January 2025"),
}

# the ties drawn around a selected country on CONTROL: mutual-defence treaties and political unions, closest first
# (SCO, QUAD are fora; BRICS, G20 economic): its fellow members tinted, one tie a colour
TIES = ("UNION", "EU", "NATO", "CSTO", "AUKUS", "AES", "MNNA")
OWNER = {"MNNA": "USA"}                 # a status one state grants: it sees every holder, a holder sees it alone

WESTERN = ("NATO", "EU", "G7", "FVEY", "AUKUS", "QUAD", "MNNA")
EASTERN = ("BRICS", "SCO", "CSTO", "EAEU")


def of(iso3: str) -> list[str]:
    """The blocs a country belongs to, in BLOCS order."""
    return [b for b, (_, _, members, _, _) in BLOCS.items() if iso3 in members]


def align(iso3: str) -> str:
    """WESTERN · EASTERN · BOTH · NONE, from memberships alone (see the module's note)."""
    mine = set(of(iso3))
    w, e = bool(mine & set(WESTERN)), bool(mine & set(EASTERN))
    return "BOTH" if w and e else "WESTERN" if w else "EASTERN" if e else "NONE"
