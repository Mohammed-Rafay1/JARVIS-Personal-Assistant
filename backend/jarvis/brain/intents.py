"""Deterministic intent engine: the primary path for commands.

Fast (<1 ms), works without the LLM, and predictable. Anything it can't parse goes to the LLM.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class Intent:
    tool: str                       # a tool name, or: stop | help | open_any
    args: dict = field(default_factory=dict)


_WAKE = re.compile(r"^(?:(?:hey|hi|okay|ok|hello|yo|a)\s+)?(?:jarvis|jervis|travis|service|jarviss|jarvi|jarvas|"
                   r"jervais|javis|jarwis|derivis|derivi|devis|jadvis|jardis|jarvish)\b[\s,.!]*")
# Whisper's other spellings of "Jarvis" for this voice are also real names, so they are only dropped when a
# command follows: "Davis, play Dilruba on Spotify" -> "play Dilruba on Spotify", but "Davis is late" stays.
_WAKE_NAME_CMD = re.compile(
    # "Get With Closed Board", "There is Open Board" (17 Nov, the laptop mic): "Jarvis" heard as two words
    r"^(?:davis|dervis|purvis|harvis|charvis|get with|get whiz|get wisped|get wist|there is|there's)[\s,.!]+"
    r"(?=(?:please |can you |could you )?(?:open|opened|close|closed|clothes|hide|play|played|"
    r"pause|stop|search|google|find|send|email|check|show|tell|what|what's|how|lock|mute|unmute|set|turn|go|"
    r"launch|start|read|reply|whatsapp|volume|next|skip)\b)")
_POLITE_PRE = re.compile(
    r"^(?:please|kindly|just|now|and|so|um|uh|hey|can you|could you|would you|will you|would you mind|"
    r"i want you to|i'd like you to|i would like you to|i want to|i would like to|i'd like to|"
    r"go ahead and|let's|lets|i need you to|i need to|you can)\b[\s,]*")
_POLITE_POST = re.compile(r"[\s,]*\b(?:please|for me|now|thanks|thank you|jarvis|right now|quickly)$")


def normalize(text: str) -> str:
    t = text.lower().replace("’", "'").replace("‘", "'")
    t = re.sub(r"(?<=\d),(?=\d{3})", "", t)            # 4,500 -> 4500
    t = re.sub(r"[^\w\s@.'%\-:]", " ", t)
    t = re.sub(r"(?<!\w)\.|\.(?!\w)", " ", t)          # drop sentence dots, keep dots inside domains/emails
    t = re.sub(r"\s+", " ", t).strip()
    # typed shorthand on WhatsApp (3 Dec: "What u can do for me" missed the capabilities answer and the chat model
    # made up features; "How are u", "Whats ur name")
    t = re.sub(r"(?<![\w.])r u(?![\w.'])", "are you", t)
    t = re.sub(r"(?<![\w.])u(?![\w.'])", "you", t)
    t = re.sub(r"(?<![\w.])ur(?![\w.'])", "your", t)
    t = re.sub(r"(?<![\w.])(?:plz|pls)(?![\w.'])", "please", t)
    t = re.sub(r"(?<![\w.])(?:thx|thanx)(?![\w.'])", "thanks", t)
    t = re.sub(r"\b([b-hj-z]) ([b-hj-z])\b", r"\1\2", t)   # spelled-out letters: "v s code" -> "vs code"
    t = re.sub(r"\s*\b(?:for me|on my behalf)\b", "", t)    # "open youtube for me on chrome"
    t = re.sub(r"\bwhat'?s ?app\b", "whatsapp", t)  # Whisper's spelling of WhatsApp (not "what's up")
    # "dropped an email for me" (20 Nov) was "draft an email for me"
    t = re.sub(r"^(?:dropped|drafted|drop) (an?|the|new|a new) (e-?mail|mail|reply)\b", r"draft \1 \2", t)
    for _ in range(4):  # "so, jarvis, can you play..." peels off in layers
        new = _POLITE_POST.sub("", _POLITE_PRE.sub("", _WAKE.sub("", _WAKE_NAME_CMD.sub("", t)))).strip()
        if new == t:
            break
        t = new
    # "Davis played Dilruba's song on Spotify": Whisper hears the request as past tense
    t = re.sub(r"^played\b(?=.*\bon (?:spotify|youtube)$)", "play", t)
    # "Jarvis opens Spotify", "playing Dilruba", "closes Chrome": the command verb heard with an ending
    # ("opening hours..." is a question, so only the "-s" forms, and "playing", are taken as commands)
    t = re.sub(r"^(open|play|close|search|launch)(?:s|es)\b", r"\1", t)
    t = re.sub(r"^(open|close)(?:ed|d)\b", r"\1", t)   # "closed board", "opened the board": the past tense
    t = re.sub(r"^clothes?(?= (?:the |my |this |that )?(?:board|dashboard|overview|hud)\b)", "close", t)
    # "Slows, Downloads." for "Close Downloads" on the headset (17 Nov): "close" heard as "slows"/"clothes"
    t = re.sub(r"^(?:slows|clothes|clothe|closes?e)\b(?= \S)", "close", t)
    # "there is a microsoft world file in my laptop named to work please open that" (17 Nov, went to the chat
    # model, which only pretended): said as "open to work word file", which opens it in Word
    _kind = r"(?:microsoft )?(word|world|excel|powerpoint|power point) (?:file|document|doc|sheet|spreadsheet|presentation)"
    _where = r"(?: (?:in|on) (?:my|the|this) (?:laptop|computer|pc|system|desktop))?"
    _named = r" (?:named|called|titled|with the name|by the name(?: of)?) "
    m = re.match(rf"^(?:there is|there's|i have|i've got) (?:a |an )?{_kind}{_where}{_named}(.+?)"
                 rf"(?: (?:please |can you |could you |just )?(?:open|show|launch) (?:it|that|this)(?: one)?)$", t) \
        or re.match(rf"^(?:open|show|launch) (?:the |my |a |that )?{_kind}{_where}{_named}(.+)$", t)
    if m:
        app = {"world": "word", "power point": "powerpoint"}.get(m.group(1), m.group(1))
        t = f"open {m.group(2).strip()} {app} file"
    else:
        m = re.match(rf"^(?:there is|there's|i have) (?:a |an )?(?:file|folder|document){_where}{_named}(.+?) "
                     r"(?:please |can you |could you |just )?open (?:it|that|this)$", t)
        if m:
            t = f"open {m.group(1).strip()}"
    # any longer way of saying it: "there is a file in my downloads folder the name of the file is work you have
    # to open that msword file" (17 Nov): a file name and "open" in one breath
    if len(t.split()) <= 40 and re.search(r"\bopen\b", t) and not t.startswith("open "):
        m = re.search(r"\b(?:(?:the )?name of (?:the|that|this) (?:file|document|doc|sheet) is|"
                      r"(?:file|document|doc|sheet|presentation) (?:is )?(?:named|called|titled))"
                      r" (.+?)(?= you\b| please\b| can you\b| could you\b| and\b| so\b| open\b|$)", t)
        if m:
            name = re.sub(r"^(?:the |a )", "", m.group(1).strip())
            app = re.search(r"\b(?:ms ?)?(word|world|excel|powerpoint|power point)\b", t)
            app = {"world": "word", "power point": "powerpoint"}.get(app.group(1), app.group(1)) if app else ""
            t = f"open {name} {app} file" if app else f"open {name}"
    t = re.sub(r"^(?:s?h+sh+|shh+|shush|hush|sh)$", "stop", t)   # "Shh." (17 Nov) went to the chat model
    # "Open while LinkedIn." (17 Nov): a stray filler word between the verb and the name
    t = re.sub(r"^(open|close|launch|play) (?:while|well|uh|um|ah|er|the uh|like) ", r"\1 ", t)
    # "open downloads folder from my laptop": where it is goes without saying
    t = re.sub(r"\s+(?:from|on|in|of) (?:my|the|this) (?:laptop|computer|pc|system|machine|device)$", "", t)
    t = re.sub(r"^playing\b(?=.+\bon (?:spotify|youtube)$)", "play", t)
    # "Jarvis gave me an update about everything" (16 Nov, twice): "give me", heard in the past tense
    t = re.sub(r"^gave me\b", "give me", t)
    t = re.sub(r"^tells me\b", "tell me", t)
    return t


_ORDINALS = {"first": 1, "1st": 1, "one": 1, "1": 1, "second": 2, "2nd": 2, "two": 2, "2": 2, "to": 2, "too": 2,
             "third": 3, "3rd": 3, "three": 3, "3": 3, "fourth": 4, "4th": 4, "four": 4, "4": 4,
             "last": -1, "top": 1}

# Confirmations as people actually say them: "yes, please send it", "okay go ahead and send it", "send it now".
# (A strict list once turned "yes, please send it" into an edit request that ended up inside an email.)
_YES_LEAD = r"(?:(?:yes|yeah|yep|yup|sure|ok|okay|alright|all right|please|go ahead|right|great|perfect|fine|and|so)\s+)*"
_YES_CORE = (r"(?:send|send it|send that|send this|send the (?:e-?mail|mail|message|reply)|send it (?:now|off|over)|"
             r"go ahead|do it|confirm|confirmed|please do|yes|yeah|yep|yup|sure|ok|okay|alright|sounds good|perfect|"
             r"looks good|looks fine|correct|that's right|right|absolutely|go for it|ship it|that's fine|fine)")
YES = re.compile(r"^" + _YES_LEAD + _YES_CORE + r"(?:\s+(?:please|now|then|sir))*$")
NO = re.compile(r"^(?:no|nope|nah|cancel|cancel it|don't|do not|don't send|don't send it|do not send|stop|"
                r"never ?mind|leave it|keep it|save it|keep it as a draft|discard|forget it|not now|no thanks)$")
STOP = re.compile(r"^(?:stop|stop talking|cancel|never ?mind|nothing|shut up|quiet|be quiet|silence|"
                  r"that's all|that is all|forget it|no thanks|no thank you|go away|dismiss|enough|ok stop|"
                  r"okay stop|hush|bye|goodbye|good bye|bye bye|bye for now|end call|end the call|hang up|"
                  r"that's it|that will be all|that'll be all|go to sleep|dismissed|you can go|see you|see you later)$")


# "Hey Jarvis" as Whisper writes it for different accents. Names that are also real names (Travis, Davis)
# only count after a greeting, so "Travis is late" never wakes it. The "hey" itself is often misheard
# ("Edge Jarvis", 4 Nov), so any one short word before a clear "Jarvis" counts too.
_NAME = r"(?:jarvis|jarviss|jarvi|jarvas|jervis|jervais|javis|jarwis|derivis|derivi|devis|dear ?wiz|dear ?viss|" \
        r"jadvis|jardis|jarvish|jervish)"   # "Hey, Jadvis." on the headset mic, 17 Nov
WAKE_TEXT = re.compile(
    r"^\W*(?:(?:(?:hey|hi|hay|hey there|okay|ok|hello|yo|a|edge|hate|age|eh|aye)[\s,]+(?:" + _NAME[3:-1] +
    r"|travis|davis|service|jerry|jarvey|jarvie|jarby|harvis|charvis|dervis|dervish|darvis|garvis|jarviz"
    r"|dear[\s,]+this(?=\W*$)))"   # "Hey, dear, this." (17 Nov): only when nothing else was said
    r"|(?:[a-z']{1,8}[\s,]+)?" + _NAME + r")\b[\s,.!?]*(?P<rest>.*)$", re.I)


def mentions_wake(text: str) -> bool:
    """True if "Hey Jarvis" (or the bare name) is anywhere in the text: "...the video. Hey Jarvis." """
    return any(WAKE_TEXT.match(text[m.start():]) for m in re.finditer(r"\b\w", text))


def wake_phrase(text: str) -> str | None:
    """None if the text doesn't start with "Hey Jarvis"; else whatever was said after it ("" if nothing)."""
    m = WAKE_TEXT.match(text.strip())
    return None if m is None else m.group("rest").strip()


def _asks_capabilities(t: str) -> bool:
    """Any short phrasing of "what can you do": spoken word order varies ("what you can do for me",
    "tell me what all you can do", "what things can you do")."""
    if len(t.split()) > 12:
        return False
    return bool(re.search(r"\bwhat\b.*\b(?:can|could) you\b.*\b(?:do|help|handle|offer)\b"
                          r"|\bwhat\b.*\byou (?:can|could|are able to) (?:do|help|handle|offer)\b"
                          r"|\b(?:your|you'?re) (?:capabilities|abilities|features|skills|powers)\b"
                          r"|\bwhat are you (?:capable|good) (?:of|at)\b", t))


# Short "bye <anything>": Whisper spells "Jarvis" many ways for different accents ("bye derivi", "bye dear-wiz")
_BYE = re.compile(r"^(?:ok |okay |thanks |thank you )?(?:(?:bye|goodbye|good bye|bye bye|by by)(?: [\w'-]+){0,2}|"
                  r"buy (?:jarvis|jervis|javis|travis|service|services)|"
                  r"by (?:j[\w'-]*|travis|davis|service|services))$")   # "Okay, by James." (20 Nov)


def is_goodbye(t: str) -> bool:
    """You're done talking ("bye Jarvis", "goodbye", "okay, by James"): ends the call, whatever was being asked."""
    return bool(_BYE.match(t)) or t in ("bye", "goodbye", "good bye", "bye bye", "bye for now", "end call",
                                        "end the call", "hang up", "see you", "see you later")
# checking the line is open: answer, don't act
# ("Can you listen me?" on 18 Nov went to the chat model, which was still loading: no answer at all)
_ACK = re.compile(r"^(?:listen to me|listen me|are you listening|are you listening to me|can you hear me|hear me|"
                  r"do you hear me|you hear me|you listening|you listening to me|listening to me|"
                  r"you there|are you there|hello|hi|hey|testing|test|mic test|listen)$")
# small talk with one right answer: the chat model gave a different one each time ("I'm just a software, sir",
# "I'm a bit of a chatbot", "I'm fine, sir, just checking in on your plans for the weekend")
_HOW_ARE_YOU = re.compile(r"^(?:(?:hi|hello|hey) )?(?:how are you|how are you doing|how're you|how you doing|"
                          r"how's it going|how is it going|how have you been|how's everything|how do you do|"
                          r"are you (?:ok|okay|good|well|fine|alright))(?: today| now| sir)?$")
_YOUR_NAME = re.compile(r"^(?:what(?:'s| is|s) your name|your name|tell me your name|who are you|"
                        r"what should i call you|what do i call you|what are you called)$")


def parse_choice(t: str) -> int | None:
    m = re.match(r"^(?:the |number |option |no )?(first|second|third|fourth|1st|2nd|3rd|4th|one|two|three|four|"
                 r"[1-4]|last|top)(?: one| option| file| result)?$", t)
    if m:
        return _ORDINALS[m.group(1)]
    m = re.match(r"^(?:open |pick |choose |select )(?:the |number )?(first|second|third|fourth|1st|2nd|3rd|4th|"
                 r"one|two|three|four|[1-4]|last|top)(?: one)?$", t)
    return _ORDINALS[m.group(1)] if m else None


_FILE_KIND = (r"pdf|file|document|doc|docx|spreadsheet|sheet|excel file|excel sheet|excel|word file|"
              r"word document|word doc|presentation|deck|slides|slide deck|ppt|powerpoint|image|photo|picture|"
              r"screenshot|video|zip|csv|text file")
_KIND_NORMAL = {"excel file": "excel", "excel sheet": "excel", "word file": "word", "word document": "word",
                "word doc": "word", "slide deck": "deck", "docx": "word", "text file": "text", "file": ""}

# where a file lives, as people say it: "from my downloads", "on the desktop", "in documents folder"
_PLACES = r"(?:desktop|downloads?|documents?|pictures?|photos|music|videos?|one ?drive)"
_LOC = re.compile(r"\s+(?:in|on|from|inside|at|under|within|into)\s+(?:my |the |this )?(?P<place>" + _PLACES +
                  r")(?: folder| directory)?$")
_ON_MACHINE = re.compile(r"\s+(?:in|on|from|inside)\s+(?:my |this |the )?(?:laptop|computer|pc|system|drive|machine|"
                         r"c drive|hard drive|disk)$")
_EXT = re.compile(r"\.(?:rar|zip|7z|pdf|docx?|xlsx?|xlsm|csv|pptx?|txt|md|png|jpe?g|heic|gif|mp4|mov|mkv|mp3|wav|"
                  r"exe|msi|iso|psd|ai|json|py|js|html?)\b|\bdot (?:rar|zip|pdf|docx?|xlsx?|csv|pptx?|txt|png|jpe?g|mp4|mp3|exe)\b")
_FOLDERISH = r"(?:folder|directory|project|repo|repository)"


def _place(name: str) -> str:
    n = name.replace(" ", "")
    return {"download": "downloads", "document": "documents", "picture": "pictures", "photos": "pictures",
            "video": "videos"}.get(n, n)


def file_target(s: str) -> dict:
    """"flyer data.rar file from my downloads" -> {query: "flyer data.rar", kind: "", where: "downloads"};
    "a project solvix on my desktop" -> {query: "solvix", kind: "folder", where: "desktop"}."""
    s = re.sub(r"\s+dot (\w+)\b", r".\1", _ON_MACHINE.sub("", s.strip()))  # "report dot pdf" -> "report.pdf"
    where = ""
    m = _LOC.search(s)
    if m:
        where, s = _place(m.group("place")), s[:m.start()]
    s = _ON_MACHINE.sub("", s)
    s = re.sub(r"^(?:the|my|a|an|this|that|any)\s+", "", s.strip())
    kind = ""
    m = re.match(r"^" + _FOLDERISH + r"(?:s)?(?: (?:called|named|for))?\s+(?P<q>.+)$", s)
    if m:
        kind, s = "folder", m.group("q")
    m = re.match(r"^(?P<q>.+?)\s+" + _FOLDERISH + r"$", s)
    if m:
        kind, s = "folder", m.group("q")
    m = re.match(r"^(?:(?P<k>" + _FILE_KIND + r")s?)(?: (?:called|named))?\s+(?P<q>.+)$", s)
    if m and m.group("k") in ("file", "pdf", "document", "spreadsheet", "presentation", "image", "photo", "video",
                              "zip", "excel file", "word file", "word document"):
        kind, s = _KIND_NORMAL.get(m.group("k"), m.group("k")), m.group("q")
    m = re.match(r"^(?P<q>.+?)\s+(?P<k>" + _FILE_KIND + r")$", s)
    if m and not kind:
        kind, s = _KIND_NORMAL.get(m.group("k"), m.group("k")), m.group("q")
    s = re.sub(r"\s+(?:called|named)$", "", re.sub(r"^(?:called|named)\s+", "", s.strip()))
    return {"query": s.strip(), "kind": kind, "where": where}


def _file_signal(s: str) -> bool:
    """Words that make "where is X" about a file, not a place or a fact ("where is Lahore")."""
    return bool(_LOC.search(s) or _ON_MACHINE.search(s) or _EXT.search(s)
                or re.search(r"\b(?:" + _FILE_KIND + r"|" + _FOLDERISH + r"|files|folders)\b", s))


def _find_file(t: str) -> Intent | None:
    """Questions about where a file is: "where is the flyer data.rar file in my laptop", "check if there is
    a project Solvix on my desktop", "locate my CV", "do I have a file called budget"."""
    m = re.match(r"^(?:tell me |show me |can you tell me |do you know )?where(?:'s| is| are| did i (?:save|put|keep|"
                 r"download|store)| have i (?:saved|put|kept|stored)| can i find)(?: the| my| a)? (?P<x>.+?)"
                 r"(?: (?:is|are|located|saved|kept|stored|gone))?$", t)
    if m and _file_signal(m.group("x")):
        return Intent("find_file", file_target(m.group("x")))
    m = re.match(r"^(?:check |see |find out |tell me |can you check )?(?:if|whether) (?:there(?:'s| is| are) |"
                 r"i have |i've got |we have )(?:a |an |any |the )?(?P<x>.+?)(?: or not)?$", t) \
        or re.match(r"^(?:do i have|is there|are there|have i got|does)(?: a| an| any| the)? (?P<x>.+?)(?: exist| or not)?$", t)
    if m and _file_signal(m.group("x")):
        return Intent("find_file", file_target(m.group("x")))
    m = re.match(r"^(?:locate|find the location of|find where)(?: the| my)? (?P<x>.+?)(?: is)?$", t)
    if m:
        return Intent("find_file", file_target(m.group("x")))
    return None


def _media(t: str) -> Intent | None:
    if re.match(r"^(?:pause|resume|unpause|continue|continue playing|play|stop the music|stop music|stop playing|"
                r"stop the video|pause (?:the |this )?(?:music|song|video|track|playback|it)|"
                r"resume (?:the )?(?:music|song|video|playback)|play (?:the )?music)$", t):
        return Intent("media_control", {"action": "play_pause"})
    if re.match(r"^(?:next|skip|skip it|skip this|skip (?:this |the )?(?:song|track|video)|"
                r"(?:play )?(?:the )?next (?:one|song|track|video)|next please)$", t):
        return Intent("media_control", {"action": "next"})
    if re.match(r"^(?:previous|go back|back|(?:play )?(?:the )?(?:previous|last) (?:one|song|track|video)|"
                r"play (?:that|it) again)$", t):
        return Intent("media_control", {"action": "previous"})
    return None


_MACHINE = r"(?:the |my |this )?(?:laptop|computer|pc|system|machine|device)"


def _sleep(t: str) -> bool:
    """"put my laptop to sleep mode", "sleep the computer", "activate sleep mode" (not "go to sleep",
    which is said to Jarvis)."""
    return bool(re.match(rf"^(?:put|send|turn|switch|set) {_MACHINE} (?:to|into|in|on) (?:the )?sleep(?: mode)?$", t) or
                re.match(rf"^(?:sleep|hibernate) {_MACHINE}$", t) or
                re.match(rf"^{_MACHINE} (?:sleep mode|to sleep|go to sleep)$", t) or t == "sleep mode" or
                re.match(rf"^(?:activate|enable|turn on|start) (?:the )?sleep mode(?: on {_MACHINE})?$", t))


def _volume(t: str) -> Intent | None:
    m = re.match(r"^(?:set |change |turn |put )?(?:the )?(?:volume|sound) (?:to |at |level )?(\d{1,3})(?: ?%| percent)?$", t) \
        or re.match(r"^(?:set |change |put )?(?:the )?volume (?:level )?(?:to|at) (\d{1,3})(?: ?%| percent)?$", t)
    if m:
        return Intent("set_volume", {"action": "set", "level": m.group(1)})
    if re.match(r"^(?:volume up|sound up|louder|(?:a bit |little )?louder|turn (?:it|the volume|the sound|volume) up|"
                r"increase (?:the )?volume|raise (?:the )?volume|turn up (?:the )?(?:volume|sound)|pump it up)$", t):
        return Intent("set_volume", {"action": "up"})
    if re.match(r"^(?:volume down|sound down|quieter|softer|(?:a bit |little )?quieter|turn (?:it|the volume|the sound|volume) down|"
                r"decrease (?:the )?volume|lower (?:the )?volume|reduce (?:the )?volume|turn down (?:the )?(?:volume|sound))$", t):
        return Intent("set_volume", {"action": "down"})
    m = re.match(r"^(mute|unmute)(?: the)?(?: volume| sound| audio| computer| laptop| speakers| it)?$", t)
    if m:
        return Intent("set_volume", {"action": m.group(1)})
    if re.match(r"^(?:what(?:'s| is) (?:the )?volume|current volume)$", t):
        return Intent("set_volume", {"action": "set", "level": ""})
    return None


_EMAIL_LINK = (r"that|saying|to say|and say|and tell (?:him|her|them)|telling (?:him|her|them)|to tell (?:him|her|them)|"
               r"and let (?:him|her|them) know|letting (?:him|her|them) know|to let (?:him|her|them) know|"
               r"asking (?:him|her|them)|and ask (?:him|her|them)|to ask (?:him|her|them)|about|regarding|re")
_EMAIL = re.compile(
    r"^(?:send |write |compose |draft |shoot |drop )?(?:an |a )?(?:e-?mail|mail)(?: to)? "
    r"(?P<to>[\w.@'+-]+(?: [\w.@'+-]+){0,2}?) (?P<link>" + _EMAIL_LINK + r") (?P<about>.+)$")
_EMAIL2 = re.compile(r"^(?:e-?mail|mail|write to)(?P<to>[\w.@'+-]+(?: [\w.@'+-]+){0,2}?) (?P<link>"
                     + _EMAIL_LINK + r") (?P<about>.+)$")


_WA = r"(?:whatsapp|whats app)"
_SAYING = r"(?:that|saying|to say|and say|and tell (?:him|her|them)|telling (?:him|her|them)|to tell (?:him|her|them))"


def _whatsapp(t: str) -> Intent | None:
    """'WhatsApp Ali that I'm running late', 'send a WhatsApp message to Sara', 'message Basit on WhatsApp'."""
    if not re.search(r"\b" + _WA + r"\b", t) and not re.match(r"^(?:message|text) ", t):
        return _texting(t)
    m = re.match(r"^(?:send |write )?(?:a |an )?" + _WA + r"(?: message)? (?:to )?(?P<to>[\w .'-]+?)"
                 r"(?: on " + _WA + r")? " + _SAYING + r" (?P<msg>.+)$", t) \
        or re.match(r"^(?:message|text) (?P<to>[\w .'-]+?) on " + _WA + r" " + _SAYING + r" (?P<msg>.+)$", t)
    if m:
        return Intent("whatsapp_message", {"contact": m.group("to").strip(), "message": m.group("msg").strip()})
    m = re.match(r"^(?:send |write )?(?:a |an )?" + _WA + r"(?: message)?(?: to (?P<to>[\w .'-]+))?$", t) \
        or re.match(r"^(?:message|text) (?P<to>[\w .'-]+?) on " + _WA + r"$", t)
    if m:
        to = (m.groupdict().get("to") or "").strip()
        return Intent("whatsapp_ask", {"contact": "" if to in ("someone", "somebody", "anyone") else to})
    return _texting(t)


_NOBODY = {"", "someone", "somebody", "anyone", "him", "her", "them", "a friend"}


def _texting(t: str) -> Intent | None:
    """Everyday ways of asking for a message, from the log: "find Mustafa and send him a text hi",
    "send a text to someone on WhatsApp", "send Ali a message on WhatsApp saying hello", "text Ali that
    I'm late". Email has its own words, so anything mentioning mail is left to the email parser."""
    if re.search(r"\b(?:e-?mails?|mail|inbox|gmail)\b", t):
        return None
    has_wa = re.search(r"\b" + _WA + r"\b", t)
    s = re.sub(r"\s*\b(?:on|in|via|through|using|over) " + _WA + r"\b", "", t).strip()
    if has_wa and re.search(r"\b(?:check|read|any|new|received|unread|got|show)\b", s) \
            and not re.search(r"\b(?:send|write|drop|text|message)\b(?! i have)", s.replace("text i have", "")):
        return Intent("say", {"text": "I can't read your WhatsApp messages yet, sir. I can send one for you: "
                                      "just tell me who to message."})
    to = ""
    m = re.match(r"^(?:find|search for|look for|look up|go to|open) (?P<to>[\w .'-]+?)(?:'s chat)? and (?P<rest>.+)$", s)
    if m:
        to, s = m.group("to"), m.group("rest")
    msg = ""
    m = re.match(r"^(?:send|write|drop)(?: (?P<to>(?!an?\b|the\b)[\w'-]+(?: (?!an?\b)[\w'-]+)?))? (?:a |an )?(?:quick )?"
                 r"(?:text|message|msg|text message)\b(?P<after>.*)$", s)
    if m:
        to = to if (m.group("to") or "") in _NOBODY else m.group("to")
        after = m.group("after").strip()
        k = re.match(r"^to (?P<to>[\w .'-]+?)(?: " + _SAYING + r" (?P<msg>.+))?$", after)
        if k:
            to = k.group("to") if to in _NOBODY else to
            msg = k.group("msg") or ""
        else:
            msg = re.sub(r"^(?:" + _SAYING + r"|saying|says|:|,)\s*", "", after)
    else:
        m = re.match(r"^(?:text|message) (?P<to>(?!me\b)[\w'-]+(?: [\w'-]+)?)(?:(?: " + _SAYING + r"|,|:) (?P<msg>.+))?$", s)
        if not m or not (has_wa or m.group("msg")):  # "message Ali" alone is too vague without WhatsApp
            return None
        to, msg = m.group("to"), m.group("msg") or ""
    to = "" if to.strip() in _NOBODY else to.strip()
    msg = msg.strip(" -,:")
    if to and msg:
        return Intent("whatsapp_message", {"contact": to, "message": msg})
    return Intent("whatsapp_ask", {"contact": to, "message": msg})


_PLAY_IT = re.compile(
    r"^(?:please )?(?:play|resume|continue|put on) (?:it|that|this)(?: now| again| please)?$"
    r"|^(?:please )?(?:start|restart|press play on|hit play on) (?:it|that|this|the song|the music|the track|"
    r"the video|that song|this song)(?: now| again| please)?$"
    r"|^(?:press|hit|click) play$|^start playing$")  # "play that song" still asks which song


def _email_period(t: str) -> str:
    """'past 24 hours' / 'yesterday' / 'this week' / 'unread' -> the inbox period to check."""
    if re.search(r"\b(?:past|last) (?:24|twenty[- ]four) hours?\b|\b(?:past|last) day\b", t):
        return "24h"
    if re.search(r"\byesterday\b", t):
        return "yesterday"
    if re.search(r"\b(?:this week|recently|lately|recent|(?:past|last) (?:few|couple of|2|two|3|three) days)\b", t):
        return "recent"
    if re.search(r"\b(?:unread|new)\b", t):
        return "unread"
    return "today"


def _email(t: str) -> Intent | None:
    # "email is connected now? you can send the email", "is my email working" (10 Nov, after a reconnect)
    if len(t.split()) <= 14 and re.search(r"\b(?:e-?mails?|gmail) (?:is |are )?(?:connected|working|set up|linked|"
                                          r"back|fixed|okay|ok)\b|\bconnected (?:to|my|the) (?:e-?mail|gmail)\b", t):
        return Intent("email_status")
    # "which emails do I need to reply to", "any emails I have to answer", "what's waiting for my reply"
    if len(t.split()) <= 14 and (
            re.search(r"\b(?:e-?mails?|mails?|messages?|inbox)\b", t) and re.search(r"\b(?:reply|replies|respond|answer|get back)", t)
            or re.search(r"\bwaiting (?:for|on) (?:my |a )?(?:reply|response|answer)\b", t)):
        return Intent("emails_to_reply")
    m = _EMAIL.match(t) or _EMAIL2.match(t)
    if m:
        link, about = m.group("link"), m.group("about")
        if link.startswith(("ask", "and ask", "to ask")):
            about = "ask them " + about
        elif link in ("about", "regarding", "re"):
            about = "about " + about
        return Intent("draft_email", {"to": m.group("to"), "about": about})
    short = len(t.split()) <= 14
    # "can you send email to someone?" is a question about the ability, not a command
    if short and re.search(r"\b(?:can|could|will) you (?:send|write|draft|compose)\b.*\b(?:e-?mails?|mails?)\b", t) \
            and not re.search(r"\b(?:that|saying|about|telling|asking)\b", t):
        m = re.search(r"\bto (?P<to>(?!someone|anyone|somebody|people)[\w.@'-]+(?: [\w.@'-]+)?)$", t)
        return Intent("email_ask_content", {"to": m.group("to") if m else ""})
    if re.match(r"^(?:send|write|draft|compose)(?: an| a| new| a new)? (?:e-?mail|mail)"
                r"(?: for me| now| to (?:someone|somebody|anyone|anybody))?$", t) \
            or re.match(r"^(?:e-?mail|mail) (?:someone|somebody|anyone|anybody)$", t):
        return Intent("email_ask_content", {"to": ""})
    m = re.match(r"^(?:send|write|draft|compose)(?: an| a)? (?:e-?mail|mail) to "
                 r"(?P<to>(?!(?:someone|somebody|anyone|anybody)\b)[\w.@'-]+(?: [\w.@'-]+)?)$", t)
    if m:  # recipient but no message yet: ask what to say
        return Intent("email_ask_content", {"to": m.group("to")})
    # "what emails have I received", "tell me about my emails", "read my emails", "what did I get today"
    if short and not re.match(r"^(?:read|summari[sz]e|open)\b", t) \
            and not re.search(r"\bfrom (?!yesterday|today|this|the last|the past|last|past)\w", t) \
            and re.search(r"\b(?:e-?mails?|mails?|inbox)\b", t) and re.search(
            r"\b(?:received|receive|got|get|getting|came|come|arrived|new|unread|today|tell me|show|read|list|"
            r"what|which|any|latest|recent|check|see|yesterday|past|last|hours?|week)\b", t):
        return Intent("check_email", {"period": _email_period(t)})
    if re.search(r"\b(?:who(?:'s| has| have)? (?:e-?mailed|mailed|sent me|written)|anyone (?:e-?mail|mail)|"
                 r"any (?:new |unread )?(?:e-?mails?|mails?|messages in my inbox)|check (?:my |the )?(?:e-?mails?|mail|inbox)|"
                 r"do i have (?:any )?(?:new |unread )?(?:e-?mails?|mail)|what(?:'s| is) in my inbox|"
                 r"how many (?:new |unread )?(?:e-?mails|mails)|(?:new|unread) (?:e-?mails|mail)|my inbox)\b", t):
        return Intent("check_email", {"period": _email_period(t)})
    # "every Cheamills I have received in past 24 hours": the word "emails" misheard, but nothing else
    # Jarvis reads arrives like that (WhatsApp reading isn't supported and says so before this)
    if short and re.search(r"\b(?:i have|i've|have i|did i|i) (?:received|got)\b", t) \
            and re.search(r"\b(?:what|which|every|any|all|anything|tell me|show|list)\b", t) \
            and re.search(r"\b(?:today|yesterday|this morning|(?:past|last) \d+ hours?|(?:past|last) (?:day|hour))\b", t):
        return Intent("check_email", {"period": _email_period(t)})
    m = re.match(r"^(?:read|summari[sz]e|open)(?: me)?(?: the| my)? (?:latest|last|newest|most recent|recent|new)? ?"
                 r"(?:e-?mail|mail|message)(?: from (?P<who>.+))?$", t) \
        or re.match(r"^what did (?P<who>.+?) (?:say|send|e-?mail|write)(?: me)?(?: about)?$", t)
    if m:
        return Intent("read_email", {"sender": (m.groupdict().get("who") or "").strip()})
    return None


# "play that song" has nothing to search for; ask instead of playing whatever YouTube returns
_VAGUE = re.compile(r"^(?:that|this|the|a|any|some|one|my|your)?\s*(?:song|track|video|music|tune|number)s?"
                    r"(?: (?:for me|please|again|now))?$")


def _song_target(q: str) -> str:
    """Drop filler so "any bollywood song" searches as "bollywood song"."""
    return re.sub(r"^(?:any|some|a|an|the|me)\s+", "", q).strip()


_CC = r"(?:claude(?: code)?|the (?:claude(?: code)? )?task|the (?:coding )?task|my task|that task|it)"


def _claude_task_control(t: str) -> Intent | None:
    """The task Jarvis handed Claude Code: "is Claude Code done?", "what is Claude Code doing", "stop Claude Code"."""
    if re.match(r"^(?:stop|cancel|kill|abort|end|halt)(?: the)? claude(?: code)?(?: task)?(?: now)?$"
                r"|^(?:stop|cancel|abort) (?:the|that|my) (?:claude(?: code)? )?task$", t):
        return Intent("claude_task_stop")
    if re.search(r"\bclaude\b", t) and re.search(
            r"^(?:is|has) " + _CC + r" (?:done|finished|complete|completed|ready|still (?:working|running|going))"
            r"|^(?:did|has) " + _CC + r" (?:finish|finished|complete|completed|done)"
            r"|^what(?:'s| is) " + _CC + r" (?:doing|working on|up to)"
            r"|^how(?:'s| is) (?:the |my )?claude(?: code)? task(?: going| doing)?"
            r"|^(?:claude(?: code)? )?task (?:status|progress|update)$|^status of (?:the )?claude(?: code)? task", t):
        return Intent("claude_task_status")
    if re.match(r"^(?:is the task (?:done|finished)|is it done yet|is my task (?:done|finished))$", t):
        return Intent("claude_task_status")
    return None


_PROMPT_HEAD = re.compile(
    r"^(?:give|send|enter|put|type|write|paste|add|pass|submit|drop)(?: it| this| that)?(?: as)?"
    r"(?: (?:a|the|my|this|that|one|another))? (?:prompt|task|command|request|instruction)s?\b(?P<rest>.*)$")
_PROMPT_HERE = re.compile(r"^(?:there|here|in it|to it|in there|in that(?: one| project)?|in this(?: one| project)?|"
                          r"in the same(?: one| project)?)\b\s*")
_PROMPT_PROJECT = re.compile(r"^(?:in|into|for|on|to|at|inside) (?:my |the )?(?:project )?(?P<p>.+)$")
_PROJECT_END = re.compile(r"\s+(?:(?:in|on|with|using|via|through) (?:my )?claude(?: code)?|project)\b[:,]?\s*|"
                          r"\s*[:,]\s+|\s+(?:to|that|saying|which says|and ask it to|and tell it to)\s+")
_CLAUDE_AGAIN = re.compile(r"^(?:just |you )?(?:do it|do that|send it|put it|give it|pass it|run it)(?: yourself)?"
                           r" (?:in|on|to|with|through|using|into) (?:my |the )?claude(?: code)?$")


def _prompt_request(t: str) -> Intent | None:
    """A task for Claude Code, said the way people say it on the phone (5 Nov WhatsApp test): "give prompt in
    Polani mono", "enter this as a prompt in my project Polani mono in Claude Code <task>", "give prompt there
    to <task>" (the project we were just talking about), "give prompt", "do it yourself in my Claude"."""
    if _CLAUDE_AGAIN.match(t):
        return Intent("claude_code_task", {"project": "", "task": "", "here": "1"})
    m = re.match(r"^prompt claude(?: code)?(?: (?:in|for|on) (?:my |the )?(?:project )?(?P<p>.+?))? to (?P<task>.+)$", t)
    if m:
        return Intent("claude_code_task", {"project": (m.group("p") or "").strip(), "task": m.group("task").strip()})
    m = _PROMPT_HEAD.match(t)
    if not m:
        return None
    rest = re.sub(r"^\s*(?:to|for|in|on|into) (?:my )?claude(?: code)?\b", "", m.group("rest")).strip()
    project, here = "", False
    h = _PROMPT_HERE.match(rest)
    if h:
        here, rest = True, rest[h.end():]
    else:
        pm = _PROMPT_PROJECT.match(rest)
        if pm:
            body = pm.group("p")
            end = _PROJECT_END.search(body)
            project, rest = (body[:end.start()], body[end.end():]) if end else (body, "")
    task = re.sub(r"^(?:to|that|saying)\s+", "", rest.strip()).strip(" :,")
    args = {"project": project.strip(), "task": task}
    if here:
        args["here"] = "1"
    return Intent("claude_code_task", args)


_OFFICE_APP = r"(?:microsoft |ms )?(?P<app>excel|word)"
_EXCEL_THING = r"(?:excel )?(?:file|sheet|spreadsheet|workbook)|excel"
_WORD_THING = r"(?:word )?(?:file|document|doc)|word"
_FRESH = r"(?:new|blank|empty|fresh)"


def _office_app(words: str) -> str:
    return "excel" if re.search(r"\b(?:excel|sheet|spreadsheet|workbook)\b", words) else \
        "word" if re.search(r"\b(?:word|document|doc)\b", words) else ""


def _office(t: str) -> Intent | None:
    """Excel and Word files to work on (5 Nov): "open Excel" asks new or existing; "open a blank sheet in Excel",
    "create a new Word document" start one; "open my budget Excel file" opens that one to edit; "save it (as X)",
    "close the file", "undo" act on the file being worked on."""
    m = re.match(rf"^(?:open|launch|start|run|bring up|load)(?: up)?(?: the)? {_OFFICE_APP}(?: app| application)?$", t)
    if m:
        return Intent("office_open", {"app": m.group("app"), "mode": ""})
    m = re.match(rf"^(?:open|create|make|start|give me|get me|i want|i need|new|add)(?: me)?(?: up)?(?: a| an| the)?"
                 rf"(?: {_FRESH})?(?: {_OFFICE_APP})?(?: (?P<thing>file|sheet|spreadsheet|workbook|document|doc))?"
                 rf"(?: (?:in|on|with|using) {_OFFICE_APP.replace('app>', 'app2>')})?$", t)
    if m and re.search(rf"\b{_FRESH}\b|^(?:create|make|new|give me|get me|i want|i need|add)\b", t):
        app = _office_app(t)
        if app and (m.group("thing") or m.group("app") or m.group("app2")):
            return Intent("office_open", {"app": app, "mode": "new"})
    m = re.match(r"^(?:open|edit|change|update|work on)(?: an| a| the| my| one of my)? (?:existing|old|saved|previous)"
                 r" (?P<w>.+)$", t)
    if m and _office_app(m.group("w")):
        return Intent("office_open", {"app": _office_app(m.group("w")), "mode": "existing", "query": ""})
    m = re.match(r"^(?:open|edit|update|work on)(?: the| my)? (?P<q>.+?) (?P<w>excel file|excel sheet|excel workbook|"
                 r"spreadsheet|workbook|word file|word document|word doc|excel|word)$", t)
    if m and m.group("q") not in ("a", "an", "new", "blank", "empty", "existing"):
        return Intent("office_open", {"app": _office_app(m.group("w")), "mode": "existing", "query": m.group("q")})
    m = re.match(r"^(?:open|edit|update|work on)(?: the| my)? (?P<q>.+?\.(?:xlsx|xls|xlsm|csv|docx|doc))$", t)
    if m:
        q = m.group("q")
        return Intent("office_open", {"app": "excel" if re.search(r"\.(?:xlsx?|xlsm|csv)$", q) else "word",
                                      "mode": "existing", "query": q})
    m = re.match(r"^(?:please )?save(?: it| this| that| the (?:file|sheet|spreadsheet|workbook|document|doc|excel file|"
                 r"word file|changes))?(?: now| please)?(?: as (?P<name>.+))?$", t)
    if m:
        return Intent("office_save", {"name": (m.group("name") or "").strip()})
    if re.fullmatch(r"(?:please )?(?:undo|undo (?:it|that|this|the last (?:change|thing|edit))|take that back|go back)", t):
        return Intent("office_undo")
    return None


def _claude(t: str) -> Intent | None:
    """Claude Code projects: list them, a project's status, or a task for one."""
    hit = _claude_task_control(t) or _prompt_request(t)
    if hit:
        return hit
    # a prompt for Claude Code. Without a project named, Jarvis asks which project (and which chat) first.
    m = re.match(r"^(?:ask|tell|get|have) claude(?: code)? (?:in|for|on|with) (?:the |my )?(?P<p>[\w .'-]+?)"
                 r"(?: project)? to (?P<task>.+)$", t)
    if m:
        return Intent("claude_code_task", {"project": m.group("p"), "task": m.group("task")})
    m = re.match(r"^(?:ask|tell|get|have) claude code to (?P<task>.+)$", t) \
        or re.match(r"^(?:give|send|pass) (?:this |the |a |my )?(?:prompt|task|command|request) to claude code"
                    r"(?: in (?:the |my )?(?P<p>[\w .'-]+?)(?: project)?)?[:,]? (?P<task>.+)$", t) \
        or re.match(r"^(?:give|send) claude code (?:this |the |a )?(?:prompt|task|command)[:,]? (?P<task>.+)$", t) \
        or re.match(r"^open claude code and (?:ask it to |tell it to |give it this prompt[:,]? |make it )?(?P<task>.+)$", t) \
        or re.match(r"^claude code[:,]? (?!(?:projects?|status|update|updates)\b)(?P<task>\w+ .+)$", t)
    if m:
        return Intent("claude_code_task", {"project": (m.groupdict().get("p") or "").strip(),
                                           "task": m.group("task").strip()})
    if re.search(r"^(?:what(?:'s| is| are)? )?(?:the )?(?:status|state|update|updates) (?:of|on) (?:all )?my projects"
                 r"|^(?:what are|show|list|tell me(?: about)?|show me)(?: me)?(?: all)? (?:my|the) (?:claude(?: code)? )?projects"
                 r"|^(?:what am i working on|my projects|claude(?: code)? projects|project status|projects status)$"
                 r"|\bmy projects (?:in|on) claude\b|\bprojects in claude(?: code)?\b", t):
        return Intent("claude_projects")
    # any other short question about "my/those projects" ("how many projects am I doing in Claude Code",
    # "name those projects", "recall them, I want the names of the projects") lists them
    if len(t.split()) <= 16 and re.search(r"\bprojects\b", t) and re.search(
            r"\b(?:claude|my|mine|i am|i'm|we are|we're|doing|working|name|names|list|how many|which|what|recall|"
            r"those|these|all|status|tell|show)\b", t):
        return Intent("claude_projects")
    m = re.match(r"^(?:(?:tell me|give me|what(?:'s| is)|show me|let me know|i want)(?: about)? )?(?:the )?"
                 r"(?:latest )?(?:status|state|progress|update|updates) (?:of|on|for) (?:the |my )?(?P<p>.+?)"
                 r"(?: project)?(?: in claude(?: code)?)?$", t) \
        or re.match(r"^how(?:'s| is) (?:the |my )?(?P<p>.+?) (?:project )?(?:going|doing|coming along)$", t) \
        or re.match(r"^what(?:'s| is) (?:happening|going on) (?:in|with) (?:the |my )?(?P<p>.+?)(?: project)?$", t)
    if m:
        return Intent("claude_project_status", {"project": m.group("p")})
    return None


_AI = r"(?:chat ?gpt|gpt|claude|both(?: of them)?|chat ?gpt and claude|claude and chat ?gpt)"
_NOT_RESEARCH = re.compile(r"\b(?:google|the web|online|internet|youtube|spotify|files?|folders?|documents?|pdf|"
                           r"e-?mails?|inbox|my computer|laptop|whatsapp|contacts?|desktop|downloads)\b")
# "... and tell me the summary", "... in a new chat": how to answer, not part of the question
_RESEARCH_EXTRAS = re.compile(
    r"[\s,]*\b(?:and |then )?(?:tell|give|send|read|show) me (?:a |the |its |their )?(?:short |quick |brief |small )?"
    r"(?:summary|summery|summarise|summarize|gist|overview)(?: of (?:it|that|the answers?|them))?\b"
    r"|[\s,]*\b(?:and |then )?summari[sz]e(?: it| that| them| the answers?)?\b"
    r"|[\s,]*\b(?:in|on|with|using|start|open) (?:a |an )?(?:new|fresh|separate) (?:chat|conversation|thread|tab)\b")


def _ai_services(name: str) -> str:
    name = (name or "").replace(" ", "")
    return "chatgpt" if "gpt" in name and "claude" not in name else \
        "claude" if "claude" in name and "gpt" not in name else ""


def _research(t: str) -> Intent | None:
    """Questions to research in new ChatGPT and Claude chats: "research X", "search about X", "ask ChatGPT
    X", "open ChatGPT and research X", "search X on Claude". Naming one assistant asks only that one."""
    if re.search(r"\bclaude code\b", t):
        return None
    t2 = re.sub(r"\s+", " ", _RESEARCH_EXTRAS.sub("", t)).strip()
    # on Google / the web: open the results and read back what they say
    g = re.search(r"\s+(?:on|in|using|with|via|from|through) (?:google|the web|the internet)$|\s+online$", t2)
    m = re.match(r"^(?:do (?:some |a )?(?:quick )?research|research|look into|find out|search|look up|find)"
                 r"(?: about| on| for| into| up)? (?P<q>.+)$", t2[:g.start()]) if g else None
    if m:
        return Intent("web_research", {"query": m.group("q")})
    m = re.match(r"^(?:google research|research on google|research online|use google to research|"
                 r"research (?:it |this )?(?:on|using) google)(?: about| on| for)? (?P<q>.+)$", t2) \
        or (t2 != t and re.match(r"^(?:search google for|google search for|google|search the web for|"
                                 r"search online for) (?P<q>.+)$", t2))  # "search Google for X and tell me the summary"
    if m:
        return Intent("web_research", {"query": m.group("q")})
    svc = ""
    m = re.search(r"\s+(?:on|in|using|with|via|from|through) (?P<svc>" + _AI + r")$", t2)
    if m:
        svc, t2 = m.group("svc"), t2[:m.start()]
    m = re.match(r"^open (?P<svc>chat ?gpt|claude)(?: and| then|,)? (?:ask(?: it)?(?: to)?|research|search|find out|"
                 r"look up|tell me)(?: about| for| on| into)? (?P<q>.+)$", t2) \
        or re.match(r"^ask (?P<svc>" + _AI + r")(?: to (?:research|search|find out|look up)(?: about| for)?| about| for|"
                    r":|,)? (?P<q>.+)$", t2)
    if m:  # "ask Claude to explain recursion" keeps "explain recursion"
        return Intent("ai_research", {"query": re.sub(r"^to ", "", m.group("q")),
                                      "services": _ai_services(m.group("svc"))})
    m = re.match(r"^(?:do (?:some |a )?(?:quick )?research|research|look into|find out|dig into)(?: about| on| into|"
                 r" for| more about)? (?P<q>.+)$", t2)
    if m:
        return Intent("ai_research", {"query": m.group("q"), "services": _ai_services(svc)})
    m = re.match(r"^(?:search|look up|find|google|ask|tell me|explain|summari[sz]e)(?: about| for| up| on| me)? "
                 r"(?P<q>.+)$", t2)
    if m and svc:  # "search X on ChatGPT"
        return Intent("ai_research", {"query": m.group("q"), "services": _ai_services(svc)})
    if svc and len(t2.split()) >= 2 and not _NOT_RESEARCH.search(t2):  # "who was Hitler on ChatGPT"
        return Intent("ai_research", {"query": t2, "services": _ai_services(svc)})
    # plain "search X": research it, unless it names Google, YouTube, files, email...
    m = re.match(r"^(?:search for information (?:on|about)|search about|search for|search|look up) (?P<q>.+)$", t2)
    if m and not _NOT_RESEARCH.search(t2) and not re.search(r"\b(?:" + _FILE_KIND + r")$", t2) \
            and not _EXT.search(t2) and not m.group("q").startswith("my "):  # "search for my CV" is a file
        return Intent("ai_research", {"query": m.group("q"), "services": ""})
    return None


def _liked(t: str) -> Intent | None:
    # no trailing \b on purpose: Whisper writes "play top" as "playtop" surprisingly often
    if re.search(r"\b(?:liked songs?|liked music|liked tracks|my likes|favou?rite songs)\b", t) \
            and re.search(r"\b(?:play|start|put on|open|go|listen|shuffle)", t):
        first = re.search(r"(?:top|first|1st|number one)", t)
        return Intent("play_spotify_liked", {"which": "first" if first else "all"})
    return None


def _play_raw(t: str, default_service: str) -> Intent | None:
    m = re.match(r"^(?:play|put on|watch|show me|find|search for|search) (?P<q>.+?) (?:on|in|from|using|at) youtube$", t) \
        or re.match(r"^(?:search )?youtube (?:for )?(?P<q>.+)$", t) \
        or re.match(r"^(?:play|watch|put on) (?P<q>.+?) videos?$", t) \
        or re.match(r"^(?:play|put on) (?:a |the )?(?:youtube |video )(?:video )?(?:of |for |about )?(?P<q>.+)$", t)
    if m:
        return Intent("play_youtube", {"query": m.group("q")})
    m = re.match(r"^(?:play|put on|start|listen to) (?P<q>.+?) (?:on|in|from|using) spotify$", t) \
        or re.match(r"^spotify (?:play )?(?P<q>.+)$", t) \
        or re.match(r"^(?:play|put on) (?P<q>.+?) (?:song|track)s? on spotify$", t)
    if m:
        return Intent("play_spotify", {"query": m.group("q")})
    m = re.match(r"^(?:play|put on|listen to) (?:me )?(?:some |the |a )?(?P<q>.+)$", t)
    # "listen to me" is conversation, not a song called "me"
    if m and m.group("q") not in ("it", "music", "something", "that", "me", "this", "you", "us", "him", "her",
                                  "them", "what i say", "what i'm saying", "carefully"):
        tool = "play_spotify" if default_service == "spotify" else "play_youtube"
        return Intent(tool, {"query": m.group("q")})
    return None


def _play(t: str, default_service: str) -> Intent | None:
    intent = _play_raw(t, default_service)
    if intent is None:
        return None
    q = intent.args["query"]
    if _VAGUE.match(q) or q in ("random song", "random music", "a random song"):
        if "random" in q:  # an explicit "random song" is a fine request
            return intent
        return Intent("ask_song", {"service": intent.tool})
    intent.args["query"] = _song_target(q)
    return intent


def _open(t: str, resolve_open: Callable[[str, str], Intent] | None) -> Intent | None:
    m = re.match(r"^(?:find|search for|look for|search my (?:laptop|computer|pc) for)(?: me)? (?P<x>.+)$", t)
    if m:
        spec = file_target(m.group("x"))
        if spec["query"]:
            return Intent("open_file", spec)
    m = re.match(r"^(?P<verb>open|launch|start|run|bring up|show me|show|go to|take me to|navigate to|visit|load|"
                 r"fire up|pull up|switch to|get me|open up) (?:up )?(?P<target>.+)$", t)
    if not m:
        return None
    target = re.sub(r"^(?:the|my|a|an|up)\s+", "", m.group("target")).strip()
    verb = m.group("verb")
    if re.fullmatch(r"(?:it|this|that|them|those|these|one|this one|that one|it now|it please)", target):
        # 6 Nov, WhatsApp: "Start it" (the song Spotify couldn't start) opened "Antigravity IDE"
        if verb in ("start", "run"):
            return Intent("play_it")
        return Intent("say", {"text": "Open what? Tell me the app, file, folder or website."})
    # "open messaging tab in linkedin" (17 Nov, looked for a file): a page of a known website
    sm = re.fullmatch(r"(?P<part>.+?)(?: tab| page| section)? (?:in|on|of|at) (?P<site>[\w.]+)", target)
    if sm and not _LOC.search(target):
        try:
            from ..tools.browser import resolve_site

            if resolve_site(sm.group("site")):
                return Intent("open_website", {"site": f"{sm.group('site')} {sm.group('part')}"})
        except Exception:
            pass
    # "open flyer data.rar file from my downloads", "open folder Solvix on desktop", "open the Solvix folder"
    if _LOC.search(target) or _EXT.search(target) or re.match(r"^" + _FOLDERISH + r"s? ", target) \
            or re.search(r"\s" + _FOLDERISH + r"$", target):
        spec = file_target(target)
        if spec["kind"] == "folder" and not spec["where"] and re.fullmatch(_PLACES, spec["query"]):
            return Intent("open_folder", {"name": _place(spec["query"])})  # "open my downloads folder"
        if not spec["query"] and spec["where"]:
            return Intent("open_folder", {"name": spec["where"]})
        if spec["query"]:
            return Intent("open_file", spec)
    fm = re.match(r"^(?P<q>.+?) (?P<kind>" + _FILE_KIND + r")$", target)
    if fm and fm.group("kind") in ("file", "pdf", "document", "doc", "docx", "spreadsheet", "sheet", "presentation",
                                   "deck", "slides", "slide deck", "ppt", "csv", "excel file", "excel sheet",
                                   "word file", "word document", "word doc", "image", "photo", "picture",
                                   "screenshot", "zip", "text file") \
            and not re.match(r"^(?:file|files) explorer$", target):
        kind = _KIND_NORMAL.get(fm.group("kind"), fm.group("kind"))
        return Intent("open_file", {"query": fm.group("q"), "kind": kind})
    if re.search(r"\b(?:website|site|dot com|\.com|\.org|\.net|\.io|\.pk|\.ai)\b", target) or verb in (
            "go to", "take me to", "navigate to", "visit"):
        if not re.search(r"\b(?:folder|directory)\b", target):
            return Intent("open_website", {"site": target})
    if resolve_open:
        return resolve_open(target, verb)
    return Intent("open_any", {"name": target})


_IN_BROWSER = re.compile(r"\s+(?:on|in|using|with|through)\s+(?:the |my )?"
                         r"(google chrome|chrome|microsoft edge|edge|firefox|brave|web browser|browser)$")
_WEB_TOOLS = {"open_website", "web_search", "play_youtube", "web_research"}


# ---------------------------------------------------------------------------- the board and today's list
_BOARD_WORD = r"(?:board|dashboard|status board|daily board|hud|overview|status screen|command (?:center|centre))"
_LIST_WORD = r"(?:to ?do(?:s| list)?|to-do(?:s| list)?|tasks?|task list|list|checklist|board)"
_TODAY = r"(?: for today| today| for the day)?"
BOARD_TOOLS = {"board_show", "board_hide", "briefing", "away_update", "needs_me", "todo_done_all",
               "todo_list", "todo_ahead", "plan_day", "plan_items", "todo_add", "todo_done",
               "todo_undo", "todo_remove", "todo_clear_done", "board_run", "reminder", "reminder_list",
               "focus_start", "focus_stop"}


_LISTISH = (r"(?:to ?do(?:s| list)?|todo(?:s| list)?|planner|board|dashboard|overview board|mission|today's mission|"
             r"checklist|task list|tasks|my list|the list|list|plan|schedule|agenda)")
_ADD_LEAD = re.compile(r"^(?:(?:can|could|will|would|please|pls|kindly|just|also|and|now)\s+)*(?:you\s+)?(?:please\s+)?"
                       r"(?:add|put|note|write|save|jot|schedule|place)(?:\s+down)?(?:\s+(?:it|this|that))?\s+")


def _todo_text(t: str) -> str | None:
    """"can add in to do list to deploy the new version of Polani mono in my planner in jarvis overview board"
    -> "deploy the new version of Polani mono". None if this isn't adding to the list."""
    m = _ADD_LEAD.match(t)
    if not m or not re.search(r"\b" + _LISTISH + r"\b", t[m.end():]):
        return None
    rest = t[m.end():]
    # "in/to/on my to do list (to)" at the front
    rest = re.sub(r"^(?:(?:in|into|to|on|onto|in the|to the|on the)\s+)?(?:my\s+|the\s+|today's\s+|jarvis\s+)*"
                  + _LISTISH + r"(?:\s+(?:for\s+)?(?:today|tomorrow))?(?:\s+(?:to|that|for|about))?\s+", "", rest)
    # "... in my planner in jarvis overview board" at the end (as many as there are)
    for _ in range(3):
        rest = re.sub(r"\s+(?:in|into|to|on|onto|of)\s+(?:my\s+|the\s+|today's\s+|jarvis\s+|overview\s+)*"
                      + _LISTISH + r"(?:\s+(?:for\s+)?today)?$", "", rest)
    rest = rest.strip(" ,.")
    return rest if len(rest) >= 3 and not re.fullmatch(_LISTISH, rest) else None


_DONE_ALL = re.compile(
    r"^(?:(?:ok|okay|so|jarvis|yes|well)\s+)*(?:"
    r"(?:i(?:'ve|ve| have)?)\s+(?:already\s+|just\s+|finally\s+)?(?:done|finished|completed|did)\s+"
    r"(?:all|everything|them all|these all|those all|all of them|all of these|all of those|all my|all the|all of my)"
    r"|(?:mark|tick|check|cross)(?: off)?\s+(?:all|everything|them all|these|those|all of them|all my|my|the|all the)"
    r"(?:\s+(?:of\s+)?(?:my\s+)?(?:yesterday's\s+|today's\s+)?(?:tasks?|to ?dos?|items?|things|list))?"
    r"(?:\s+(?:as\s+)?(?:done|complete|completed|finished|off))?$"
    r"|(?:all|everything|all my tasks|all of them|these|those)\s+(?:is|are)\s+(?:done|finished|complete|completed)$)")


def _board(t: str) -> Intent | None:
    t = re.sub(r"\bto-do\b", "to do", t)
    t = re.sub(r"\btodays\b", "today's", t)
    # "I've done all my yesterday's tasks", "mark my tasks done", "I've done these all" (16 Nov: these became one
    # fuzzy match, or the chat model, instead of ticking everything off)
    if _DONE_ALL.match(t) and len(t.split()) <= 16:
        return Intent("todo_done_all", {"scope": "yesterday" if "yesterday" in t else "all"})
    # "does anything need me?", "is there my need", "what needs my attention"
    need = len(t.split()) <= 22 and re.search(
        r"\b(?:(?:anything|something|what)\s+(?:that\s+)?(?:needs?|requires?)\s+(?:me|my\b)|is there my need|"
        r"(?:do|does|is there anything|is anything)\s+(?:you\s+)?(?:need|needs|requiring|that needs)\s+(?:me|my)|"
        r"what do you need (?:from )?me|anything (?:for me|i need to (?:do|handle|look at|check))|"
        r"need my (?:attention|input|approval)|what(?:'s| is) waiting (?:for|on) me)\b", t)
    # "what did I miss?", "update from my absence", "catch me up", "give me an update of when I was away"
    away = len(t.split()) <= 22 and re.search(
        r"\b(?:what did i miss|what(?:'s| has)? happened (?:while|when|since) i (?:was|were|went|left)|"
        r"catch me up|(?:in|from|during|about|of|for|on) my (?:absence|impresence|time away)|"
        r"(?:while|when) i (?:was|were) (?:away|gone|out|not here|sleeping|offline)|since i (?:left|was away)|"
        r"i (?:wasn'?t|was not|was not|wasnt) (?:there|here|around|home|at my (?:desk|laptop))|"
        r"i'?m back|i am back)\b", t)
    if away:  # "...when I was away, and tell me if anything needs me": both, in one answer (16 Nov, on WhatsApp)
        return Intent("away_update", {"needs": bool(need)})
    # "I'm going on vacation, can you handle everything?": what needs you before you go, and what Jarvis will do
    # (16 Nov: the chat model promised "everything will be as you left it")
    leaving = len(t.split()) <= 22 and re.search(
        r"\b(?:can|could|will) you (?:handle|take care of|manage|look after) (?:everything|it all|things|all of it)|"
        r"(?:i'?m|i am) (?:going|off|leaving) (?:on (?:a )?(?:vacations?|holidays?|leave|a trip)|away|out for)\b", t)
    if leaving:
        return Intent("needs_me", {"leaving": True})
    if need and len(t.split()) <= 14:
        return Intent("needs_me")
    # "give me the morning update", "what's today's update of my emails, Claude Code and to-dos"
    if len(t.split()) <= 18 and (re.search(r"\b(?:morning|daily|today's|day's) (?:update|updates|briefing|brief|"
                                           r"report|summary|rundown)\b", t)
                                 or re.search(r"\b(?:give|send|tell) me (?:an? |the |my )?(?:quick )?(?:update|updates|"
                                              r"rundown|summary) (?:about|on|of|for) (?:all )?(?:my |the )?(?:emails?|"
                                              r"inbox|claude code|to ?do|tasks|day|everything)\b", t)
                                 or re.fullmatch(r"(?:(?:give|send|tell)(?: me)? )?(?:an? |the |my )?(?:update|updates|"
                                                 r"rundown|quick update)(?: please| now| on everything)?|update me|"
                                                 r"what(?:'s| is) the (?:update|latest|news)(?: today)?", t)):
        return Intent("briefing")
    # reminders: "remind me at 5 to call Ali", "remind me to stretch in 20 minutes"
    if re.fullmatch(r"(?:what are|show(?: me)?|list|tell me|read)(?: all)?(?: of)? my reminders(?: for today| today)?|"
                    r"(?:any|my) reminders(?: today)?|do i have (?:any )?reminders(?: today| set)?", t):
        return Intent("reminder_list")
    if re.match(r"^(?:set (?:a |an )?reminder|remind me|add (?:a )?reminder)\b", t):
        return Intent("reminder", {"text": re.sub(r"^add (?:a )?reminder", "reminder", t)})
    # focus sessions
    if re.fullmatch(r"(?:stop|end|cancel|turn off|disable|exit|finish) (?:the |my )?(?:focus|pomodoro|deep work)"
                    r"(?: mode| session| timer)?", t):
        return Intent("focus_stop")
    if re.fullmatch(r"(?:(?:start|begin|turn on|enable|let's (?:do|start)|lets (?:do|start)|i want|i need|give me|set)"
                    r" )?(?:a |an |the |my )?(?:focus|pomodoro|deep work)(?: mode| session| timer| time| block)?"
                    r"(?: (?:for|of) .+)?", t) or re.fullmatch(r"(?:i need to|let me|time to) focus(?: for .+)?", t):
        return Intent("focus_start", {"text": t})
    # the board itself
    if re.fullmatch(r"(?:close|hide|dismiss|remove|minimi[sz]e|clear|exit|put away) (?:the |my |this |that )?"
                    r"(?:" + _BOARD_WORD + r"|status|briefing|status report|to ?do list|to ?dos)", t):
        return Intent("board_hide")
    if re.fullmatch(r"(?:give me |start |do )?(?:my |the |a )?(?:morning|daily) (?:briefing|brief|report|update)|"
                    r"brief me(?: on (?:my |the )?day)?|(?:give me )?(?:a |my |the )?briefing|good morning(?: jarvis)?"
                    r"(?: what's (?:the plan|up)(?: today)?)?", t):
        return Intent("briefing")
    if re.fullmatch(r"(?:(?:show|open|bring up|display|pull up|launch|give|put up|load)(?: me)? (?:up )?(?:the |my )?"
                    + _BOARD_WORD + r"(?: up)?|" + _BOARD_WORD +
                    r"|(?:what(?:'s| is) )?my (?:status|daily status|status for today|day)|"
                    r"(?:give|show)(?: me)? (?:my |the )?(?:status|daily status|status report|summary of (?:my |the )?day)"
                    r"|status report|(?:what(?:'s| is) )?(?:the )?(?:status|update) (?:for |of )?today|"
                    r"what(?:'s| is) on my (?:plate|agenda)(?: today)?|how(?:'s| is) my day(?: looking)?(?: today)?|"
                    r"(?:give me|show me) (?:an |the )?overview|where do (?:i|we) stand(?: today)?)", t) \
            or re.fullmatch(r"(?:show|open|bring up|display|pull up|put up)(?: me)?(?: it| that| this| them)?"
                            r"(?: (?:in|on|at))? (?:the |my )?(?:jarvis )?(?:overview )?(?:board|dashboard|planner|"
                            r"overview|command (?:center|centre))(?: now)?", t):
        return Intent("board_show", {"view": "all"})
    # any way of closing it, however it was heard: "get with closed board" (17 Nov) used to open it again
    if len(t.split()) <= 8 and re.search(r"\b(?:board|dashboard|overview|hud)\b", t) \
            and re.search(r"\b(?:close|closed|closes|closing|hide|hidden|dismiss|minimi[sz]e|put away|go away|"
                          r"get rid of|take (?:it |the board )?(?:down|off)|remove)\b", t) \
            and not re.search(r"\b(?:add|put|write|note|mark|tick)\b(?! away)", t):
        return Intent("board_hide")
    # any other way of asking for it: "give me the overall overview on the board", "opened the board" (Whisper's
    # past tense of "open"), "overview of my emails and Claude Code projects" (15 Nov: those opened only the
    # projects, or went to the chat model, which said it couldn't open a board)
    if len(t.split()) <= 18 and re.search(r"\b(?:board|dashboard|overview|command (?:center|centre)|hud)\b", t) \
            and re.search(r"\b(?:show|showing|open|opened|opens|give|gave|bring|display|pull|put up|see|view|load|"
                          r"launch|start|get|want|need|overall)\b", t) \
            and not re.match(r"^(?:add|put|write|note|remove|delete|drop|mark|tick|cross|check off|close|hide)\b", t):
        return Intent("board_show", {"view": "all"})
    # what's planned for tomorrow / Monday
    m = re.fullmatch(r"(?:(?:and|so|ok|okay)\s+)?(?:(?:what(?:'s| is| are)|tell me|show me|read|give me|read out)(?: me)? )?"
                     r"(?:my |the )?(?:tasks?|to ?dos?|to ?do list|list|plans?|plan|schedule|agenda)"
                     r"(?: for| on)? (?P<d>tomorrow|the day after tomorrow|monday|tuesday|wednesday|thursday|friday|"
                     r"saturday|sunday|this week|the week)|"
                     r"what(?:'s| is| do i have)(?: planned| on)?(?: for)? (?P<d2>tomorrow|monday|tuesday|wednesday|"
                     r"thursday|friday|saturday|sunday|this week)", t)
    if m:
        return Intent("todo_ahead", {"day": (m.group("d") or m.group("d2") or "").replace("the ", "")})
    if re.fullmatch(r"(?:(?:show|open|read|tell|give|bring up|display|read out)(?: me)? (?:my |the |today's )?"
                    r"(?:to ?dos?|to ?do list|tasks|task list|list|checklist)" + _TODAY +
                    r"|what(?:'s| is) (?:on )?(?:my |the )?(?:to ?do )?list" + _TODAY +
                    r"|what do i (?:have|need|still need|still have) to do" + _TODAY +
                    r"|what(?:'s| is) (?:still )?(?:left|pending|remaining)(?: to do)?(?: for today| today| on my list)?"
                    r"|(?:my )?to ?do(?:s| list)" + _TODAY + r"|what are my tasks" + _TODAY +
                    r"|what(?:'s| is) (?:on )?(?:the |my )?agenda" + _TODAY + r"|how many (?:things|tasks) are left"
                    r"|(?:(?:tell|give|read|show)(?: me)? )?(?:my |the )?(?:today's |todays )?(?:tasks?|to ?dos?)"
                    r"(?: for today| today| for the day| list)?|what(?:'s| is| are) my (?:today's )?(?:tasks?|to ?dos?)"
                    r"(?: for today| today)?|what(?:'s| is) (?:on )?today's mission)", t):
        return Intent("todo_list")
    m = re.match(r"^(?:(?:today|tomorrow) i(?:'ll| will| need to| have to| want to| got to| gotta| should| must| am going to|'m going to)|"
                 r"for (?:today|tomorrow) i (?:need|have|want)(?: to)?|my (?:plan|to ?dos?|to ?do list|tasks?)(?: for today| today| for tomorrow| tomorrow)? "
                 r"(?:is|are|will be)|today's plan is|the plan (?:for today )?is|plan for today(?: is)?|"
                 r"here(?:'s| is) (?:my|the) (?:plan|list)(?: for today)?|add (?:these|this|the following)(?: things)? "
                 r"to (?:my |the )?(?:to ?do )?list|things (?:i need )?to do today(?: are)?)[\s:,-]+(?P<x>.+)$", t)
    if m:
        tomorrow = re.match(r"^(?:for )?tomorrow|^my (?:plan|to ?dos?|to ?do list|tasks?) (?:for )?tomorrow", t)
        return Intent("plan_items", {"text": ("tomorrow " if tomorrow else "") + m.group("x")})
    if re.fullmatch(r"(?:let's |lets |help me |can you help me )?plan (?:my |the |out my |out the )?(?:day|today)|"
                    r"plan today|(?:make|create|build|set up) (?:my |a |today's |the )?(?:to ?do list|plan|list)"
                    r"(?: for today)?|start my day|let's start the day|lets start the day|plan my to ?dos?", t):
        return Intent("plan_day")
    m = re.match(r"^(?:add|put|write|note|jot)(?: down)? (?P<x>.+?) (?:to|on|in|into|onto) (?:my |the |today's )?"
                 + _LIST_WORD + _TODAY + r"$", t) or \
        re.match(r"^(?:add (?:a |an )?(?:task|to ?do|item)|new (?:task|to ?do)|to ?do)(?: to (?:my |the )?list)?"
                 r"[\s:,-]+(?P<x>.+)$", t)
    if m:
        return Intent("todo_add", {"text": m.group("x")})
    loose = _todo_text(t)  # any other way of saying it: "can add in to do list to deploy X in my planner"
    if loose:
        return Intent("todo_add", {"text": loose})
    m = re.match(r"^(?:remove|delete|drop|scratch|take) (?P<x>.+?) (?:from|off|out of) (?:my |the |today's )?"
                 + _LIST_WORD + r"$", t)
    if m:
        return Intent("todo_remove", {"text": m.group("x")})
    if re.fullmatch(r"(?:clear|remove|delete|hide) (?:all )?(?:the )?(?:completed|done|finished|ticked) "
                    r"(?:tasks|items|ones|to ?dos|things)(?: from (?:my |the )?list)?", t):
        return Intent("todo_clear_done")
    m = re.match(r"^(?:untick|uncheck|unmark|reopen) (?P<x>.+?)(?: (?:on|from) (?:my |the )?" + _LIST_WORD + ")?$", t) \
        or re.match(r"^(?P<x>.+?) (?:isn't|is not|wasn't|was not|hasn't been) (?:done|finished|complete|completed)"
                    r"(?: yet)?$", t)
    if m and not re.fullmatch(r"(?:it|that|this|the last (?:change|thing|edit))", m.group("x")):
        return Intent("todo_undo", {"text": m.group("x")})
    m = (re.match(r"^mark (?P<x>.+?) (?:as )?(?:done|complete|completed|finished)$", t)
         or re.match(r"^(?:tick|check|cross|strike)(?: off)? (?P<x>.+?)(?: off)?(?: (?:on|from) (?:my |the )?"
                     + _LIST_WORD + r")?$", t) if re.match(r"^(?:mark|tick|cross|strike|check off)\b", t) else None) \
        or re.match(r"^(?:i(?:'ve| have)? (?:just |already |finally )?(?:done|finished|completed)|(?:just |already )?"
                    r"(?:done|finished) with|done with|finished with) (?P<x>.+)$", t) \
        or re.match(r"^(?P<x>(?!is |are |it |that |this |everything |all )\S.*?) (?:is|are|has been|have been) "
                    r"(?:done|finished|complete|completed|sorted)(?: now| already)?$", t)
    if m:
        return Intent("todo_done", {"text": m.group("x")})
    if re.fullmatch(r"(?:(?:ok |okay |yes |alright )?(?:start|begin|do|go ahead with|get on with|work on|handle|"
                    r"take care of|run) (?:on )?(?:your|the jarvis|jarvis's|jarvis|those|these|the|my) "
                    r"(?:tasks|items|jobs|things|part|side|ones|to ?dos|work)(?: now| please)?|start on (?:those|them|it)|"
                    r"do (?:those|them)(?: now| for me)?|you can start(?: now)?|start working)", t):
        return Intent("board_run")
    return None


def parse(text: str, default_service: str = "youtube",
          resolve_open: Callable[[str, str], Intent] | None = None) -> Intent | None:
    """Like _parse, plus "... on/in Chrome": the browser becomes an argument instead of part of the name."""
    t = normalize(text)
    m = _IN_BROWSER.search(t)
    if not m or not t[:m.start()].strip():
        return _parse(text, default_service, resolve_open)
    browser = "" if m.group(1) in ("browser", "web browser") else m.group(1)
    intent = _parse(t[:m.start()], default_service, resolve_open)
    if intent is None:
        return None
    if intent.tool in ("open_app", "open_any", "open_file"):  # "open whatsapp on chrome" means the website
        name = intent.args.get("name") or intent.args.get("query", "")
        intent = Intent("open_website", {"site": name})
    if intent.tool == "ai_research":  # "search for X in Edge": a browser named means a web search
        intent = Intent("web_search", {"query": intent.args["query"]})
    if intent.tool in _WEB_TOOLS:
        intent.args["browser"] = browser
    return intent


def _parse(text: str, default_service: str = "youtube",
           resolve_open: Callable[[str, str], Intent] | None = None) -> Intent | None:
    t = normalize(text)
    if not t:
        return None
    if STOP.match(t) or _BYE.match(t):
        return Intent("stop")
    if _ACK.match(t):
        return Intent("ack")
    if _HOW_ARE_YOU.match(t):
        return Intent("smalltalk", {"kind": "how"})
    if _YOUR_NAME.match(t):
        return Intent("smalltalk", {"kind": "name"})
    if _PLAY_IT.match(t):  # "start it", "play it", "press play": the song just asked for, or resume
        return Intent("play_it")
    if t.startswith("listen to "):
        from rapidfuzz import fuzz

        if fuzz.ratio(t, "listen to me please") >= 85:  # heard "listen to my plays" (5 Nov): not a song request
            return Intent("ack")
    if re.match(r"^(?:what (?:all |else )?can you do(?: for me)?|what (?:all |else )?can you help (?:me )?with|help|help me|"
                r"what do you do|what are you capable of|how can you help(?: me)?|what are your (?:skills|commands|"
                r"features|capabilities|abilities|powers)|(?:list|show|tell me)(?: me)? (?:your |all )?(?:of )?(?:your )?"
                r"(?:features|commands|skills|capabilities|abilities)|what can i (?:ask|say|tell)(?: you)?|"
                r"what are you able to do|what do you know how to do)$", t) or _asks_capabilities(t):
        return Intent("help")
    if re.search(r"^(?:what(?:'s| is) the time|what time is it|tell me the time|time please|current time|"
                 r"what time(?:'s| is) it(?: now)?|time now|the time)$", t):
        return Intent("tell_time", {"what": "time"})
    if re.search(r"^(?:what(?:'s| is) (?:the |today's )?date(?: today)?|what day is (?:it|today)|today's date|"
                 r"what(?:'s| is) today|which day is (?:it|today)|what is the day today|date today)$", t):
        return Intent("tell_time", {"what": "date"})
    if re.match(r"^lock (?:the |my |this )?(?:screen|computer|laptop|pc|workstation|system)$", t) or \
            re.match(r"^press (?:the )?(?:windows|win)(?: key)?(?: and| plus)? l\b", t):
        return Intent("lock_screen")
    if _sleep(t):
        return Intent("sleep_pc")
    from .calc import evaluate

    if evaluate(_WAKE.sub("", text.lower().strip())) is not None:
        return Intent("calculate", {"expression": _WAKE.sub("", text.lower().strip())})
    for f in (_volume, _media):
        hit = f(t)
        if hit:
            return hit
    if _SEARCH_LAST.match(t):
        return Intent("search_last")
    hit = _board(t)  # first: "remind me to email Sara" is a reminder, not an email
    if hit:
        return hit
    hit = (_office(t) or _whatsapp(t) or _claude(t) or _email(t) or _liked(t) or _play(t, default_service)
           or _find_file(t) or _weather(t) or _research(t))
    if hit:
        return hit
    m = re.match(r"^(?:search google for|search the web for|google search for|search online for|look online for|"
                 r"web search for|search google|search for|web search|look up|google|search) (?P<q>.+?)"
                 r"(?: on google| on the web| online| on the internet)?$", t)
    if m and not re.search(r"\b(?:youtube|spotify)$", t) and not re.search(r"\b(?:" + _FILE_KIND + r")$", t) \
            and not _EXT.search(t) and not _LOC.search(t):
        return Intent("web_search", {"query": m.group("q")})
    m = re.match(r"^(?:close|quit|exit|kill|shut down|shut) (?:the |my )?(?P<app>.+?)(?: app| application| window)?$", t)
    if m and m.group("app") not in ("it", "this", "that", "everything", "all"):
        return Intent("close_app", {"name": m.group("app")})
    hit = _open(t, resolve_open)
    if hit is None:
        # "No Jarvis, open ChatGPT app", "actually, play Dilruba": a correction followed by the real command
        m = _CORRECTION.match(t)
        if m:
            return _parse(m.group("rest"), default_service, resolve_open)
    return hit


_CORRECTION = re.compile(r"^(?:no|nope|nah|wait|actually|sorry|i said|i mean|no i said|not that|no no)[\s,]+"
                         r"(?:jarvis[\s,]+)?(?:i said[\s,]+)?(?P<rest>\w.+)$")
# "yes, search it", "google it", "look it up": search the question Jarvis just couldn't answer
_SEARCH_LAST = re.compile(r"^(?:(?:yes|yeah|yep|ok|okay|sure|please|then|go ahead and|go ahead)\s+)*"
                          r"(?:search|google|research|look up|find)(?: (?:it|that|this|for it|for that))?(?: up)?"
                          r"(?: (?:on|in|using) (?:google|the web|the internet)| online)?$"
                          r"|^(?:yes |ok |okay |sure )?look (?:it|that) up(?: online| on google)?$")


def _weather(t: str) -> Intent | None:
    """"what's the weather", "today's weather in Lahore", "will it rain tomorrow", "temperature in Dubai"."""
    if len(t.split()) > 14 or not re.search(r"\b(?:weather|temperature|forecast|rain|raining|rainy|humid|humidity|"
                                            r"degrees|sunny|cloudy|windy|hot|cold|warm)\b", t):
        return None
    if re.match(r"^(?:search|google|look up|research|play|open)\b", t):  # "google weather in Lahore": Google it
        return None
    if not re.search(r"\b(?:weather|temperature|forecast|will it|is it|going to|gonna|how hot|how cold|how warm|"
                     r"degrees|humidity)\b", t):
        return None
    when = "tomorrow" if re.search(r"\btomorrow\b", t) else "today"
    city = ""
    m = re.search(r"\b(?:in|at|for|of) (?!the morning|the evening|the afternoon|the night|today|tomorrow|"
                  r"the weekend|this week|celsius|fahrenheit)(?P<city>[a-z][a-z .'-]{1,40}?)"
                  r"(?: (?:today|tomorrow|right now|now|this week|this evening|tonight|currently))?$", t)
    if m:
        city = re.sub(r"^(?:the city of|city of)\s+", "", m.group("city")).strip()
    return Intent("weather", {"city": city, "when": when})
