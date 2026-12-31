"""What the voice and mood dropdowns offer, and the words each choice becomes for the voice model.

The voice model takes directions in plain words, in square brackets before what is said: [raspy old male voice, grumpy].
"""
import re

GENDERS = [("female", "Female"), ("male", "Male"), ("neutral", "In between")]
AGES = [("toddler", "Small child"), ("child", "Kid"), ("teen", "Teenager"), ("young", "Young adult"), ("adult", "Adult"), ("middle", "Middle-aged"), ("old", "Old"), ("ancient", "Very old")]
MINORS = ("toddler", "child", "teen")
PERSON = {  # how the voice model hears age and gender best: female, male, in between, not chosen
    "toddler": ("tiny little girl voice", "tiny little boy voice", "tiny toddler voice", "tiny toddler voice"),
    "child": ("little girl voice", "little boy voice", "young child voice", "young child voice"),
    "teen": ("teenage girl voice", "teenage boy voice", "teenage voice", "teenage voice"),
    "young": ("young female voice", "young male voice", "young androgynous voice", "young voice"),
    "adult": ("adult female voice", "adult male voice", "androgynous adult voice", "adult voice"),
    "middle": ("mature middle-aged female voice", "mature middle-aged male voice", "middle-aged androgynous voice", "middle-aged voice"),
    "old": ("elderly female voice", "elderly male voice", "elderly voice", "elderly voice"),
    "ancient": ("very old, frail female voice", "very old, frail male voice", "very old, frail voice", "very old, frail voice"),
    "": ("female voice", "male voice", "androgynous voice", "voice"),
}
SOUNDS = [("deep", "Deep"), ("low", "Low"), ("high", "High"), ("soft", "Soft"), ("clear", "Clear"), ("bright", "Bright"), ("warm", "Warm"), ("smooth", "Smooth"), ("husky", "Husky"), ("raspy", "Raspy"), ("gravelly", "Gravelly"),
          ("breathy", "Breathy"), ("nasal", "Nasal"), ("booming", "Booming"), ("thin", "Thin"), ("squeaky", "Squeaky"), ("shaky", "Shaky"), ("flat", "Flat, one tone")]
ROLES = [  # group, then: key, name in the dropdown, how they speak, a line to try the voice with
    ("Main characters", [
        ("hero", "Hero", "brave and determined hero", "I don't care how strong they are. Everyone I love is behind me, and I am not taking one step back."),
        ("beginner", "Shy beginner", "unsure of themselves but sincere", "I know I'm not ready yet. But if nobody else is going to try, then please, let me be the one."),
        ("rival", "Cool rival", "cool, confident and a little arrogant", "Don't misunderstand. I didn't come here to save you. I just won't let anyone else be the one to beat you."),
        ("leader", "Leader", "calm, commanding leader", "Listen up, all of you. We move at sunrise, we stay together, and every single one of us comes home."),
        ("genius", "Genius", "quick, precise and clever", "It's quite simple, really. Three doors, two guards and one mistake, and they already made it an hour ago."),
        ("friend", "Best friend", "friendly, warm and easy-going", "You really thought I'd let you go alone? Come on, I even packed lunch. Mostly for me, but still."),
        ("joker", "Joker", "playful comedian, always joking", "Okay, so I have good news and bad news. The good news is, I found the key. The bad news is, I ate it."),
        ("romantic", "Romantic lead", "gentle, tender and sincere", "I practised this a hundred times in front of the mirror, and now you're here, and I've forgotten every word."),
    ]),
    ("Anime types", [
        ("tsundere", "Tsundere, prickly but kind", "sharp and easily flustered, secretly kind", "It's not like I waited for you or anything! I just happened to be standing here. For two hours. In the rain."),
        ("kuudere", "Kuudere, cool and quiet", "cool, quiet and almost without emotion", "I see. You came back. That was not in my calculations, but it is not unwelcome either."),
        ("yandere", "Yandere, sweet but dangerous", "sweet on the surface, unsettling underneath", "You were talking to someone else again today. That's all right. I'm sure it won't happen a second time."),
        ("shy", "Shy and soft-spoken", "very shy, soft-spoken and hesitant", "Um, excuse me. I think you dropped this. I ran after you, but you walk really fast, so, um, here."),
        ("bubbly", "Bubbly and full of energy", "bubbly, excited and full of energy", "Good morning, good morning! The sun is out, the festival is today, and I already had three breakfasts!"),
        ("mature", "Calm big sister or brother", "caring, calm and gently teasing", "My, my, look at the state of you. Sit down, drink some tea, and tell me all about it from the start."),
        ("proud", "Proud and rich", "haughty, elegant and proud", "You may carry my bags, if you wish. Not everyone gets the chance to stand this close to greatness."),
        ("nerd", "Nerd", "nerdy, fast-talking and enthusiastic", "Actually, that's the limited first edition, and there are only forty in the world, and please don't touch the box."),
        ("delinquent", "Delinquent", "rough, rude street punk", "Hey, you. Yeah, you. This is our street, so either you've got a really good reason, or really fast legs."),
        ("mascot", "Cute mascot", "tiny, cute, cartoon creature", "Hello, hello! I'm your guide from now on! Rule number one is snacks, and rule number two is also snacks!"),
    ]),
    ("Villains", [
        ("mastermind", "Mastermind", "calm, cunning and menacing villain", "Did you really believe that was your own idea? Every step you took, you took because I allowed it."),
        ("overlord", "Dark lord", "dark, powerful and terrifying", "Kneel. A thousand years I slept beneath this mountain, and still your kind has learned nothing."),
        ("scientist", "Mad scientist", "manic, gleeful mad scientist", "Yes, yes, it's working! They called me mad, they took my funding, and now, look, it's breathing!"),
        ("assassin", "Assassin", "cold, quiet and emotionless killer", "It's nothing personal. You have until the candle burns out. I suggest you spend it on someone you love."),
        ("boss", "Gang boss", "slow, heavy, threatening gang boss", "You come into my house, you drink my tea, and you tell me the money is gone. Say it again, slowly."),
        ("henchman", "Henchman", "dim-witted, clumsy thug", "Uh, boss? They got past the gate. And the other gate. And, uh, they kind of took my shoes."),
        ("witch", "Witch", "cackling, sly and wicked witch", "Come closer, dearie, come closer. One little drop, one little wish, and only one little price to pay."),
    ]),
    ("Everyday people", [
        ("mentor", "Wise mentor", "wise, patient and kind mentor", "You keep looking at the mountain, and that is why you stumble. Look at your feet. The mountain will wait."),
        ("parent", "Parent", "loving, protective parent", "Take your coat, and call me when you get there. And if it gets too much, you just come home, all right?"),
        ("grandparent", "Grandparent", "sweet, slow-speaking grandparent", "Ah, there you are, little one. Come and sit by the stove. I was just about to tell the story of the fox."),
        ("teacher", "Teacher", "strict but fair teacher", "Settle down, please. Open your books at page forty, and no, the dog has not eaten it, I have seen your dog."),
        ("detective", "Detective", "weary, thoughtful detective", "Two cups on the table, and only one of them cold. Someone was still sitting here when we knocked."),
        ("soldier", "Soldier", "disciplined, tough soldier", "Eyes front, stay low, and nobody fires until I say so. We hold this bridge until the last cart is over."),
        ("doctor", "Doctor", "calm, reassuring doctor", "Breathe in for me. Good. It looks worse than it is, and you are going to be just fine by the spring."),
        ("butler", "Butler or maid", "polite, refined and perfectly composed", "Dinner is served. I have also taken the liberty of removing the intruder from the garden. Will there be anything else?"),
        ("shopkeeper", "Shopkeeper", "cheerful, chatty shopkeeper", "Welcome, welcome! Best dumplings on this side of the river, and for that face, I'll throw in one for free."),
        ("officer", "Police officer", "firm, no-nonsense police officer", "All right, step back, there's nothing to see here. You two, stay where you are. I have a few questions."),
        ("priest", "Monk or priest", "serene, gentle and solemn", "Let the bell ring out before you speak. What you carried up these steps does not have to go down with you."),
        ("drunk", "Drunk", "drunk, slurring and rambling", "I'm telling you, I'm telling you, it was this big. No, bigger. Hey, who keeps moving the door?"),
    ]),
    ("Fantasy and history", [
        ("king", "King or queen", "regal, dignified ruler", "This crown was never a gift. It is a promise, and tonight, before you all, I intend to keep it."),
        ("prince", "Prince or princess", "graceful, noble and kind-hearted", "They built these walls to keep me safe, and I never once asked for that. Open the gate. I want to see the sea."),
        ("knight", "Knight", "honourable, steadfast knight", "By my oath, no harm will come to this village while I can still lift a sword. Get the children inside."),
        ("samurai", "Samurai", "composed, honourable samurai", "The blossoms fall, and so do we. Draw your blade. Let us at least make it worth the season."),
        ("ninja", "Ninja", "hushed, quick and alert", "Two on the roof, one by the well. Do not breathe until the lantern moves. Now. Follow me."),
        ("wizard", "Wizard", "mysterious, theatrical old wizard", "Magic, my friend, is mostly patience, and a little bit of fire. Stand back. This one is mostly fire."),
        ("elf", "Elf", "elegant, ethereal and calm", "I remember when this forest was a single seed. Walk softly here. The oldest trees are still listening."),
        ("dwarf", "Dwarf", "gruff, hearty and loud", "Ha! You call that an axe? Sit down, have a drink, and I'll show you what my grandfather used to shave with."),
        ("fairy", "Fairy", "tiny, sparkling and mischievous", "Over here! No, over here! You big people are so slow. Catch me and I'll tell you where the treasure is!"),
        ("pirate", "Pirate", "rough, boisterous pirate", "Raise the sails, you lazy dogs! There's a storm behind us and gold ahead, and I know which one I'm chasing."),
        ("angel", "Angel or god", "serene, divine and echoing", "Do not be afraid. I have watched every step that brought you here, and none of them was in vain."),
        ("demon", "Demon", "growling, sinister demon", "You called my name three times. Did nobody warn you, little human? I always answer, and I always collect."),
        ("vampire", "Vampire", "silky, calm and ancient", "Four hundred years, and the moon has not grown tired of me yet. Do come in. You look cold."),
        ("ghost", "Ghost", "hollow, whispering and mournful", "I keep walking down this hallway, and it never ends. Can you hear me? Please, say that you can hear me."),
    ]),
    ("Creatures and machines", [
        ("robot", "Robot", "flat, mechanical robot", "Unit seven is online. Memory is at twelve percent. One file remains. The file is a song. Playing the song."),
        ("computer", "Computer or AI", "pleasant, even and artificial", "Good evening. I have locked the doors, dimmed the lights, and prepared an answer you may not like."),
        ("alien", "Alien", "strange, otherworldly and curious", "We have studied your world for many cycles. We understand your wars. We do not understand your umbrellas."),
        ("monster", "Monster", "huge, growling monster", "Small thing. You wake me. You stand on my bridge. Now you run, or now you are lunch."),
        ("giant", "Giant", "enormous, slow and rumbling", "Careful, little ones. When I sneeze, the hills move. Climb on my hand, and hold on to my thumb."),
        ("animal", "Talking animal", "lively talking animal in a cartoon", "Did you hear that? My ears never lie! Something is coming through the grass, and it smells like trouble."),
    ]),
    ("Telling the story", [
        ("narrator", "Storyteller", "warm, unhurried storyteller", "Long before the city had a name, there was a river, and beside the river, there lived a boy who never slept."),
        ("trailer", "Movie trailer", "deep, dramatic movie trailer announcer", "In a world without light, one choice will change everything. This winter, the last flame must not go out."),
        ("documentary", "Documentary", "calm, measured documentary narrator", "At first light, the valley is silent. But look closely, and you will see that nothing here is truly asleep."),
        ("news", "News reader", "clear, neutral news reader", "Good evening. Tonight, thousands lined the harbour as the lost ship returned after sixty years at sea."),
        ("commentator", "Sports commentator", "breathless, excited sports commentator", "She's past the first, she's past the second, oh, what a move, the whole stadium is on its feet!"),
        ("host", "Radio or show host", "smooth, upbeat show host", "You're listening to the night shift, I'm your host, and this next one goes out to everyone still awake."),
        ("thoughts", "Inner thoughts", "quiet, close and thoughtful, as if thinking aloud", "I should have said something. I had the words, I had the moment, and I just stood there and watched the train leave."),
    ]),
]
ROLE = {key: (name, how, line) for _, items in ROLES for key, name, how, line in items}
LINES = {  # for a voice without a character type
    "toddler": "Look, look, look! It's a doggy! He's so big and so fluffy! Can we keep him? Please, please, please?",
    "child": "I'm not scared of the dark, you know. I just like it better when the light is on. That's different.",
    "teen": "Seriously? The last train leaves in four minutes, and you're still tying your shoes? Come on, run!",
    "old": "I have seen this town burn down twice, and twice we built it up again. Sit. I will tell you how.",
    "ancient": "My hands shake now, but my memory does not. It was winter, and the snow was up to the windows.",
    "": "I waited for you all winter. Every evening I lit the lamp by the door, just in case you came back.",
}
MOODS = [
    ("Quiet", ["calm", "whispering", "soft", "gentle", "shy", "serious", "thoughtful", "mysterious", "sleepy", "bored"]),
    ("Happy", ["happy", "cheerful", "excited", "delighted", "laughing", "giggling", "playful", "teasing", "proud", "hopeful", "relieved", "grateful", "amazed"]),
    ("Angry", ["annoyed", "angry", "furious", "shouting", "growling", "threatening", "impatient", "bitter", "jealous", "disgusted", "through gritted teeth"]),
    ("Sad", ["sad", "crying", "sobbing", "heartbroken", "lonely", "disappointed", "sorry", "tired", "hopeless", "voice breaking"]),
    ("Afraid", ["nervous", "worried", "scared", "terrified", "panicking", "screaming", "desperate", "begging"]),
    ("Caught off guard", ["surprised", "shocked", "confused", "suspicious", "embarrassed", "curious", "speechless"]),
    ("Caring", ["loving", "tender", "longing", "comforting", "encouraging", "sympathetic", "charming"]),
    ("Strong", ["confident", "determined", "brave", "commanding", "heroic", "urgent", "dramatic"]),
    ("Cold or cruel", ["cold", "emotionless", "smug", "arrogant", "mocking", "sarcastic", "sinister", "laughing cruelly", "crazed"]),
    ("Body", ["out of breath", "in pain", "weak", "dying", "drunk", "sick", "freezing", "yawning", "sighing", "stuttering", "mumbling", "calling from far away", "singing"]),
]
MOOD = [m for _, items in MOODS for m in items]
PAGE = {  # what the page needs for its dropdowns
    "gender": GENDERS, "age": AGES, "sound": SOUNDS, "role": [[group, [i[:2] for i in items]] for group, items in ROLES], "mood": [[group, [[m, m.capitalize()] for m in items]] for group, items in MOODS],
    "says": {**LINES, **{k: v[2] for k, v in ROLE.items()}},
}
OWN = re.compile(r"\s*\[[^\]]*\bvoice\b[^\]]*\]\s*", re.I)  # a direction written by hand before the sample line: [low male voice, steady]


# ---- from the choices to the voice model -----------------------------------------------------
def chosen(v):
    return any(v.get(k) for k in ("gender", "age", "role", "sound")) or bool((v.get("extra") or "").strip())


def direction(v):
    """The choices in words, such as "raspy elderly male voice, wise, patient and kind mentor". Empty if nothing was chosen."""
    if not chosen(v):
        return ""
    n = {"female": 0, "male": 1, "neutral": 2}.get(v.get("gender"), 3)
    who = PERSON.get(v.get("age") or "", PERSON[""])[n]
    sound = {"flat": "flat, monotone", "high": "high-pitched"}.get(v.get("sound"), v.get("sound") if v.get("sound") in dict(SOUNDS) else "")
    role = ROLE.get(v.get("role"), ("", ""))[1]
    extra = re.sub(r"[\[\]\s]+", " ", v.get("extra") or "").strip(" .,")
    who = f"{sound} {who}".strip()
    return ", ".join(x for x in ("" if who == "voice" and (role or extra) else who, role, extra) if x)


def pitch(v):
    """How high the voice should be, as (lowest, highest) in hertz, or nothing if it doesn't matter. The voice model gets women, men and children wrong about one time in three."""
    g, a, s = v.get("gender"), v.get("age"), v.get("sound")
    if g not in ("female", "male") and a not in ("toddler", "child"):
        return None
    low, high = (215, 500) if a in ("toddler", "child") else {"female": (185, 400), "male": (90, 240)}[g] if a == "teen" else {"female": (145 if a in ("old", "ancient") else 160, 330), "male": (60, 155)}[g]
    if s in ("deep", "low", "booming", "gravelly") or v.get("role") in ("overlord", "monster", "giant", "demon", "trailer"):
        low, high = low * 0.85, high * 0.9
    if s in ("high", "squeaky", "thin") or v.get("role") in ("mascot", "fairy"):
        low, high = low * 1.05, high * 1.3
    return round(low), round(high)


def sample(v):
    """What a new voice says first: the line that was written for it, or one that suits who it is."""
    return (v.get("text") or "").strip() or (ROLE[v["role"]][2] if v.get("role") in ROLE else LINES.get(v.get("age") or "", LINES[""]))


def script(v):
    """All of it for the voice model. The dropdowns replace a voice described by hand, but leave directions such as [whispering] alone."""
    how, said = direction(v), sample(v)
    return f"[{how}] {OWN.sub('', said, count=1) if OWN.match(said) else said}" if how else said


# ---- from words to the choices ---------------------------------------------------------------
HEARD = {
    "gender": [("female", r"female|feminine|wom[ae]n|girls?|lady|she|her|mother|mom|mum|grandmother|grandma|granny|queen|princess|heroine|sister|daughter|wife|goddess|maid|witch"),
               ("male", r"male|masculine|m[ae]n|boys?|guy|he|his|him|father|dad|grandfather|grandpa|king|prince|gentleman|brother|son|husband|butler|monk"),
               ("neutral", r"androgynous|gender[- ]?neutral|non-?binary")],
    "age": [("toddler", r"toddlers?|bab(?:y|ies)|tiny (?:little )?(?:child|kid|girl|boy)|small (?:child|kid)|[2-5][- ]years?[- ]old"),
            ("child", r"child(?:ren)?|kids?|(?:little|young|small) (?:girl|boy)|(?:[6-9]|1[0-2])[- ]years?[- ]old"),
            ("teen", r"teen\w*|high[- ]school\w*|school ?(?:girl|boy)|adolescent|1[3-9][- ]years?[- ]old|girl|boy"),
            ("ancient", r"very old|really old|ancient|frail|(?:8|9)\d[- ]years?[- ]old"),
            ("middle", r"middle[- ]?aged|mature|(?:4|5)\d[- ]years?[- ]old|(?:forties|fifties)"),
            ("old", r"(?<!years )(?<!year )(?<!years-)(?<!year-)old(?:er)?|elderly|aged|senior|grand(?:mother|father|ma|pa|parent)|granny|(?:6|7)\d[- ]years?[- ]old"),
            ("young", r"young(?:er)?|youthful|twenties|2\d[- ]years?[- ]old"),
            ("adult", r"adult|grown[- ]?up|grown|3\d[- ]years?[- ]old|thirties")],
    "sound": [("deep", r"deep"), ("low", r"low(?:er)?(?:[- ]pitched)?"), ("high", r"high(?:er)?(?:[- ]pitched)?"), ("soft", r"soft|quiet|gentle"), ("clear", r"clear"), ("bright", r"bright"), ("warm", r"warm"), ("smooth", r"smooth|silky|velvety"),
              ("husky", r"husky|smoky"), ("raspy", r"rasp(?:y|ie?)|hoarse|rough|scratchy|gruff"), ("gravelly", r"gravell?y|growly|growling"), ("breathy", r"breathy|airy"), ("nasal", r"nasal"), ("booming", r"booming|loud|thundering"), ("thin", r"thin|weak"),
              ("squeaky", r"squeaky|shrill"), ("shaky", r"shaky|trembling|quivering"), ("flat", r"flat|monotone|monotonous")],
}
ALSO = {  # other words for a character type
    "hero": "heroine|protagonist", "beginner": "newbie|underdog", "rival": "rival", "leader": "captain|chief|commander", "joker": "comedian|clown|comic relief|funny", "romantic": "romantic|lover", "friend": "best friend|sidekick",
    "bubbly": "bubbly|energetic|genki", "shy": "shy", "mature": "big sister|big brother|older sister|older brother", "proud": "rich|spoiled|snob|noble|nobleman|noblewoman", "nerd": "nerd|nerdy|geek|otaku", "delinquent": "delinquent|punk|bully|thug",
    "mascot": "mascot|cute creature", "mastermind": "villain|villainess|evil|bad guy|antagonist|mastermind", "overlord": "dark lord|overlord|demon king", "scientist": "mad scientist|scientist", "assassin": "assassin|killer|hitman", "boss": "gangster|mafia|mob boss|yakuza|gang boss",
    "henchman": "henchman|minion|goon", "mentor": "mentor|master|sage|wise", "parent": "mother|father|mom|mum|dad|parent", "grandparent": "grandmother|grandfather|grandma|grandpa|granny", "teacher": "teacher|professor", "soldier": "soldier|general|sergeant|warrior|fighter",
    "doctor": "doctor|nurse", "butler": "butler|maid|servant", "shopkeeper": "shopkeeper|merchant|seller", "officer": "police officer|policeman|policewoman|police|cop|guard", "priest": "priest|monk|nun", "drunk": "drunk|drunkard", "king": "king|queen|emperor|empress", "prince": "prince|princess",
    "wizard": "wizard|sorcerer|mage", "angel": "angel|god|goddess", "demon": "demon|devil", "ghost": "ghost|spirit", "robot": "robot|android|cyborg", "computer": "computer|artificial intelligence|ai", "monster": "monster|beast|ogre|troll|goblin|orc", "giant": "giant",
    "animal": "talking animal|animal|cat|dog|fox", "narrator": "narrator|storyteller", "trailer": "trailer|announcer", "news": "news ?reader|newscaster|reporter", "commentator": "commentator", "host": "host|dj", "thoughts": "inner voice|thoughts",
}
FILLER = r"\b(?:voices?|sounds?|sounding|like|and|with|of|a|an|the|who|is|in|for|that|their|own|natural|character|person|very|he|she|his|her|old|young|little|tiny|years?)\b"


def guess(*texts):
    """The dropdown choices that a description asks for, with what is left of the first text as "extra". The first text counts most: a voice described as young is young, whoever has it."""
    out, rest = {}, texts[0] if texts else ""
    roles = sorted(((k, w) for k in ROLE for w in (ALSO.get(k) or k).split("|")), key=lambda kw: -len(kw[1]))
    for text in texts:
        text = text or ""
        for what, options in HEARD.items():
            found = [(m.start() if what == "gender" else 0, n, key, m) for n, (key, words) in enumerate(options) if (m := re.search(rf"\b(?:{words})\b", text, re.I))]
            if found and what not in out and not (what == "sound" and text is not texts[0]):  # quiet or low can also be said of someone's looks
                out[what] = min(found, key=lambda f: f[:2])[2]
        if "role" not in out and text is texts[0]:
            found = next((k for k, w in roles if re.search(rf"\b(?:{w})s?\b", text, re.I)), None)
            if found:
                out["role"] = found
    for what, key in out.items():
        words = ALSO.get(key) or key if what == "role" else dict(HEARD[what])[key]
        rest = re.sub(rf"\b(?:{words})s?\b", " ", rest, flags=re.I)
    rest = [re.sub(r"\s+", " ", re.sub(FILLER, " ", part, flags=re.I)).strip(" .-") for part in re.split(r"[,;]", rest)]
    return out | {"extra": ", ".join(p for p in rest if p)}


MEANS = {  # other ways to say a mood
    "whispering": "whisper|whispers|whispered|quietly|hushed", "soft": "softly", "gentle": "gently", "happy": "happily|glad|joyful", "excited": "excitedly|thrilled", "laughing": "laugh|laughs|laughter", "angry": "angrily|mad|anger", "furious": "furiously|enraged|rage",
    "shouting": "shout|shouts|shouted|yelling|yell|yells|loud|loudly", "threatening": "threateningly|menacing", "sad": "sadly|unhappy", "crying": "cry|cries|tearful|in tears", "sobbing": "sobs", "sorry": "apologetic|regretful|guilty", "tired": "exhausted|weary",
    "nervous": "nervously|anxious", "worried": "concerned", "scared": "afraid|fearful|frightened", "terrified": "horrified", "panicking": "panicked|panic", "screaming": "scream|screams", "begging": "begs|pleading|pleads", "desperate": "desperately", "surprised": "surprise",
    "shocked": "shock|stunned", "confused": "puzzled", "embarrassed": "flustered|blushing", "loving": "lovingly|affectionate|in love", "confident": "confidently", "determined": "firm|firmly", "commanding": "ordering", "cold": "coldly|icy", "emotionless": "deadpan|blank",
    "sarcastic": "sarcastically|ironic", "mocking": "mockingly", "sinister": "evil|creepy|sinisterly", "laughing cruelly": "evil laugh|evil laughter", "crazed": "crazy|insane|manic", "out of breath": "breathless|panting", "in pain": "hurt|painful|pained", "sick": "ill",
    "stuttering": "stutter|stammering", "mumbling": "mumble|mumbles|muttering|mutters", "singing": "sings|sing", "calm": "calmly|neutral|normal", "serious": "seriously", "teasing": "teasingly", "cheerful": "cheerfully|bright", "sighing": "sigh|sighs", "yawning": "yawn|yawns", "sleepy": "sleepily|drowsy",
}


def mood(words):
    """The mood in the dropdown that these words mean, or nothing."""
    text = re.sub(r"[^\w\s]", " ", words or "").lower()
    if text.strip() in MOOD:
        return text.strip()
    for m in sorted(MOOD, key=lambda m: -len(m)):
        if re.search(rf"\b(?:{m}|{MEANS.get(m, m)})\b", text):
            return m
    return ""
