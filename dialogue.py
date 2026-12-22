"""Text parsing and a LangGraph booking workflow. No model or provider key."""
import json
import re
import unicodedata as ud
from datetime import date, timedelta
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from schedule import DAYS, Clock, Slot, available, nearest, valid

WORDS = json.loads(Path(__file__).with_name('language.json').read_text(encoding='utf-8'))
MONTHS, WEEKDAYS = WORDS['months'], WORDS['days']
SERVICES = {
    'haircut': ('haircut', 'hair cut', 'હેરકટ', 'હેર કટ', 'વાળ કપાવવા', 'વાળ કપાવા', 'बाल कटवाने', 'बाल काटने', 'हेयरकट', 'हेयर कट'),
    'beard': ('beard', 'દાઢી', 'દાઢી ટ્રિમ', 'दाढ़ी', 'ट्रिम', 'trim'),
    'facial': ('facial', 'ફેશિયલ', 'ફેશલ', 'फेशियल', 'फ़ेशियल'),
}
YES = ('yes', 'yes book it', 'yes please', 'confirm', 'book it', 'haan', 'ha', 'han', 'ok', 'okay', 'હા', 'હા બુક કરો', 'બરાબર', 'हाँ', 'हां', 'हा', 'हाँ बुक करें', 'ठीक है', 'बुक कर दो')
NO = ('no', 'nah', 'nahi', 'na', 'ના', 'નહીં', 'नहीं', 'नही', 'मत')
EDIT = ('instead', 'change', 'actually', 'બદલો', 'બદલી', 'બદલે', 'बदल', 'बदलो', 'बदलें', *NO)
CANCEL = ('cancel', 'start over', 'cancel booking', 'રદ કરો', 'કેન્સલ', 'रद्द करो', 'कैंसल', 'कैंसिल')
RELATIVE = (
    (2, ('day after tomorrow', 'પરમદિવસે', 'आने वाला परसों', 'आने वाले परसों')),
    (1, ('tomorrow', 'આવતીકાલે', 'આવતી કાલે', 'આવતીકાલ', 'आने वाला कल', 'आने वाले कल')),
    (0, ('today', 'આજે', 'आज', 'aaj')),
)
AMBIGUOUS = ('kal', 'parso', 'parson', 'कल', 'परसो', 'परसों', 'કાલ', 'કાલે', 'પરમદિવસ', 'પરમ દિવસે')
PERIODS = (
    ('am', ('am', 'a m', 'morning', 'સવારે', 'સવાર', 'सुबह', 'subah', 'savare')),
    ('afternoon', ('afternoon', 'બપોરે', 'બપોર', 'दोपहर', 'dopahar')),
    ('pm', ('pm', 'p m', 'evening', 'સાંજે', 'સાંજ', 'शाम', 'shaam', 'sanje')),
    ('night', ('night', 'tonight', 'રાત્રે', 'રાતે', 'રાત', 'रात')),
)
HOURS = [s.split('|') for s in (
    'one|ek|એક|एक', 'two|do|બે|दो', 'three|teen|ત્રણ|तीन', 'four|char|chaar|ચાર|चार', 'five|panch|paanch|પાંચ|पाँच|पांच',
    'six|chhe|chhah|છ|छह|छः', 'seven|saat|સાત|सात', 'eight|aath|આઠ|आठ', 'nine|nau|નવ|नौ',
    'ten|das|દસ|दस', 'eleven|gyarah|અગિયાર|ग्यारह', 'twelve|barah|બાર|बारह',
)]
SPOKEN_DAYS = {
    'gu': 'એક બે ત્રણ ચાર પાંચ છ સાત આઠ નવ દસ અગિયાર બાર તેર ચૌદ પંદર સોળ સત્તર અઢાર ઓગણીસ વીસ એકવીસ બાવીસ તેવીસ ચોવીસ પચ્ચીસ છવ્વીસ સત્તાવીસ અઠ્ઠાવીસ ઓગણત્રીસ ત્રીસ એકત્રીસ'.split(),
    'hi': 'एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस'.split(),
}
DIGITS = str.maketrans('૦૧૨૩૪૫૬૭૮૯०१२३४५६७८९', '01234567890123456789')


class Draft(TypedDict):
    service: str | None
    day: str | None
    minute: int | None
    pending: bool
    ask: str


def fresh() -> Draft:
    return dict(service=None, day=None, minute=None, pending=False, ask='service')


def normalize(text):
    return ud.normalize('NFKC', text).casefold().translate(DIGITS).strip()


def tokens(text):
    # Keep Indic combining signs attached to letters.
    return ''.join(c if ud.category(c)[0] in 'LMN' else ' ' for c in text).split()


def phrase(text, options):
    padded = ' ' + ' '.join(tokens(text)) + ' '
    return any((' ' + ' '.join(tokens(p)) + ' ') in padded for p in options)


def script_language(text, fallback):
    counts = {lang: sum(c.isalpha() and a <= c <= b for c in text)
              for lang, a, b in [('gu', '઀', '૿'), ('hi', 'ऀ', 'ॿ')]}
    return fallback if counts['gu'] == counts['hi'] else max(counts, key=counts.get)


def parse_date(text: str, now: Clock):
    """Returns date/status plus text with an explicit numeric date removed."""
    def check(year, month, day, remainder):
        try:
            d = date(year, month, day)
        except ValueError:
            return 'dateBad', remainder
        return (d.isoformat() if now.day <= d < now.day + timedelta(days=DAYS) else 'dateBad'), remainder

    explicit = re.search(r'(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)', text)
    slash = re.search(r'(?<!\d)(\d{1,2})[/.](\d{1,2})(?:[/.](\d{4}))?(?!\d)', text)
    if explicit:
        y, mo, d = map(int, explicit.groups())
        return check(y, mo, d, text[:explicit.start()] + ' ' + text[explicit.end():])
    if slash:
        d, mo, y = slash.groups()
        year = int(y) if y else now.day.year + ((int(mo), int(d)) < (now.day.month, now.day.day))
        return check(year, int(mo), int(d), text[:slash.start()] + ' ' + text[slash.end():])
    for lang, names in MONTHS.items():
        spoken = {word:day for day,word in enumerate(SPOKEN_DAYS.get(lang,()),1)}
        day_pattern = r'\d{1,2}' + ''.join('|' + re.escape(word) for word in sorted(spoken,key=len,reverse=True))
        for i, name in enumerate(names, 1):
            name = re.escape(normalize(name)) + ('(?:ે|માં)?' if lang=='gu' else '')
            pattern = rf'(?<!\S)({day_pattern})\s+{name}(?=$|\s|[,.!?।])|(?<!\S){name}\s+({day_pattern})(?=$|\s|[,.!?।])'
            match = re.search(pattern, text)
            if match:
                value = match.group(1) or match.group(2)
                d = int(value) if value.isascii() else spoken[value]
                y = now.day.year + ((i, d) < (now.day.month, now.day.day))
                return check(y, i, d, text[:match.start()] + ' ' + text[match.end():])
    for offset, labels in RELATIVE:
        if phrase(text, labels):
            return (now.day + timedelta(days=offset)).isoformat(), text
    for lang, days in WEEKDAYS.items():
        for i, name in enumerate(days):
            name = normalize(name)
            if phrase(text, (name, name + 'ે') if lang == 'gu' else (name,)):
                offset = (i - (now.day.weekday() + 1) % 7) % 7
                if not offset and phrase(text, ('next', 'આવતા', 'अगले')):
                    offset = 7
                return (now.day + timedelta(days=offset)).isoformat(), text
    return ('ambiguous' if phrase(text, AMBIGUOUS) else None), text


def parse_time(text, context):
    periods = [p for p, names in PERIODS if phrase(text, names)]
    separated = re.sub(r'(\d)([ap]m)\b', r'\1 \2', text)
    if separated != text:
        return parse_time(separated, context)
    explicit = re.search(r'(?<!\d)(\d{1,2}):(\d{2})(?!\d)', text)
    m = 30 if phrase(text, ('half past', 'સાડા', 'સાડે', 'साढ़े', 'साढ़े', 'saade', 'sadhe')) else 0
    if explicit:
        h, m = map(int, explicit.groups())
    elif context or periods or phrase(text, ('at', 'around', 'વાગે', 'વાગ્યે', 'बजे', 'baje', 'vage', 'vagye')):
        if phrase(text, ('દોઢ', 'डेढ़', 'डेढ', 'dedh')):
            h, m = 1, 30
        elif phrase(text, ('અઢી', 'ढाई', 'dhai')):
            h, m = 2, 30
        elif phrase(text, ('noon',)):
            h = 12
        elif phrase(text, ('midnight', 'મધરાત', 'आधी रात')):
            h = 0
        else:
            candidates = [int(t) for t in tokens(text) if t.isascii() and t.isnumeric() and len(t) <= 2]
            candidates += [i for i, labels in enumerate(HOURS, 1) if phrase(text, labels)]
            if len(candidates) != 1:
                return 'timeBad' if len(candidates) > 1 else None
            h = candidates[0]
    else:
        return None
    if m > 59 or h > 23 or len(periods) > 1 or (periods == ['am'] and not 1 <= h <= 12):
        return 'timeBad'
    if periods and 1 <= h <= 12:
        p = periods[0]
        if p == 'am':
            h %= 12
        elif p in ('afternoon', 'pm'):
            h = h % 12 + 12
        else:
            h = h % 12 + (12 if h % 12 >= 6 else 0)
    elif not periods and not explicit and 1 <= h < 10:
        h += 12  # The morning reading is outside this salon's hours.
    return h * 60 + m


class Turn(TypedDict, total=False):
    text: str
    language: str
    draft: Draft
    booked: list[Slot]
    blocked: list[int]
    durations: dict[str, int]
    now: Clock
    route: str
    keys: list[str]
    details: Slot | None
    commit: Slot | None


def interpret(state: Turn):
    s, now = normalize(state['text']), state['now']
    lang, draft = script_language(s, state['language']), state['draft'].copy()
    clean = ' '.join(tokens(s))

    def reply(key, draft=draft):
        return dict(draft=draft, route='respond', keys=[key], language=lang)

    if phrase(s, CANCEL):
        return reply('cancel', fresh())
    # Prefer the corrected clause after an explicit correction marker.
    s = re.split(r'(?:\s*[,;।]\s*|\s+)(?:instead|actually|પરંતુ|પણ|लेकिन|बल्कि)\s+', s)[-1]
    day, rest = parse_date(s, now)
    minute = parse_time(rest, bool(day or draft['day'] or draft['ask'] in ('time', 'changed', 'confirm', 'ambiguous')))
    services = [k for k, names in SERVICES.items() if phrase(s, names)]
    modified = day is not None or minute is not None or bool(services)
    if draft['pending'] and not modified:
        if clean in YES:
            return dict(route='reserve', language=lang)
        if phrase(s, EDIT):
            return reply('changed', {**draft, 'pending':False, 'minute':None, 'ask':'changed'})
        return reply('repeat')
    draft['pending'] = False
    if len(services) > 1:
        return reply('service', {**draft, 'service':None, 'ask':'service'})
    if services:
        draft['service'] = services[0]
    if day not in (None, 'ambiguous', 'dateBad'):
        draft['day'] = day
    if isinstance(minute, int):
        draft['minute'] = minute
    if day in ('ambiguous', 'dateBad'):
        return reply(day, {**draft, 'day':None, 'ask':day})
    if minute == 'timeBad':
        return reply('timeBad', {**draft, 'minute':None, 'ask':'time'})
    if not draft['service']:
        return reply('service', {**draft, 'ask':'service'})
    if not draft['day']:
        key = 'ambiguous' if draft['ask'] == 'ambiguous' else 'date'
        return reply(key, {**draft, 'ask':key})
    if draft['minute'] is None:
        return reply('time', {**draft, 'ask':'time'})
    return dict(route='check', draft=draft, language=lang)


def slot_of(draft):
    return {key:draft[key] for key in ('service', 'day', 'minute')}


def check(state: Turn):
    draft = state['draft']
    slot, booked, now = slot_of(draft), state['booked'], state['now']
    durations, blocked = state.get('durations') or None, state.get('blocked') or ()
    open_ = available(slot, booked, now, durations, blocked)
    choice = slot if open_ else nearest(slot, booked, now, durations, blocked)
    if not choice:
        return dict(draft={**draft, 'minute':None, 'ask':'time'}, keys=['none'])
    key = 'recap' if open_ else ('busy' if valid(slot, now, durations) else 'off')
    return dict(draft={**draft, **choice, 'pending':True, 'ask':'confirm'}, keys=[key, 'confirm'], details=choice)


def reserve(state: Turn):
    """Propose a commit; the API applies it within the SQLite transaction."""
    slot = slot_of(state['draft'])
    if not available(slot, state['booked'], state['now'], state.get('durations') or None, state.get('blocked') or ()):
        return dict(draft=fresh(), keys=['conflict'])
    return dict(draft=fresh(), keys=['done'], details=slot, commit=slot)


def respond(_: Turn):
    return {}


graph = StateGraph(Turn)
for node in (interpret, check, reserve, respond):
    graph.add_node(node.__name__, node)
graph.add_edge(START, 'interpret')
graph.add_conditional_edges('interpret', lambda s: s['route'], {'respond':'respond', 'check':'check', 'reserve':'reserve'})
for name in ('check', 'reserve'):
    graph.add_edge(name, 'respond')
graph.add_edge('respond', END)
BOOKING_GRAPH = graph.compile()
