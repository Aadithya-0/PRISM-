"""The two simple rules, on their own so that analyse.py needs no dataset."""
import re

# ---- two simple rules for messages that lean on the conversation, fixed before any scoring ----
POINTING = set("it its it's this that that's these those they them their theirs he him his she her hers above "
               "mentioned same former latter".split())
PLAIN = POINTING | set("""a an the and or but so then also too of for to in on at by with from about as is are was were be been do
does did done have has had can could will would should may might must i you we me my your our us what why how when where who which
whose if not no yes ok okay please there here any some more most much many long far old big often other else another one ones
explain tell say said mean means happen happened happens work works take takes get gets know give make again next now""".split())


def words(text):
    return re.findall(r"[\w']+", text.lower())


def names_no_subject(text):
    """Every word is a plain one: "why?", "how long does it take?" """
    w = words(text)
    return bool(w) and all(x in PLAIN for x in w)


def points_back(text):
    """Short, with a word such as "it" or "they" that needs the conversation to make sense."""
    w = words(text)
    return 0 < len(w) <= 12 and any(x in POINTING for x in w)
