"""What everybody in the Czech lands lived through: wars, epidemics, famines, reforms. One calendar for all projects.

Only events with years that are not disputed, and only what reached ordinary people or changed what the registers say.
An event of one region names it in the title.
"""

from typing import Final

from rodokmen.model.base import Frozen


class HistoricEvent(Frozen):
    start: int
    title: str
    end: int | None = None  # the last year; None = within one year


def _e(start: int, title: str, end: int | None = None) -> HistoricEvent:
    return HistoricEvent(start=start, end=end, title=title)


CALENDAR: Final = (
    _e(1618, "Třicetiletá válka", 1648),
    _e(1620, "Bitva na Bílé hoře: porážka českých stavů, po ní nucený návrat ke katolictví"),
    _e(1627, "Obnovené zřízení zemské: v Čechách povoleno jen katolictví (Morava 1628)"),
    _e(1651, "Soupis poddaných podle víry v Čechách"),
    _e(1679, "Mor v Čechách a na Moravě", 1680),
    _e(1713, "Poslední velký mor v českých zemích", 1715),
    _e(1740, "Války o rakouské dědictví: vojska v Čechách, ztráta většiny Slezska", 1748),
    _e(1756, "Sedmiletá válka", 1763),
    _e(1770, "První číslování domů: vznikají čísla popisná", 1771),
    _e(1771, "Hladomor a epidemie po neúrodách", 1772),
    _e(1774, "Povinná školní docházka"),
    _e(1775, "Velké selské povstání v Čechách"),
    _e(1778, "Válka o bavorské dědictví: vojska v severních a východních Čechách", 1779),
    _e(1781, "Zrušení nevolnictví a toleranční patent"),
    _e(1784, "Patent o matrikách: zápisy v předepsaných sloupcích, po vsích"),
    _e(1792, "Války s revoluční Francií a s Napoleonem", 1815),
    _e(1805, "Bitva u Slavkova"),
    _e(1811, "Státní bankrot: peníze ztratily většinu hodnoty"),
    _e(1813, "Bitva u Chlumce"),
    _e(1816, "Neúroda a drahota po „roce bez léta“", 1817),
    _e(1831, "První cholera v českých zemích", 1832),
    _e(1845, "Železnice Olomouc – Praha"),
    _e(1848, "Revoluce a zrušení roboty"),
    _e(1866, "Prusko-rakouská válka (bitva u Hradce Králové) a cholera"),
    _e(1868, "Všeobecná branná povinnost"),
    _e(1869, "Osmiletá školní docházka a první moderní sčítání lidu"),
    _e(1873, "Krach na vídeňské burze a hospodářská krize"),
    _e(1914, "První světová válka", 1918),
    _e(1918, "Vznik Československa"),
    _e(1918, "Španělská chřipka", 1920),
    _e(1929, "Velká hospodářská krize", 1934),
    _e(1938, "Mnichovská dohoda a zábor pohraničí"),
    _e(1939, "Okupace a druhá světová válka", 1945),
    _e(1945, "Vysídlení Němců z Československa", 1946),
    _e(1948, "Komunistický převrat"),
    _e(1953, "Měnová reforma: lidé přišli o úspory"),
    _e(1968, "Pražské jaro a srpnová okupace"),
    _e(1989, "Sametová revoluce"),
    _e(1993, "Rozdělení Československa"),
)
