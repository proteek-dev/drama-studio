"""Understands spoken commands: "open episode two", "add a line for Rin", "make the voice an old man", "render this shot".

Only looks at the words, the plan and the screen that is open. It changes nothing itself: the answer is a list of steps for the page to carry out,
the same ones its buttons do. What isn't a command may be a description of a shot, and those go to the reader model (reader.ask_told).
"""
import difflib
import re

import choices

LENGTHS = [22, 39, 56, 73, 90, 107, 124]  # the frames a shot can be planned with, at 24 a second
NUMBERS = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
NUMBERS |= {w: n for n, w in enumerate("first second third fourth fifth sixth seventh eighth ninth tenth".split(), 1)} | {"to": 2, "too": 2, "for": 4, "won": 1, "half": 0.5}
NUM = r"(\d+(?:\.\d+)?|" + "|".join(sorted(NUMBERS, key=len, reverse=True)) + r")"
PLACES = [(r"(?:the )?(?:rendering|home|start|main|queue|first)(?: screen| page)?|(?:the )?queue|studio", "#studio", "Rendering"), (r"(?:the |my |all )?voices?(?: screen| page| list)?", "#voices", "Voices"), (r"(?:the )?(?:about|help|guide|instructions)(?: screen| page)?", "#about", "About")]
POLITE = r"^(?:(?:hey|hi|ok|okay|please|now|and|so|then|um+|uh+|well|just|alright|all right|drama studio|can you|could you|would you|will you|i want you to|i want to|i'd like you to|i'd like to|i would like to|let's|let us|go ahead and|help me)\b[\s,.]*)+"
SHAPES = [(r"9 ?(?:by|to|:|x|/) ?16|phone|vertical|portrait", "9:16"), (r"3 ?(?:by|to|:|x|/) ?4|tall", "3:4"), (r"1 ?(?:by|to|:|x|/) ?1|square", "1:1"), (r"4 ?(?:by|to|:|x|/) ?3|wide", "4:3"), (r"16 ?(?:by|to|:|x|/) ?9|wide ?screen|landscape|cinema", "16:9")]
SPEAK = {"say": "", "says": "", "shout": "shouting", "shouts": "shouting", "yell": "shouting", "yells": "shouting", "scream": "screaming", "screams": "screaming", "whisper": "whispering", "whispers": "whispering", "cry": "crying", "cries": "crying", "mumble": "mumbling", "mumbles": "mumbling",
         "sing": "singing", "sings": "singing", "beg": "begging", "begs": "begging", "ask": "", "asks": "", "answer": "", "answers": "", "reply": "", "replies": ""}
SPEECH = rf"(?:add|create|new|make|write|have|let)\b.*\b(?:line|{'|'.join(SPEAK)})\b|[\w'’ ]{{2,30}}? (?:{'|'.join(SPEAK)})\b|(?:write|type|dictate|what happens|description)\b"  # the rest is somebody's words
EXAMPLES = {  # what can be said on each screen
    "studio": ["Open Voices", "Add a title called Night Post", "Pause the queue", "Stop rendering"],
    "about": ["Open Voices", "Go to the rendering screen", "Create the demo"],
    "title": ["Add an episode called The Storm", "Open episode 1", "Add a character named Rin with short red hair", "Use full colour", "Play it"],
    "episode": ["Add a shot", "Open shot 2", "Render all shots", "Play this episode", "Rin runs across the roof, then Kai turns round in the rain"],
    "shot": ["Camera: slow push in on her face", "Make it 5 seconds long", "Add a line for Rin: Wait for me!", "Make the line angry", "Render this shot", "Next shot"],
    "characters": ["Add a character named Rin with short red hair", "Give Rin the voice of Baba", "Open Voices"],
    "voices": ["Make a voice of an old man, a villain, raspy", "Make Baba sound younger and shy", "Play Baba"],
}


class Plan:
    """The plan as the page shows it. items: [{"id", "kind", "parent", "pos", "data"}]"""

    def __init__(self, items):
        self.all = {i["id"]: i for i in items}

    def get(self, id):
        return self.all.get(id)

    def list(self, kind, parent=None):
        return sorted((i for i in self.all.values() if i["kind"] == kind and (parent is None or i["parent"] == parent)), key=lambda i: i["pos"])

    def up(self, it, kind):
        """The episode or title something is in."""
        while it and it["kind"] != kind:
            it = self.get(it["parent"])
        return it

    def label(self, it):
        name = (it["data"].get("name") or "").strip()
        if it["kind"] in ("shot", "line", "episode"):
            n = [x["id"] for x in self.list(it["kind"], it["parent"])].index(it["id"]) + 1
            return f"{it['kind']} {n}" + (f", {name}" if name else "")
        return name or f"the {it['kind']}"


def plain(t):
    return re.sub(r"[\W_]+", " ", t or "").strip().lower()


def number(t):
    t = str(t).lower()
    return NUMBERS[t] if t in NUMBERS else float(t) if "." in t else int(t)


def tidy(t):
    """The words without the polite parts around them, and without the full stop Whisper puts at the end."""
    t = re.sub(r"\s+", " ", t).strip()
    if re.match(r"(?:(?:hey|okay|ok|please)\W+)?(?:can|could|would|will) you\b", t, re.I):
        t = t.rstrip("?")
    t = re.sub(POLITE, "", t, flags=re.I)
    if not re.match(SPEECH, t, re.I):  # there, "for me" can be what is said
        t = re.sub(r"[\s,]+(?:please|for me|thanks|thank you)[.!?]*$", "", t, flags=re.I)
    return t.strip().rstrip(".").strip() if not t.endswith("..") else t.strip()


def nice(t):
    """What was dictated for a field: a capital first, no full stop left over."""
    t = t.strip().strip(",:;").strip().strip('"“”').strip()
    return t[:1].upper() + t[1:]


def sentence(t):
    """The words of a voice line: they keep their ending, and get one if there is none."""
    t = t.strip().strip(",:;").strip().strip('"“”').strip()
    return t[:1].upper() + t[1:] + ("" if not t or t[-1] in ".!?…。！？" else ".")


class Understand:
    def __init__(self, said, here, items):
        self.plan, self.view = Plan(items), here.get("view") or "studio"
        self.it = self.plan.get(here.get("id"))
        titles = self.plan.list("title")
        self.title = self.plan.up(self.it, "title") or (titles[0] if len(titles) == 1 else None)
        self.episode, self.shot = self.plan.up(self.it, "episode"), self.plan.up(self.it, "shot")
        self.line = self.plan.get(here.get("line"))  # the voice line or voice that was touched last
        self.voice = self.plan.get(here.get("voice"))
        self.said, self.part = said, False  # part: looking at one of several commands

    # ---- finding what is meant ----------------------------------------------------------
    def find(self, name, kinds, among=None):
        """The item someone calls by name. Names are easily misheard, so a close one counts."""
        bare = lambda t: re.sub(r"^(?:the|a|an|my) (?=.)", "", plain(t))
        want, best = bare(name), (0, None)
        if not want:
            return None
        for i in among if among is not None else [i for k in kinds for i in self.plan.list(k)]:
            have = bare(i["data"].get("name"))
            if not have:
                continue
            first = have.split()[0]
            score = 1 if want == have else 0.95 if len(want) > 2 and (want == first or have.startswith(want + " ")) else difflib.SequenceMatcher(None, want, have).ratio()
            score = max(score, difflib.SequenceMatcher(None, want, first).ratio() - 0.05 if len(first) > 2 and " " not in want else 0)
            near = self.title and self.plan.up(i, "title") is self.title
            if score + 0.01 * bool(near) > best[0] + 0.001:
                best = (score + 0.01 * bool(near), i)
        return best[1] if best[0] >= 0.74 else None

    def who(self, name):
        return self.find(name, (), self.plan.list("character", self.title["id"]) if self.title else [])

    def nth(self, kind, parent, words):
        """Shot 3, the second shot, the last line."""
        rows = self.plan.list(kind, parent) if parent else []
        words = words.lower().strip()
        if words in ("last", "final", "latest"):
            return rows[-1] if rows else None
        n = number(words) if re.fullmatch(NUM, words) else None
        if n is None:
            return None
        if not 1 <= n <= len(rows):
            raise Lost(f"There is no {kind} {n:g} here.")
        return rows[int(n) - 1]

    def target(self, words):
        """Which title, episode, shot, line, character or voice the words name."""
        w = re.sub(r"^(?:the|my|our)\s+", "", words.strip(), flags=re.I).strip(" .")
        if m := re.fullmatch(rf"(?:shot|scene)(?: number)? {NUM}(?: (?:of|in|from) (?:episode )?(.+))?", w, re.I):
            ep = self.target("episode " + m[2]) or self.target(m[2]) if m[2] else self.episode
            return self.nth("shot", (ep or {}).get("id"), m[1])
        if m := re.fullmatch(rf"{NUM} (shot|episode|(?:voice )?line)|(last|final|latest) (shot|episode|(?:voice )?line)", w, re.I):
            kind = (m[2] or m[4]).split()[-1].lower()
            return self.nth(kind, {"shot": self.episode, "episode": self.title, "line": self.shot}[kind] and {"shot": self.episode, "episode": self.title, "line": self.shot}[kind]["id"], m[1] or m[3])
        if m := re.fullmatch(rf"(?:episode|chapter|part)(?: number)? {NUM}", w, re.I):
            return self.nth("episode", (self.title or {}).get("id"), m[1])
        if m := re.fullmatch(rf"(?:voice )?line(?: number)? {NUM}", w, re.I):
            return self.nth("line", (self.shot or {}).get("id"), m[1])
        if m := re.fullmatch(r"(?:this|current|whole|entire|the)?\s*(shot|scene|take|clip|episode|title|drama|series|story|line)", w, re.I):
            kind = {"scene": "shot", "take": "shot", "clip": "shot", "drama": "title", "series": "title", "story": "title"}.get(m[1].lower(), m[1].lower())
            return {"shot": self.shot, "episode": self.episode, "title": self.title, "line": self.last_line()}[kind]
        kind = re.match(r"(title|drama|episode|shot|scene|character|voice)(?: (?:called|named|of))? (.+)", w, re.I)
        if kind:
            k = {"drama": "title", "scene": "shot"}.get(kind[1].lower(), kind[1].lower())
            return self.find(kind[2], (k,))
        return self.find(re.sub(r" (?:title|episode|shot|character|voice)$", "", w, flags=re.I), ("title", "episode", "character", "voice", "shot"))

    def last_line(self):
        rows = self.plan.list("line", self.shot["id"]) if self.shot else []
        return self.line if self.line and self.line in rows else rows[-1] if rows else None

    def lines_of(self, words):
        """The lines meant by "line 2", "the last line", "all lines", "Rin's line" or "it"."""
        rows = self.plan.list("line", self.shot["id"]) if self.shot else []
        w = re.sub(r"^(?:the|this|that)\s+", "", words.strip().lower())
        if re.fullmatch(r"(?:all|every|both|each)(?: of)?(?: the)?(?: voice)?(?: lines?)?|(?:voice )?lines", w):
            return rows
        if re.fullmatch(r"it|line|voice line|mood|mood of (?:it|the line)|", w):
            return [x for x in [self.last_line()] if x]
        if m := re.fullmatch(r"(.+?)(?:'s|s'|’s)? (?:voice )?lines?", w):
            if (c := self.who(m[1])) and not re.fullmatch(NUM + "|last|final|latest", m[1]):
                return [x for x in rows if x["data"].get("character") == c["id"]]
        it = self.target(w)
        if it and it["kind"] == "character":
            return [x for x in rows if x["data"].get("character") == it["id"]][-1:]
        return [it] if it and it["kind"] == "line" else []

    # ---- the commands -----------------------------------------------------------------------
    def one(self, t):
        """The steps for one command, or None if it isn't one. Every step has "say": what was done, for the person who spoke."""
        for name in ("about_app", "moving", "playing", "rendering", "speaking", "adding", "voicing", "removing", "naming", "shot_fields", "title_fields"):
            if steps := getattr(self, name)(t):
                return steps
        return None

    def about_app(self, t):
        if re.fullmatch(r"(?:what can i say|what can i do|commands?|show(?: me)?(?: the| all)? commands?|help)\??", t, re.I):
            return [{"do": "help", "say": ""}]
        if re.fullmatch(r"undo(?: that| it| the last (?:thing|change|step))?|bring (?:it|that) back|take (?:it|that) back", t, re.I):
            return [{"do": "undo", "say": ""}]
        if re.fullmatch(r"(?:stop listening|never ?mind|cancel|forget it|nothing|close(?: this)?)", t, re.I):
            return [{"do": "close", "say": ""}]
        if m := re.fullmatch(r"scroll (up|down|to the (?:top|bottom|end|start))|(page) (up|down)", t, re.I):
            way = (m[1] or m[3]).lower()
            return [{"do": "scroll", "way": "top" if re.search("top|start", way) else "bottom" if re.search("bottom|end", way) else way, "say": ""}]
        if re.fullmatch(r"(?:create|make|add|show me|try)(?: the| a)? demo", t, re.I):
            return [{"do": "demo", "say": "Making the demo."}]
        if m := re.fullmatch(r"(?:write|type|dictate|enter)[:,]? (.+)", t, re.I | re.S):
            return [{"do": "type", "text": nice(m[1]), "say": f"Wrote “{nice(m[1])}”."}]

    def moving(self, t):
        if m := re.fullmatch(r"(?:(?:go|move|switch|skip|jump) to |open |show(?: me)? |play )?(?:the )?(next|previous|prior)(?: one| (shot|episode|scene))?", t, re.I):
            kind = "episode" if (m[2] or "").lower() == "episode" else "shot" if self.shot else "episode"
            now = self.episode if kind == "episode" else self.shot
            if not now:
                raise Lost("Open a shot or an episode first.")
            rows = [x["id"] for x in self.plan.list(kind, now["parent"])]
            k = rows.index(now["id"]) + (1 if m[1].lower() == "next" else -1)
            if not 0 <= k < len(rows):
                raise Lost(f"This is the {'last' if m[1].lower() == 'next' else 'first'} {kind}.")
            return [self.open(self.plan.get(rows[k]))]
        if re.fullmatch(r"(?:go |take me )?back(?: up)?|go up", t, re.I):
            up = self.plan.get(self.it["parent"]) if self.it and self.view in ("shot", "episode") else self.it if self.view == "characters" else None
            return [self.open(up)] if up else [{"do": "go", "to": "#studio", "say": "Opened Rendering."}]
        if m := re.fullmatch(r"(?:open|(?:go|move|switch|jump|get) (?:back )?(?:in)?to|show(?: me)?|take me to|bring up|see) (.+)", t, re.I):
            for words, to, name in PLACES:
                if re.fullmatch(words, m[1].strip(), re.I):
                    return [{"do": "go", "to": to, "say": f"Opened {name}."}]
            if re.fullmatch(r"(?:the |my |all )?(?:characters?|cast|people)(?: screen| page| list)?", m[1].strip(), re.I):
                if not self.title:
                    raise Lost("Open a title first: characters belong to one.")
                return [{"do": "go", "to": f"#characters-{self.title['id']}", "say": "Opened Characters."}]
            if it := self.target(m[1]):
                return [self.open(it)]
            if re.match(r"(?:the )?(?:title|episode|shot|character|voice|scene|drama)\b", m[1], re.I):
                raise Lost(f"I couldn't find “{m[1]}”.")

    def open(self, it):
        to = {"character": f"#characters-{it['parent']}", "voice": "#voices", "line": f"#shot-{it['parent']}"}.get(it["kind"], f"#{it['kind']}-{it['id']}")
        return {"do": "go", "to": to, "at": it["id"] if it["kind"] in ("character", "voice", "line") else None, "say": f"Opened {self.plan.label(it)}."}

    def playing(self, t):
        if re.fullmatch(r"(?:stop|close|end|quit)(?: the)? (?:playing|player|video|film|movie|playback|sound|music)", t, re.I):
            return [{"do": "quiet", "say": "Stopped playing."}]
        if m := re.fullmatch(r"(?:play|watch|listen to|hear)(?: (.+?))?(?: again)?", t, re.I):
            what = (m[1] or "it").strip()
            if re.fullmatch(r"it|this|that|everything|(?:the )?(?:video|film|movie|whole thing)", what, re.I):
                it = self.it if self.view in ("shot", "episode", "title") else self.title
            else:
                it = next(iter(self.lines_of(what)), None) if re.search(r"\bline\b", what, re.I) else self.target(what)
            if not it:
                return None if m[1] and not re.fullmatch(r"it|this|that", what, re.I) else self.lost("Open a title, an episode or a shot to play it.")
            if it["kind"] == "character":
                it = self.plan.get(it["data"].get("voice")) or self.lost(f"{it['data'].get('name') or 'This character'} has no voice yet.")
            if it["kind"] in ("voice", "line"):
                if not it["data"].get("audio"):
                    raise Lost(f"{self.plan.label(it).capitalize()} has no sound yet.")
                return [{"do": "play", "path": it["data"]["audio"], "say": f"Playing {self.plan.label(it)}."}]
            return [{"do": "take" if it["kind"] == "shot" else "film", "id": it["id"], "say": f"Playing {self.plan.label(it)}."}]
        if m := re.fullmatch(r"(?:download|export|save)(?: (?:it|this|that|(?:the )?video|(.+)))?", t, re.I):
            it = self.target(m[1]) if m[1] else self.episode or self.title
            if it and it["kind"] in ("shot", "line"):
                it = self.episode
            if it and it["kind"] in ("title", "episode"):
                return [{"do": "save", "id": it["id"], "say": f"Saving {self.plan.label(it)} to Downloads."}]

    def lost(self, why):
        raise Lost(why)

    def rendering(self, t):
        if re.fullmatch(r"(?:pause|hold)(?: the)?(?: queue| rendering| renders?)?", t, re.I):
            return [{"do": "pause", "on": True, "say": "The queue is paused."}]
        if re.fullmatch(r"(?:resume|continue|unpause|restart)(?: the)?(?: queue| rendering| renders?)?|start the queue", t, re.I):
            return [{"do": "pause", "on": False, "say": "The queue goes on."}]
        if re.fullmatch(r"(?:clear|empty|delete|remove|erase|wipe)(?: (?:all|out|of|the|my|this|whole|entire|render(?:ing)?|finished|job))*(?: (?:history|list|jobs)| finished)", t, re.I):
            return [{"do": "clear", "say": "The history is cleared."}]
        if re.fullmatch(r"(?:stop|cancel|abort)(?: (?:it|that|this|the|this job|the job|the current))*(?: ?render(?:ing)?| job| shot)?", t, re.I):
            return [{"do": "stop", "say": "Stopping it."}]
        if m := re.fullmatch(r"(?:(?:render|animate|generate)(?: (.+?))?|(?:make|do|give me)(?: (another take|a new take|the video|the clip|the animation)))(?: (?:again|now))?", t, re.I):
            what = (m[1] or m[2] or "it").lower()
            if re.fullmatch(r"(?:it )?(?:all|everything)|(?:all|every|each)(?: of)?(?: the| these| my)? shots?|(?:the |this |whole |entire )*episode|them(?: all)?", what):
                ep = self.episode or self.lost("Open an episode first.")
                return [{"do": "all", "id": ep["id"], "say": f"Rendering the shots of {self.plan.label(ep)}."}]
            if re.fullmatch(r"it|this|that|(?:this|the) (?:shot|scene|video|clip|animation)|(?:another|a new|one more) take", what):
                return [{"do": "render", "id": (self.shot or self.lost("Open the shot you want to render first."))["id"], "say": "Rendering this shot."}]
            it = self.target(what)
            if it and it["kind"] == "episode":
                return [{"do": "all", "id": it["id"], "say": f"Rendering the shots of {self.plan.label(it)}."}]
            return [{"do": "render", "id": it["id"], "say": f"Rendering {self.plan.label(it)}."}] if it and it["kind"] == "shot" else None
        if re.fullmatch(r"sharpen(?: (?:it|this|this shot|this take|the shot|the take|the clip|the video))?", t, re.I):
            return [{"do": "sharpen", "id": (self.shot or self.lost("Open the shot you want to sharpen first."))["id"], "say": "Sharpening this take."}]
        if self.shot and (m := re.fullmatch(r"(?:draw|redraw|sketch)(?: (?:the|this|a|it))?(?: panel| picture)?(?: again)?(?:[:,]?(?: of| with| that shows| showing)? (.+))?", t, re.I)):
            put = [{"do": "set", "id": self.shot["id"], "data": {"draw": nice(m[1])}, "say": ""}] if m[1] else []
            return [*put, {"do": "draw", "id": self.shot["id"], "say": "Drawing the panel."}]

    def speaking(self, t):
        """Voice lines: adding them, how they are said, and having them spoken."""
        if not self.shot:
            return None
        if m := re.fullmatch(rf"(?:please )?(?:speak|say|read|record)(?: (?:out )?)?(it|this|that|(?:the |all |every |both )*(?:(?:last|first|{NUM}) )?(?:voice )?lines?(?: {NUM})?|all of them|everything)(?: again| out loud)?", t, re.I):
            rows = self.lines_of("all lines" if re.search(r"all|every|both|lines$", m[1], re.I) else "it" if re.fullmatch("it|this|that", m[1], re.I) else m[1]) or self.lost("There is no voice line here yet.")
            return [{"do": "speak", "id": x["id"], "say": f"Speaking {self.plan.label(x)}."} for x in rows]
        verbs = "|".join(SPEAK)
        name = words = how = None
        if m := re.fullmatch(rf"(?:add|create|new|make|write)(?: a| an| another| one more)?(?: new)?(?: voice)? line(?: (?:for|by|from|of|where|spoken by) (.+?))?(?:(?:[:,.] ?| (?:saying|that says|{verbs})[:,]? )(.+))?", t, re.I | re.S):
            name, words = m[1], m[2]
            if name and not words and (n := re.match(rf"(.+?) (?:{verbs})\b[:,]? (.+)", name, re.I)):
                name, words = n[1], n[2]
        elif m := re.fullmatch(rf"(?:make|have|let) (.+?) ({verbs})\b(?: ([a-z]+ly))?[:,]? (.+)", t, re.I | re.S):
            name, how, words = m[1], SPEAK[m[2].lower()] or choices.mood(m[3] or ""), m[4]
            if not self.who(name):
                return None
        elif m := re.fullmatch(rf"([\w'’ ]{{2,30}}?) ({verbs})(?: ([a-z]+ly))?(?:[:,] ?[\"“]?| [\"“])([^\"“”]+)[\"”]?", t, re.I | re.S):
            name, how, words = m[1], SPEAK[m[2].lower()] or choices.mood(m[3] or ""), m[4]
            if not self.who(name):
                return None
        else:
            return self.line_fields(t)
        who = self.who(name) if name else None
        if name and not who:
            raise Lost(f"There is no character called “{name}” in this title.")
        cast = self.shot["data"].get("characters") or []
        data = {"character": who["id"] if who else cast[0] if cast else "", "text": sentence(words) if words else ""} | ({"mood": how} if how else {})
        said = f"Added a line{' for ' + who['data']['name'] if who else ''}{': “' + data['text'] + '”' if words else ''}."
        return [{"do": "add", "kind": "line", "parent": self.shot["id"], "data": data, "say": said}]

    def line_fields(self, t):
        if m := re.fullmatch(rf"(?:wait|pause|add a pause(?: of)?)(?: for)? {NUM}(?: (?:and )?a half)? seconds?(?: before (.+))?", t, re.I):
            rows = self.lines_of(m[2] or "it") or self.lost("There is no voice line here yet.")
            n = min((0.5, 1, 1.5, 2, 2.5, 3, 4), key=lambda x: abs(x - number(m[1]) - (0.5 if "half" in t.lower() and number(m[1]) != 0.5 else 0)))
            return [{"do": "set", "id": x["id"], "data": {"wait": n}, "say": f"{n:g} seconds of pause before {self.plan.label(x)}."} for x in rows]
        if m := re.fullmatch(r"(?:set|change|make|put)?\s*(?:the )?mood(?: (?:of|for|on) (.+?) (?:to|is|should be|as))?(?: (?:to|is|should be|as))?[:,]? (.+)", t, re.I):
            rows = self.lines_of(m[1] or "it") or self.lost("There is no voice line here yet. Say: add a line for, and a name.")
            return self.moods(rows, choices.mood(m[2]) or plain(m[2]))
        words = t.split()
        if words[0].lower() in ("make", "have", "let", "say", "speak", "read", "change", "set") and len(words) < 12:
            for k in range(len(words) - 1, 1, -1):  # the longest name of a line that fits, then the mood
                what, how = re.sub(r" (?:to|sound|be|feel|more|very|really|a bit|in)$", "", " ".join(words[1:k])), " ".join(words[k:])
                if len(words) - k < 5 and choices.mood(how) and (rows := self.lines_of(what)):
                    return self.moods(rows, choices.mood(how))

    def moods(self, rows, mood):
        return [{"do": "set", "id": x["id"], "data": {"mood": mood}, "say": f"{self.plan.label(x).capitalize()} is now {mood}."} for x in rows]

    def adding(self, t):
        m = re.fullmatch(r"(?:add|create|make|start|new|insert)(?: me)?(?: (?:a|an|another|the|one more))?(?: (?:new|blank|empty|next))* (title|drama|series|episode|chapter|shot|scene|character|person|voice)\b(.*)", t, re.I | re.S)
        described = re.fullmatch(r"(?:add|create|make|new)(?: me)? (?:a|an|another) (?!different|new|other|voice)(.{2,60}? )voice\b(.*)", t, re.I | re.S)  # a raspy old voice called Baba
        if described and not re.search(r"\bline\b", described[1], re.I):
            m = re.fullmatch("(voice)(.*)", f"voice {described[1]}{described[2]}", re.S)
        if not m:
            return None
        kind = {"drama": "title", "series": "title", "chapter": "episode", "scene": "shot", "person": "character"}.get(m[1].lower(), m[1].lower())
        rest = m[2].strip(" ,:.")
        name = re.search(r"\b(?:called|named|with the name(?: of)?)[:,]? (.+)$", rest, re.I | re.S)
        about = rest[: name.start()].strip(" ,:.") if name else rest
        name = name[1] if name else ""
        if kind in ("title", "episode"):
            if about and not name:
                name = re.sub(r"^(?:for|about)\s+", "", about, flags=re.I)
            if kind == "episode" and not self.title:
                raise Lost("Open the title that the episode belongs to first.")
            return [{"do": "add", "kind": kind, "parent": self.title["id"] if kind == "episode" else None, "data": {"name": nice(name)} if name else {}, "say": f"Added {'an' if kind == 'episode' else 'a'} {kind}{' called “' + nice(name) + '”' if name else ''}."}]
        if kind == "shot":
            ep = self.episode or self.lost("Open the episode that the shot belongs to first.")
            words = re.sub(r"^(?:where|in which|with|of|showing|that shows|when)\s+", "", about, flags=re.I)
            step = {"do": "add", "kind": "shot", "parent": ep["id"], "data": {"name": nice(name)} if name else {}, "say": f"Added a shot{' called “' + nice(name) + '”' if name else ''}."}
            return [step | ({"tell": nice(words)} if len(words.split()) > 2 else {})]
        if kind == "character":
            if not self.title:
                raise Lost("Open the title that the character belongs to first.")
            who, look = re.match(r"(.+?)(?:(?:,|\.)? (?:with|who|and (?:he|she|they)|(?:he|she|they) (?:has|have|is|are))\s+(.+)|, (.+))?$", name, re.S).group(1, 2) if name else ("", re.sub(r"^(?:with|who has)\s+", "", about, flags=re.I))
            if name and not look and "," in name:
                who, look = name.split(",", 1)
            look = ", ".join(x for x in (about if name else "", (look or "").strip()) if x)
            who = nice(who).title() if who.islower() else nice(who)
            return [{"do": "add", "kind": "character", "parent": self.title["id"], "data": {k: v for k, v in (("name", who), ("look", nice(look))) if v}, "say": f"Added {who or 'a character'}{': ' + nice(look) if look else ''}."}]
        got = choices.guess(re.sub(r"^(?:of|for|like|that sounds like)\s+", "", about, flags=re.I))
        if not name and not choices.chosen(got):
            return [{"do": "add", "kind": "voice", "parent": None, "data": {}, "then": None, "say": "Added a voice. Choose who it is, or say it: an old man, raspy."}]
        more = re.match(r"(.+?)(?:,| with| who|\.)\s+(.+)$", name)  # a voice called Baba, an old woman
        if more:
            name, got = more[1], {k: v for k, v in (choices.guess(more[2]) | {k: v for k, v in got.items() if v}).items()}
        data = {k: v for k, v in got.items() if v} | {"name": nice(name) or voice_name(got)}
        return [{"do": "add", "kind": "voice", "parent": None, "data": data, "then": "sample" if choices.chosen(got) else None, "say": f"Making a voice: {choices.direction(got) or data['name']}."}]

    def voicing(self, t):
        """How a voice sounds, and who uses it."""
        if m := re.fullmatch(r"(?:give|assign) (.+?) (?:the |a )?voice(?: (?:of|called|named))? (.+)|(?:give|assign) (?:the )?voice(?: (?:of|called|named))? (.+?) to (.+)|(.+?) (?:should use|uses|gets) (?:the )?voice(?: (?:of|called|named))? (.+)", t, re.I):
            who, voice = (m[1], m[2]) if m[1] else (m[4], m[3]) if m[3] else (m[5], m[6])
            c, v = self.who(who) or self.lost(f"There is no character called “{who}” in this title."), self.find(voice, ("voice",)) or self.lost(f"There is no voice called “{voice}”.")
            return [{"do": "set", "id": c["id"], "data": {"voice": v["id"]}, "say": f"{c['data']['name']} now has the voice “{v['data']['name']}”."}]
        if self.view != "voices":
            return None
        voices = self.plan.list("voice")
        known = lambda w: (self.voice or (voices[-1] if voices else None)) if re.fullmatch(r"it|this|that|this voice|the voice|this one", w, re.I) else self.find(re.sub(r"^(?:the )?voice(?: of| called)? ", "", w, flags=re.I), ("voice",))
        if m := re.fullmatch(r"(?:make|create|generate|try)(?: (?:a|another))?(?: (?:different|new|other))? (?:voice|one|sample)(?: (?:for|of) (.+))?|(?:try|make|do) (it|that|this) again|(?:make|create) (it|the voice)", t, re.I):
            if v := known(m[1] or "it"):
                return [{"do": "sample", "id": v["id"], "say": f"Making a voice for {self.plan.label(v)}."}]
        if m := re.fullmatch(r"(?:make|change|turn|set) (.+?) (?:to |into |sound(?: like)? |be )?(?:a |an |more |the )*((?:\S+ ?){1,8})", t, re.I):
            for k in range(len(t.split()) - 1, 1, -1):  # the longest name that fits, then the description
                words = t.split()[1:]
                v = known(" ".join(words[: k - 1])) if k > 1 else None
                if v:
                    got = {a: b for a, b in choices.guess(re.sub(r"^(?:to|into|sound|like|be|a|an|more)\b", "", " ".join(words[k - 1:]))).items() if a != "extra"}
                    return [{"do": "set", "id": v["id"], "data": got, "say": f"{self.plan.label(v)} is now: {choices.direction({**v['data'], **got})}. Press Make a voice to hear it."}] if got else None
        if self.part:
            return None
        got = choices.guess(t)  # just the description: "an old man, raspy"
        v = known("it")
        if v and len(t.split()) <= 12 and any(got.get(k) for k in ("gender", "age", "role", "sound")) and not got["extra"]:
            got = {k: b for k, b in got.items() if k != "extra"}
            return [{"do": "set", "id": v["id"], "data": got, "say": f"{self.plan.label(v)} is now: {choices.direction({**v['data'], **got})}."}]

    def removing(self, t):
        if self.shot and (m := re.fullmatch(r"(?:take|remove|leave) (.+?) (?:out of|from|out)(?: (?:the|this) shot| it| here)?", t, re.I)) and (c := self.who(m[1])):
            return [{"do": "who", "id": self.shot["id"], "who": c["id"], "on": False, "say": f"{c['data']['name']} is no longer in this shot."}]
        if m := re.fullmatch(r"(?:remove|delete|throw away|get rid of) (.+)", t, re.I):
            it = self.it if re.fullmatch(r"it|this|that", m[1], re.I) and self.view in ("shot", "episode") else self.target(m[1])
            if not it:
                raise Lost(f"I couldn't find “{m[1]}”.")
            return [{"do": "remove", "id": it["id"], "ask": f"Remove {self.plan.label(it)}{' and everything in it' if it['kind'] in ('title', 'episode') else ''}?", "say": ""}]

    def naming(self, t):
        m = re.fullmatch(r"(?:rename|name|call)(?: ((?:the|this) (?:shot|scene|episode|title|drama)|it|this|that))?(?: (?:to|as))? (.+)|(?:set|change)(?: the)? name(?: of (.+?))? to (.+)", t, re.I)
        if not m:
            return None
        what, name = m[1] or m[3], nice(m[2] or m[4])
        it = self.target(what) if what and not re.fullmatch("it|this|that", what, re.I) else self.it if self.view in ("title", "episode", "shot") else None
        return [{"do": "set", "id": it["id"], "data": {"name": name}, "say": f"The {it['kind']} is now called “{name}”."}] if it else None

    def shot_fields(self, t):
        if not self.shot:
            return None
        s, put = self.shot, lambda data, say: [{"do": "set", "id": self.shot["id"], "data": data, "say": say}]
        if m := re.fullmatch(r"(?:add|put|include|bring) (.+?)(?: (?:in|to|into)(?: (?:the|this))? (?:shot|scene|it|here))?|(.+?) is (?:also )?in (?:this|the) (?:shot|scene)", t, re.I):
            if c := self.who(m[1] or m[2]):
                return [{"do": "who", "id": s["id"], "who": c["id"], "on": True, "say": f"{c['data']['name']} is in this shot."}]
        if m := re.fullmatch(rf"(?:(?:make|set)(?: it| this| this shot| the shot)?|(?:set |change |make )?(?:the )?(?:length|duration|shot length))(?: (?:to|is|be|last))?(?: about)? {NUM}(?: point {NUM})? seconds?(?: long)?", t, re.I):
            want = number(m[1]) + (number(m[2]) / 10 if m[2] else 0)
            f = min(LENGTHS, key=lambda f: abs(f / 24 - want))
            return put({"frames": f}, f"The shot is {f / 24:.1f} seconds long." + (f" That is the {'longest' if want > 5.2 else 'shortest'} it can be planned." if not 0.8 <= want <= 5.3 else ""))
        if m := re.fullmatch(r"(?:(?:set |change |make )?(?:the )?(?:movement|motion)(?: (?:to|is))?|make (?:it|this)(?: more)?)[:,]? (calm|quiet|still|slow|lively|normal|action|fast|a fight|fighting)(?: movement| shot| scene)?", t, re.I):
            k = {"quiet": "calm", "still": "calm", "slow": "calm", "normal": "lively", "fast": "action", "a fight": "action", "fighting": "action"}.get(m[1].lower(), m[1].lower())
            return put({"motion": k}, f"Movement is set to {k}.")
        if m := re.fullmatch(r"(?:(?:set |change |make )?(?:the )?(?:size|quality)(?: (?:to|is))?|(?:use|make it|render it in|render in))[:,]? (draft|standard|normal|large|small|big)(?: size| quality)?", t, re.I):
            k = {"normal": "standard", "small": "draft", "big": "large"}.get(m[1].lower(), m[1].lower())
            return put({"size": k}, f"Size is set to {k}.")
        if m := re.fullmatch(r"(?:set |change )?(?:the )?seed(?: (?:to|is))?[:,]? (\d+)", t, re.I):
            return put({"seed": m[1]}, f"The seed is {m[1]}.")
        if m := re.fullmatch(r"(?:set |change |make |write )?(?:the )?(?:what happens|action|description|story)(?: in this shot)?(?: (?:to|is))?[:,.] (.+)", t, re.I | re.S):
            return put({"prompt": nice(m[1])}, "Wrote it under What happens in this shot.")
        if m := re.fullmatch(r"(?:set |change |make )?(?:the )?(camera|sounds?|light(?:ing)?(?: and sky)?|sky)(?: (?:to|is|should be|should))?[:,.]? (.+)", t, re.I | re.S):
            f = "camera" if m[1].lower() == "camera" else "sound" if m[1].lower().startswith("sound") else "light"
            return put({f: nice(m[2])}, f"{ {'camera': 'Camera', 'sound': 'Sound', 'light': 'Light and sky'}[f] }: {nice(m[2])}.")

    def title_fields(self, t):
        if not self.title:
            return None
        put = lambda data, say: [{"do": "set", "id": self.title["id"], "data": data, "say": say}]
        if re.fullmatch(r"(?:use|make it|set(?: the)? colou?rs? to|turn on|switch to|i want)?\s*(?:in )?(?:full )?colou?r(?: on)?", t, re.I):
            return put({"colour": "full"}, "Panels are now turned into full colour.")
        if re.fullmatch(r"(?:use|make it|set(?: the)? colou?rs? to|switch to|keep it)?\s*(?:as drawn|black and white|no colou?r)|turn off colou?r", t, re.I):
            return put({"colour": ""}, "Panels stay as they are drawn.")
        if m := re.fullmatch(r"(?:set |change |make |use )?(?:the )?(?:picture )?(?:shape|format|aspect ratio|it)(?: (?:to|is))?[:,]? (.+)", t, re.I):
            shape = next((k for words, k in SHAPES if re.fullmatch(rf"(?:a |an )?(?:{words})(?: (?:video|shape|format|phone video|picture))?", m[1].strip(), re.I)), None)
            if shape:
                return put({"shape": shape}, f"The picture shape is {shape}.")
        if self.view == "title" and (m := re.fullmatch(r"(?:the )?(?:story|it) is about (.+)|(?:what is it about|about|story|logline)[:,] (.+)", t, re.I | re.S)):
            return put({"logline": sentence(m[1] or m[2])}, "Wrote what it is about.")

    # ---- the whole thing said ------------------------------------------------------------------
    def steps(self):
        t = tidy(self.said)
        if not t:
            return None
        speech = re.match(SPEECH, t, re.I)
        parts = [p for p in re.split(r"(?:[.!?;]\s+|,?\s+(?:and then|then|and)\s+|,\s+)", t) if p.strip()] if not speech else [t]
        if len(parts) > 1:  # several commands at once, if every part is one
            self.part = True
            try:
                each = [self.one(tidy(p)) for p in parts]
            except Lost:
                each = [None]
            self.part = False
            if all(each):
                return [s for e in each for s in e]
        if len(re.split(r"[.!?]\s+(?=\S)", t)) > 1 and not speech and not re.match(r"(?:add|create|make|new)\b.*\b(?:voice|character|person|shot|scene)\b", t, re.I):
            return None  # several sentences that aren't commands: a description
        return self.one(t)


class Lost(Exception):
    """A command that can't be carried out, in words for the person who gave it."""


def voice_name(v):
    """A name for a voice nobody named: "Raspy old villain"."""
    age = {"toddler": "small", "child": "little", "teen": "teenage", "young": "young", "middle": "middle-aged", "old": "old", "ancient": "very old"}.get(v.get("age"), "")
    who = choices.ROLE[v["role"]][0].split(",")[0].lower() if v.get("role") in choices.ROLE else ({"female": "girl", "male": "boy"} if v.get("age") in choices.MINORS else {"female": "woman", "male": "man"}).get(v.get("gender"), "voice")
    return nice(" ".join(x for x in (v.get("sound") or "", age, who) if x))


def examples(u):
    """What can be said on this screen, with names that are really there: Rin and Baba stand for a character and a voice."""
    named = lambda found: next((x["data"]["name"].strip() for x in found if (x["data"].get("name") or "").strip()), None)
    real = {"Rin": u.title and named(u.plan.list("character", u.title["id"])), "Baba": named(u.plan.list("voice"))}
    out = []
    for e in EXAMPLES.get(u.view, EXAMPLES["studio"]):
        needs = [] if "named Rin" in e else [k for k in real if k in e]
        if all(real[k] for k in needs):
            for k in needs:
                e = e.replace(k, real[k])
            out.append(e)
    return out


def understand(said, here, items):
    """-> {"steps": [...]}, {"tell": words} for a description of a shot or of an episode, or {"lost": why, "try": examples}"""
    u = Understand(said, here, items)
    tries = examples(u)
    try:
        if steps := u.steps():
            steps = [s | {"say": re.sub(r"([.!?])”\.$", r"\1”", s["say"])} if s.get("say") else s for s in steps]  # not “Wait!”.
            return {"steps": [s | {"try": tries} if s["do"] == "help" else s for s in steps]}
    except Lost as e:
        return {"lost": str(e), "try": tries}
    if u.view in ("shot", "episode") and u.it and len(plain(said).split()) > 3 or u.view in ("shot", "episode") and u.it and not said.isascii():
        return {"tell": said.strip(), "id": u.it["id"]}
    why = "I didn't understand that as a command."
    shot = next((x for x in items if x["kind"] == "shot"), None)
    if u.view != "shot" and shot:
        try:
            why = "That is for a shot. Open the shot first, then say it again." if Understand(said, {"view": "shot", "id": shot["id"]}, items).steps() else why
        except Lost:
            pass
    return {"lost": why, "try": tries}
