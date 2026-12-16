"""Names of days and months in the language of ``[General] language``.

An own table (no system locales: Raspberry Pi OS has only en_GB by default, no
new dependency). Names are written as in the language (lower case in most of
them); ``.capitalize()`` a name that starts a line. Dates use the forms the
language needs: "15 grudnia" (Polish and Czech change the month), "15. Dezember".
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta


def _words(text: str) -> tuple[str, ...]:
    return tuple(text.split())


@dataclass(frozen=True)
class Language:
    days: tuple[str, ...]  # Monday first
    short_days: tuple[str, ...]
    months: tuple[str, ...]  # January first
    short_months: tuple[str, ...]
    date: str  # {day} and {month}
    weekday_date: str  # {weekday}, {day} and {month}
    today: str
    tomorrow: str
    of_months: tuple[str, ...] = ()  # the month in a date, if it changes

    def month_in_date(self, number: int) -> str:
        return (self.of_months or self.months)[number - 1]


LANGUAGES = {
    "en": Language(
        _words("Monday Tuesday Wednesday Thursday Friday Saturday Sunday"),
        _words("Mon Tue Wed Thu Fri Sat Sun"),
        _words(
            "January February March April May June "
            "July August September October November December"
        ),
        _words("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec"),
        "{day} {month}",
        "{weekday}, {day} {month}",
        "Today",
        "Tomorrow",
    ),
    "pl": Language(
        _words("poniedziałek wtorek środa czwartek piątek sobota niedziela"),
        _words("pon wt śr czw pt sob niedz"),
        _words(
            "styczeń luty marzec kwiecień maj czerwiec "
            "lipiec sierpień wrzesień październik listopad grudzień"
        ),
        _words("sty lut mar kwi maj cze lip sie wrz paź lis gru"),
        "{day} {month}",
        "{weekday}, {day} {month}",
        "Dzisiaj",
        "Jutro",
        _words(
            "stycznia lutego marca kwietnia maja czerwca "
            "lipca sierpnia września października listopada grudnia"
        ),
    ),
    "de": Language(
        _words("Montag Dienstag Mittwoch Donnerstag Freitag Samstag Sonntag"),
        _words("Mo Di Mi Do Fr Sa So"),
        _words(
            "Januar Februar März April Mai Juni "
            "Juli August September Oktober November Dezember"
        ),
        _words("Jan Feb Mär Apr Mai Jun Jul Aug Sep Okt Nov Dez"),
        "{day}. {month}",
        "{weekday}, {day}. {month}",
        "Heute",
        "Morgen",
    ),
    "fr": Language(
        _words("lundi mardi mercredi jeudi vendredi samedi dimanche"),
        _words("lun mar mer jeu ven sam dim"),
        _words(
            "janvier février mars avril mai juin "
            "juillet août septembre octobre novembre décembre"
        ),
        _words("janv févr mars avr mai juin juil août sept oct nov déc"),
        "{day} {month}",
        "{weekday} {day} {month}",
        "Aujourd'hui",
        "Demain",
    ),
    "es": Language(
        _words("lunes martes miércoles jueves viernes sábado domingo"),
        _words("lun mar mié jue vie sáb dom"),
        _words(
            "enero febrero marzo abril mayo junio "
            "julio agosto septiembre octubre noviembre diciembre"
        ),
        _words("ene feb mar abr may jun jul ago sept oct nov dic"),
        "{day} de {month}",
        "{weekday}, {day} de {month}",
        "Hoy",
        "Mañana",
    ),
    "it": Language(
        _words("lunedì martedì mercoledì giovedì venerdì sabato domenica"),
        _words("lun mar mer gio ven sab dom"),
        _words(
            "gennaio febbraio marzo aprile maggio giugno "
            "luglio agosto settembre ottobre novembre dicembre"
        ),
        _words("gen feb mar apr mag giu lug ago set ott nov dic"),
        "{day} {month}",
        "{weekday} {day} {month}",
        "Oggi",
        "Domani",
    ),
    "nl": Language(
        _words("maandag dinsdag woensdag donderdag vrijdag zaterdag zondag"),
        _words("ma di wo do vr za zo"),
        _words(
            "januari februari maart april mei juni "
            "juli augustus september oktober november december"
        ),
        _words("jan feb mrt apr mei jun jul aug sep okt nov dec"),
        "{day} {month}",
        "{weekday} {day} {month}",
        "Vandaag",
        "Morgen",
    ),
    "pt": Language(
        _words(
            "segunda-feira terça-feira quarta-feira "
            "quinta-feira sexta-feira sábado domingo"
        ),
        _words("seg ter qua qui sex sáb dom"),
        _words(
            "janeiro fevereiro março abril maio junho "
            "julho agosto setembro outubro novembro dezembro"
        ),
        _words("jan fev mar abr mai jun jul ago set out nov dez"),
        "{day} de {month}",
        "{weekday}, {day} de {month}",
        "Hoje",
        "Amanhã",
    ),
    "cs": Language(
        _words("pondělí úterý středa čtvrtek pátek sobota neděle"),
        _words("po út st čt pá so ne"),
        _words(
            "leden únor březen duben květen červen "
            "červenec srpen září říjen listopad prosinec"
        ),
        _words("led úno bře dub kvě čvn čvc srp zář říj lis pro"),
        "{day}. {month}",
        "{weekday} {day}. {month}",
        "Dnes",
        "Zítra",
        _words(
            "ledna února března dubna května června "
            "července srpna září října listopadu prosince"
        ),
    ),
}
DEFAULT = "en"
# a picture made of the last data (no connection): "as of 15 Dec 18:00"
AS_OF = {
    "en": "as of {when}",
    "pl": "stan na {when}",
    "de": "Stand {when}",
    "fr": "données du {when}",
    "es": "datos de {when}",
    "it": "dati del {when}",
    "nl": "stand {when}",
    "pt": "dados de {when}",
    "cs": "stav k {when}",
}


def language(code: str) -> Language:
    """The names of the language ``code``; English for an unknown one."""
    return LANGUAGES.get(code, LANGUAGES[DEFAULT])


def day_name(day: date, code: str, short: bool = False) -> str:
    """``Monday`` / ``Mon``."""
    names = language(code)
    return (names.short_days if short else names.days)[day.weekday()]


def month_name(day: date, code: str, short: bool = False) -> str:
    """``December`` / ``Dec`` (on its own, not in a date)."""
    names = language(code)
    return (names.short_months if short else names.months)[day.month - 1]


def date_text(day: date, code: str, weekday: bool = False) -> str:
    """``15 December``, ``15 grudnia``, ``15. Dezember``; with ``weekday``:
    ``Monday, 15 December``."""
    names = language(code)
    month = names.month_in_date(day.month)
    if not weekday:
        return names.date.format(day=day.day, month=month)
    return names.weekday_date.format(
        weekday=day_name(day, code), day=day.day, month=month
    )


def day_label(day: date, today: date, code: str, short: bool = False) -> str:
    """``Today``, ``Tomorrow`` or the name of the day (a list of days)."""
    names = language(code)
    if day == today:
        return names.today
    if day == today + timedelta(days=1):
        return names.tomorrow
    return day_name(day, code, short)


def time_text(moment: datetime) -> str:
    """``18:05``, ``9:30`` (24 hours, no leading zero)."""
    return f"{moment.hour}:{moment.minute:02}"


def as_of_text(moment: datetime, code: str) -> str:
    """``as of 15 Dec 18:00``: the time of the data drawn (from a cache)."""
    names = language(code)
    day = names.date.format(day=moment.day, month=month_name(moment, code, True))
    return AS_OF.get(code, AS_OF[DEFAULT]).format(when=f"{day} {time_text(moment)}")
