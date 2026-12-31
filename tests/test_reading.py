"""Checks how pictures and explanations become a plan, with a stand-in for the picture model. Needs the app's own Python packages, but no models.

    runtime/python/bin/python3 tests/test_reading.py
"""
import asyncio
import base64
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "studio"))
import engine  # noqa: E402
import reader  # noqa: E402


def page(panels, size=(1000, 1400), paper=255, bubbles=()):
    im = Image.new("L", size, paper)
    d = ImageDraw.Draw(im)
    for n, b in enumerate(panels):
        d.rectangle(b, fill=70 + 15 * n, outline=0, width=4)
    for b in bubbles:
        d.ellipse(b, fill=255, outline=0, width=5)
    return im


FOUR = ((40, 40, 960, 420), (40, 445, 480, 900), (510, 445, 960, 900), (40, 925, 960, 1360))
RIN = {"name": "RIN", "same": "", "look": "a young woman with short red hair and a grey coat", "colours": "", "notes": "A courier.", "voice": "low female voice, dry", "sample": "I'm Rin. If it fits in a bag, I can get it there by morning.", "box": [100, 50, 300, 250]}
KAI = {"name": "Kai", "same": "", "look": "a tall man with a white beard", "voice": "deep male voice", "sample": "My name is Kai, and I have kept this lighthouse for forty years.", "box": None}
OVERVIEW = {"kind": "page", "reads": "right", "title": "NIGHT POST", "logline": "A courier meets a lighthouse keeper.", "episode": "Chapter 1: The letter", "synopsis": "She brings him a letter.", "characters": [RIN, KAI]}
SHOT = {"name": "At the door", "who": ["C1"], "happens": "She knocks and steps back.", "camera": "Slow push in", "sound": "Wind", "light": "Night", "movement": "calm",
        "lines": [{"who": "C1", "words": "DELIVERY FOR KAI!", "mood": "[calling]", "seen": True}, {"who": "C2", "words": "Leave it.", "mood": "gruff", "seen": False}]}
TOLD_WORDS = "Mira kneads dough behind the counter at night. Ken walks in, soaking wet. She says, we are closed. Slowly push in on her face. Then Ken close up, he lowers his eyes and whispers, please, just one loaf. Warm light from the oven."
TOLD = {"name": "Closing time", "who": ["C1", "C2"], "happens": ["Mira kneads dough behind the counter. Ken walks in, soaking wet.", "Close-up: Ken lowers his eyes.", "Ken whispers, asking for one loaf."], "camera": "Slow push in on her face", "sound": "",
        "light": "Night, warm oven light", "movement": "calm", "seconds": 0, "draw": "Mira behind the counter", "lines": [{"who": "C1", "words": "we are closed", "mood": "surprised", "seen": True}, {"who": "C2", "words": "please, just one loaf", "mood": "whispering", "seen": True},
                                                                                                                     {"who": "C1", "words": "Come back tomorrow, stranger!", "mood": "cold", "seen": True}]}


class Panels(unittest.TestCase):
    def boxes(self, im, right=True):
        return [tuple(round(v / 20) * 20 for v in b) for b in reader.in_order(reader.panels(im), right)]

    def test_order(self):
        a, b, c, d = [tuple(round(v / 20) * 20 for v in x) for x in FOUR]
        self.assertEqual(self.boxes(page(FOUR)), [a, c, b, d])
        self.assertEqual(self.boxes(page(FOUR), right=False), [a, b, c, d])

    def test_bubbles_across_the_gutter(self):
        self.assertEqual(len(self.boxes(page(FOUR, bubbles=((420, 500, 580, 620), (700, 380, 860, 470), (150, 840, 330, 990))))), 4)

    def test_edges_and_strips(self):
        self.assertEqual(len(self.boxes(page(((0, 0, 1000, 700), *FOUR[1:][:0], (40, 730, 480, 1360), (510, 730, 960, 1360))))), 3)
        self.assertEqual(len(self.boxes(page([(60, 80 + i * 1270, 740, 980 + i * 1270) for i in range(7)], (800, 9000)))), 7)

    def test_black_paper(self):
        im = page(FOUR, paper=0)
        ImageDraw.Draw(im).rectangle((550, 455, 920, 700), fill=6)  # a night sky as dark as the paper, between two buildings
        self.assertEqual(self.boxes(im), self.boxes(page(FOUR)))

    def test_no_margin_and_slanted(self):
        """Five panels that run off the page, with white behind the figures and one slanted gutter: there is no margin to start from."""
        im = Image.new("L", (1000, 1400), 255)
        d = ImageDraw.Draw(im)
        for x in range(-900, 1900, 60):  # speed lines, open to the edges of the page
            d.line((500, 250, x, -40 if x % 120 else 470), fill=0, width=2)
        d.polygon([(0, 445), (1000, 525), (1000, 1400), (0, 1400)], fill=255)
        d.line((0, 445, 1000, 525), fill=0, width=4)
        d.line((0, 470, 520, 512), fill=0, width=4)
        d.line((536, 513, 1000, 550), fill=0, width=4)
        d.line((520, 512, 520, 1400), fill=0, width=4)
        d.line((536, 513, 536, 1400), fill=0, width=4)
        for y in (800, 1100):
            d.line((536, y, 1000, y), fill=0, width=4)
            d.line((536, y + 14, 1000, y + 14), fill=0, width=4)
        for x, y in ((300, 200), (700, 220), (250, 950), (760, 680), (780, 960), (740, 1250)):
            d.ellipse((x - 110, y - 90, x + 110, y + 90), fill=60, outline=0, width=6)
        d.line((0, 1000, 250, 950), fill=0, width=9)
        got = reader.panels(im)
        order = [reader.in_order(got, right) for right in (True, False)]
        self.assertEqual([[(round(b[0], -2), round(b[1], -2)) for b in o] for o in order], [[(0, 0), (500, 500), (500, 800), (500, 1100), (0, 500)], [(0, 0), (0, 500), (500, 500), (500, 800), (500, 1100)]])
        top = reader.cut(im.convert("RGB"), order[0][0])
        self.assertEqual(top.size, (1000, order[0][0][3]))
        self.assertGreater(np.asarray(top)[-25:, :300].min(), 250)  # the panel below, behind the slanted gutter, is left out
        for b in got:
            self.assertLess(len(reader.panels(reader.cut(im.convert("RGB"), b))), 3)  # with fewer than three, a single drawing stays whole

    def test_no_page(self):
        self.assertEqual(reader.panels(page([], paper=120)), [])
        dark = page([], paper=4)
        ImageDraw.Draw(dark).polygon([(500, 200), (800, 1200), (200, 1200)], fill=220)
        self.assertEqual(reader.panels(dark), [])


class Answers(unittest.TestCase):
    def test_mistakes_models_make(self):
        self.assertEqual(reader.answer('Sure!\n```json\n{"a": [1, 2,],}\n```'), {"a": [1, 2]})
        self.assertEqual(reader.answer('<think>{no}</think>{"a": "x\ny"}'), {"a": "x\ny"})
        self.assertEqual(reader.answer('{"who": [{"n": "A"}, {"n": "B'), {"who": [{"n": "A"}]})
        self.assertEqual(reader.answer('{\n "a": A "b" it is.",\n "c": true,\n "d": Missing one",\n "e": 4\n}' .replace('A "b" it is', "All good")), {"a": "All good.", "c": True, "d": "Missing one", "e": 4})
        for bad in ("", "no idea", "[1, 2]", '{"a'):
            with self.assertRaises(reader.Unreadable):
                reader.answer(bad)

    def test_wrong_types(self):
        got = reader.overview(json.dumps({"kind": 3, "title": ["x"], "characters": ["junk", {"name": None}, {"name": "A", "look": {"no": 1}, "box": [0, 0, 5000, 1]}]}), {}, (100, 100))
        self.assertEqual((got["kind"], [c["name"] for c in got["cast"]], got["cast"][0]["box"]), ("single", ["A"], None))
        with self.assertRaises(reader.Unreadable):
            reader.shot({"lines": 5}, {})

    def test_lettering(self):
        self.assertEqual(reader.spoken("GET DOWN, RIN! I MEAN IT.", ["Rin"]), "Get down, Rin! I mean it.")
        self.assertEqual(reader.spoken("Wait [now]"), "Wait (now)")
        self.assertEqual(reader.spoken("!?…"), "")
        self.assertEqual(reader.spoken("行くぞ！"), "行くぞ！")

    def test_only_what_is_written(self):
        letters = [{"text": "CLANG!", "kind": "sound effect"}, {"text": "GET BACK HERE, RIN", "kind": "speech"}, {"text": "Why now?", "kind": "thought"}, {"text": "BAKERY", "kind": "sign"}]
        said = [{"who": "C1", "words": w, "seen": True} for w in ("Clang!", "Get back here, Rin!", "You will never win this.", "Why now?", "Bakery")]
        got = reader.shot({"happens": "He runs.", "who": ["C1"], "camera": "Static wide shot", "lettering": letters, "lines": said}, {"C1": "Kai"})
        self.assertEqual([(ln["words"], ln["off"]) for ln in got["lines"]], [("Get back here, Rin!", False), ("Why now?", True)])
        self.assertEqual(got["camera"], "Slow push in")

    def test_keys_and_samples(self):
        got = reader.shot({"happens": "Rin (C1) turns to C2, then C9 leaves.", "who": ["C1"]}, {"C1": "Rin", "C2": "Kai"})
        self.assertEqual(got["prompt"], "Rin turns to Kai, then someone leaves.")
        self.assertEqual(reader.sample({"voice": "low", "sample": "行くぞ！"}), "行くぞ！ 行くぞ！ 行くぞ！")
        self.assertIn("You know my name", reader.sample({"voice": "", "sample": "Hi."}))

    def test_only_who_is_there(self):
        keys = {"C1": "Rin", "C2": "The Tall Man"}
        got = reader.shot({"drawn": "Rin raises her fist.", "happens": "Her fist hits the tall man's face. Her hair whips in the wind.", "who": ["C1"]}, keys)
        self.assertEqual(got["prompt"], "Her hair whips in the wind.")
        self.assertEqual(reader.shot({"drawn": "Rin raises her fist.", "happens": "C1 hits C2.", "who": ["C1"]}, keys)["prompt"], "Rin raises her fist.")
        self.assertEqual(reader.shot({"happens": "C1 hits C2.", "who": ["C1", "C2"]}, keys)["prompt"], "Rin hits The Tall Man.")

    def test_names_are_not_made_up(self):
        def name(text, **c):
            return reader.overview(json.dumps({"kind": "page", "text": text, "characters": [{"look": "red hair", **c}]}), set(), None)["cast"][0]["name"]
        self.assertEqual(name(["GET DOWN, RIN!"], name="Rin", nickname="The Red-Haired Girl"), "Rin")
        self.assertEqual(name(["GET DOWN!"], name="Rin", nickname="Red-Haired Fighter"), "The Red-Haired Fighter")
        self.assertEqual(name([], name="Rin", nickname="Girl with the Umbrella"), "Girl with the Umbrella")
        self.assertEqual(name(["ハヤテ、待て！"], name="Hayate", nickname="The Swordsman"), "Hayate")  # written in another script
        self.assertTrue(reader.described("The Red-Haired Fighter"))

    def test_long_talk(self):
        s = reader.shot({"name": "Talk", "happens": "He talks.", "who": ["C1"], "lines": [{"who": "C1", "words": "This is one more sentence. " * 8}, {"who": "C1", "words": "Done."}]}, {"C1": "Kai"})
        parts = reader.short_enough(s, 8, 0.2)
        self.assertGreater(len(parts), 1)
        self.assertEqual("".join(ln["words"] for p in parts for ln in p["lines"]).replace(" ", ""), ("This is one more sentence." * 8 + "Done.").replace(" ", ""))
        for p in parts:
            self.assertLess(sum(reader.seconds(ln["words"]) + 0.2 for ln in p["lines"]), 8)


class Plan(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        for name, at in (("ROOT", root), ("DATA", root / "data"), ("COMFY_DIR", root / "ComfyUI")):
            self.addCleanup(setattr, engine, name, getattr(engine, name))
            setattr(engine, name, at)
        (root / "ComfyUI" / "input").mkdir(parents=True)
        self.studio = engine.Studio()
        self.addCleanup(self.studio.db.close)
        self.asked = []

    def all(self, kind):
        return [self.studio.row(r) for r in self.studio.db.execute("select * from items where kind=? and deleted=0 order by rowid", (kind,))]

    async def read(self, im, answers, into=""):
        """answers: (words in the question, answer) pairs, or a list of answers to give one after the other."""
        self.studio.comfy_run = self.answering(answers)
        names = []
        for one in im if isinstance(im, list) else [im]:
            f = io.BytesIO()
            one.save(f, "PNG")
            names.append(await self.studio.rpc_upload(base64.b64encode(f.getvalue()).decode()))
        j = await self.studio.rpc_read(names, into)
        await self.studio.do(j)
        return self.studio.job(j["id"])

    def answering(self, answers):
        async def comfy_run(j, graph, want):
            self.assertEqual(want, "words")
            out = {}
            for k, node in graph.items():
                if node["class_type"] == "TextGenerateV2":
                    ask = node["inputs"]["prompt"]
                    self.asked.append((ask, sum(1 for x in node["inputs"] if x.startswith("images."))))
                    said = next(a for w, a in answers if w in ask)
                    said = said.pop(0) if isinstance(said, list) else said
                    said = said() if callable(said) else said
                    out["a" + k[1:]] = said if isinstance(said, str) else json.dumps(said)
                if node["class_type"] == "LoadImage":
                    self.assertTrue((engine.COMFY_DIR / "input" / node["inputs"]["image"]).is_file())
            return out
        return comfy_run

    async def test_page(self):
        j = await self.read(page(FOUR), [("fill in this JSON", OVERVIEW), ("Plan the animated shot", SHOT)])
        self.assertEqual(j["state"], "done", j.get("error"))
        self.assertEqual(j["count"], {"title": 1, "episode": 1, "voice": 2, "character": 2, "shot": 4, "line": 8})
        title, = self.all("title")
        self.assertEqual((title["data"]["name"], j["target"]), ("Night Post", title["id"]))
        rin, kai = self.all("character")
        self.assertEqual((rin["data"]["name"], rin["parent"]), ("Rin", title["id"]))
        self.assertTrue((engine.ROOT / rin["data"]["thumb"]).is_file())
        self.assertEqual(self.studio.item(rin["data"]["voice"])["data"], {"name": "Rin", "text": RIN["sample"], "gender": "female", "age": "young", "sound": "low", "extra": "dry"})
        self.assertEqual(self.all("episode")[0]["data"]["name"], "The letter")
        shots = self.all("shot")
        self.assertEqual([round(s["data"]["ratio"], 1) for s in shots], [2.4, 1.0, 1.0, 2.1])
        self.assertEqual((shots[0]["data"]["characters"], shots[0]["data"]["motion"], shots[0]["data"]["frames"]), ([rin["id"]], "calm", 73))
        first, second = self.all("line")[:2]
        self.assertEqual((first["data"]["text"], first["data"]["mood"], first["data"]["off"]), ("Delivery for Kai!", "calling", ""))
        self.assertEqual((second["data"]["character"], second["data"]["off"]), (kai["id"], "1"))
        waiting = [self.studio.jobrow(r)["kind"] for r in self.studio.db.execute("select * from jobs where state='queued' order by pos")]
        self.assertEqual(waiting, ["sample"] * 2 + ["line"] * 8)  # voices, then what they say; no renders
        self.assertEqual(list((engine.DATA / "uploads").iterdir()), [])
        self.assertEqual(list((engine.COMFY_DIR / "input").iterdir()), [])
        # take it back, and put it back again
        await self.studio.rpc_unread(j["id"])
        self.assertEqual([len(self.all(k)) for k in ("title", "character", "voice", "shot", "line")], [0] * 5)
        self.assertFalse(self.studio.db.execute("select 1 from jobs where state='queued'").fetchone())
        await self.studio.rpc_unread(j["id"], restore=True)
        self.assertEqual([len(self.all(k)) for k in ("title", "character", "voice", "shot", "line")], [1, 2, 2, 4, 8])

    async def test_known_character(self):
        await self.read(page(FOUR), [("fill in this JSON", OVERVIEW), ("Plan the animated shot", SHOT)])
        title, (rin, kai) = self.all("title")[0], self.all("character")
        mine = await self.studio.rpc_add("title", None, {"name": "Mine"})
        keys = {c["data"]["name"]: k for k, c in self.studio.familiar("").items()}
        new = {**KAI, "name": "Mo", "look": "a boy with a kite"}
        again = {**OVERVIEW, "title": "Other", "episode": "Storm", "characters": [{**RIN, "same": keys["Rin"], "look": "changed"}, new]}
        shot = {**SHOT, "who": [keys["Rin"], "C1"], "lines": []}
        j = await self.read(page(FOUR[:2]), [("fill in this JSON", again), ("Plan the animated shot", shot)])
        self.assertEqual(j["state"], "done", j.get("error"))
        self.assertEqual((j["target"], j["count"]), (title["id"], {"voice": 1, "character": 1, "episode": 1, "shot": 2}))
        self.assertEqual(self.studio.item(rin["id"])["data"], rin["data"])  # what is already there stays as it is
        self.assertIn("same hair, face and clothes", self.asked[-3][0])
        self.assertEqual(self.asked[-3][1], 1 + 1)  # the upload, and the one known person with a picture
        mo = self.all("character")[-1]
        self.assertEqual(self.all("shot")[-1]["data"]["characters"], [rin["id"], mo["id"]])
        await self.studio.rpc_unread(j["id"])
        self.assertEqual([len(self.all(k)) for k in ("title", "episode", "character", "voice")], [2, 1, 2, 2])
        # sent to another title, a known person gets a place there but keeps the same voice
        j = await self.read(page(FOUR[:2]), [("fill in this JSON", {**again, "characters": [again["characters"][0]]}), ("Plan the animated shot", {**shot, "who": []})], into=mine["id"])
        self.assertEqual((j["state"], j["target"]), ("done", mine["id"]))
        self.assertEqual([c["data"]["name"] for c in self.studio.children(mine["id"], "character")], ["Rin"])

    async def test_same_title_twice(self):
        for _ in range(2):
            j = await self.read(page(FOUR[:2]), [("fill in this JSON", {**OVERVIEW, "characters": []}), ("Plan the animated shot", {**SHOT, "lines": []})])
        self.assertEqual([t["data"]["name"] for t in self.all("title")], ["Night Post", "Night Post 2"])  # a title the model made up says nothing about the story
        self.assertEqual(j["label"], "Night Post 2")

    async def test_learns_a_name(self):
        await self.read(page(FOUR[:2]), [("fill in this JSON", {**OVERVIEW, "characters": [{**RIN, "name": "The Woman"}, KAI]}), ("Plan the animated shot", {**SHOT, "lines": []})])
        woman, kai = self.all("character")
        keys = {c["data"]["name"]: k for k, c in self.studio.familiar("").items()}
        again = {**OVERVIEW, "characters": [{**RIN, "name": "Rin", "same": keys["The Woman"]}, {**KAI, "name": "The Old Man", "same": keys["Kai"]}]}
        j = await self.read(page(FOUR[:2]), [("fill in this JSON", again), ("Plan the animated shot", {**SHOT, "lines": []})])
        names = lambda: ([c["data"]["name"] for c in self.all("character")], [v["data"]["name"] for v in self.all("voice")])
        self.assertEqual(names(), (["Rin", "Kai"], ["Rin", "Kai"]))
        self.assertIn("Rin, a young woman", self.asked[-1][0])
        await self.studio.rpc_unread(j["id"])
        self.assertEqual(names(), (["The Woman", "Kai"], ["The Woman", "Kai"]))
        await self.studio.rpc_unread(j["id"], restore=True)
        self.assertEqual(names(), (["Rin", "Kai"], ["Rin", "Kai"]))

    async def test_voice_for_someone_known(self):
        title = await self.studio.rpc_add("title", None, {"name": "Mine"})
        rin = await self.studio.rpc_add("character", title["id"], {"name": "Rin", "look": "red hair"})
        j = await self.read(page(FOUR[:2]), [("fill in this JSON", {**OVERVIEW, "characters": [{**RIN, "same": "K1"}]}), ("Plan the animated shot", {**SHOT, "who": ["K1"], "lines": []})])
        self.assertEqual((j["target"], j["count"]), (title["id"], {"voice": 1, "episode": 1, "shot": 2}))
        voice, = self.all("voice")
        self.assertEqual(self.studio.item(rin["id"])["data"], {"name": "Rin", "look": "red hair", "voice": voice["id"]})
        await self.studio.rpc_unread(j["id"])
        self.assertEqual((self.studio.item(rin["id"])["data"]["voice"], self.all("voice")), ("", []))

    async def test_stop(self):
        def answer():
            self.studio.cancel_now = True  # pressed while the first answer was being worked out
            return OVERVIEW
        j = await self.read(page(FOUR), [("fill in this JSON", [answer]), ("Plan the animated shot", SHOT)])
        self.assertEqual((j["state"], self.all("title")), ("cancelled", []))

    async def test_sheet(self):
        opening = {"episode": "Arrivals", "synopsis": "They meet.", "shots": [{"name": "Rin", "who": ["C1"], "draw": "Close-up of a red-haired woman", "happens": "She smiles.", "lines": [{"who": "C1", "words": "Hi."}]}, {"who": ["C2"], "draw": "A bearded man at a door", "happens": "He nods."}, {"name": "nothing drawn"}]}
        j = await self.read(page([], (1200, 800)), [("fill in this JSON", {**OVERVIEW, "kind": "sheet"}), ("character sheet for the story", opening)])
        self.assertEqual(j["state"], "done", j.get("error"))
        self.assertEqual(self.all("episode")[0]["data"]["name"], "Arrivals")
        self.assertEqual([(s["data"]["draw"], "image" in s["data"]) for s in self.all("shot")], [("Close-up of a red-haired woman", False), ("A bearded man at a door", False)])

    async def test_sheet_names_people_from_the_page(self):
        stranger = {**RIN, "name": "The Courier", "notes": ""}
        sheet = {**OVERVIEW, "kind": "sheet", "title": "", "characters": [{**RIN, "same": "C1"}]}
        j = await self.read([page(FOUR[:1] + FOUR[3:]), page([], (1200, 800))], [("fill in this JSON", [{**OVERVIEW, "characters": [stranger]}, sheet]), ("Plan the animated shot", {**SHOT, "lines": []})])
        self.assertEqual(j["state"], "done", j.get("error"))
        self.assertEqual([(c["data"]["name"], c["data"]["notes"]) for c in self.all("character")], [("Rin", "A courier.")])
        self.assertEqual(len(self.all("shot")), 2)

    async def test_unusable_answers(self):
        j = await self.read(page(FOUR), [("fill in this JSON", ["I can't tell.", OVERVIEW]), ("Plan the animated shot", [SHOT, "?", SHOT, SHOT, "??"])])
        self.assertEqual(j["state"], "done", j.get("error"))
        self.assertEqual([s["data"]["prompt"] for s in self.all("shot")], ["She knocks and steps back.", "She brings him a letter."] + ["She knocks and steps back."] * 2)
        j = await self.read(page(FOUR), [("fill in this JSON", "I can't tell.")])
        self.assertEqual((j["state"], len(self.all("title"))), ("failed", 1))
        self.assertIn("couldn't be read", j["error"])
        self.assertEqual(len(list((engine.DATA / "uploads").iterdir())), 2)  # kept, so Try again works

    async def test_refused(self):
        bad = {**OVERVIEW, "characters": [{**RIN, "look": "a teenage girl, naked"}]}
        j = await self.read(page(FOUR), [("fill in this JSON", bad)])
        self.assertEqual((j["state"], self.all("title"), self.all("character")), ("failed", [], []))
        for wrong in ([], ["../../x"], ["0" * 12]):
            with self.assertRaises(engine.Problem):
                await self.studio.rpc_read(wrong)
        with self.assertRaises(engine.Problem):
            await self.studio.rpc_upload(base64.b64encode(b"not a picture").decode())

    async def test_goes_before_renders(self):
        for n in range(3):
            self.studio.queue("clip", f"shot{n}")
        f = io.BytesIO()
        page(FOUR).save(f, "PNG")
        for n in range(2):
            await self.studio.rpc_read([await self.studio.rpc_upload(base64.b64encode(f.getvalue()).decode())])
        order = [r["kind"] for r in self.studio.db.execute("select kind from jobs where state='queued' order by pos")]
        self.assertEqual(order, ["read", "read", "clip", "clip", "clip"])

    async def test_clear_history(self):
        def at(kind, state, **more):
            return self.studio.save_job(self.studio.queue(kind, f"{kind}-{state}"), state=state, **more)
        done, failed = at("clip", "done", finished=5.5, frames=73, mp=1, took=60), at("read", "failed", finished=6, pictures=["a" * 12])
        waiting, called_off = at("clip", "queued"), at("panel", "cancelled")
        cleared = lambda: {j["id"] for j in (self.studio.jobrow(r) for r in self.studio.db.execute("select * from jobs")) if j.get("cleared")}
        order = [r["id"] for r in self.studio.db.execute("select id from jobs order by rowid")]
        when = await self.studio.rpc_clear()
        self.assertEqual(cleared(), {done["id"], failed["id"]})  # not what is waiting, nor what was never in the list
        self.assertEqual([r["id"] for r in self.studio.db.execute("select id from jobs order by rowid")], order)
        self.assertEqual({**self.studio.job(done["id"]), "cleared": None}, {**done, "cleared": None})  # the time estimates still need it
        with self.assertRaises(engine.Problem):
            await self.studio.rpc_clear()
        later = at("line", "done", finished=9)
        await self.studio.rpc_clear()
        await self.studio.rpc_clear(undo=when)  # only what was cleared at that moment comes back
        self.assertEqual(cleared(), {later["id"]})
        self.assertEqual((waiting["state"], called_off["state"]), ("queued", "cancelled"))
        left = engine.DATA / "uploads" / ("a" * 12 + ".jpg")  # its picture is kept for Try again, until the history is cleared
        left.write_bytes(b"x")
        engine.Studio().db.close()
        self.assertTrue(left.is_file())
        await self.studio.rpc_clear()
        engine.Studio().db.close()
        self.assertFalse(left.is_file())

    # ---- explained out loud -----------------------------------------------------------------
    async def cast(self):
        title = await self.studio.rpc_add("title", None, {"name": "Bakery"})
        mira = await self.studio.rpc_add("character", title["id"], {"name": "Mira", "look": "a young woman in a white apron"})
        ken = await self.studio.rpc_add("character", title["id"], {"name": "Ken", "look": "a tall man in a raincoat"})
        return await self.studio.rpc_add("episode", title["id"], {"name": "One"}), mira, ken

    async def tell(self, id, said, *answers):
        self.studio.comfy_run = self.answering([("The director says", list(answers))])
        j = await self.studio.rpc_tell(id, said)
        await self.studio.do(j)
        return self.studio.job(j["id"])

    async def test_told_shot(self):
        ep, mira, ken = await self.cast()
        shot = await self.studio.rpc_add("shot", ep["id"], {"frames": 73, "sound": "a ticking clock"})
        j = await self.tell(shot["id"], TOLD_WORDS, TOLD)
        self.assertEqual((j["state"], j["count"]), ("done", {"line": 2}), j.get("error"))
        d = self.studio.item(shot["id"])["data"]
        self.assertEqual(d["prompt"], "Mira kneads dough behind the counter. Ken walks in, soaking wet.\nClose-up: Ken lowers his eyes.")
        self.assertEqual((d["camera"], d["light"], d["motion"], d["characters"], d["name"]), ("Slow push in on her face", "Night, warm oven light", "calm", [mira["id"], ken["id"]], "Closing time"))
        self.assertEqual(d["sound"], "a ticking clock")  # nothing was said about it, so it stays
        lines = [(x["data"]["character"], x["data"]["mood"], x["data"]["text"], x["data"]["off"]) for x in self.all("line")]
        self.assertEqual(lines, [(mira["id"], "surprised", "We are closed.", ""), (ken["id"], "whispering", "Please, just one loaf.", "")])  # the third was never said
        self.assertIn("a ticking clock", self.asked[0][0])
        await self.studio.rpc_unread(j["id"])
        self.assertEqual({k: v for k, v in self.studio.item(shot["id"])["data"].items() if v}, {"frames": 73, "sound": "a ticking clock"})
        self.assertEqual(self.all("line"), [])
        await self.studio.rpc_unread(j["id"], restore=True)
        self.assertEqual((self.studio.item(shot["id"])["data"]["prompt"], len(self.all("line"))), (d["prompt"], 2))
        await self.tell(shot["id"], TOLD_WORDS, TOLD)  # said again: the lines are there already
        self.assertEqual(len(self.all("line")), 2)

    async def test_told_shots(self):
        ep, mira, ken = await self.cast()
        await self.studio.rpc_add("shot", ep["id"], {"name": "First"})
        fly = {"name": "Dawn", "who": [], "happens": ["The camera flies over the roofs."], "camera": "Flying over the roofs", "movement": "calm", "seconds": 5, "lines": [], "draw": "Roofs at dawn"}
        j = await self.tell(ep["id"], "First the roofs at dawn, five seconds. " + TOLD_WORDS, {"shots": [fly, TOLD]})
        self.assertEqual((j["state"], j["count"]), ("done", {"shot": 2, "line": 2}), j.get("error"))
        shots = self.all("shot")
        self.assertEqual([s["data"]["name"] for s in shots], ["First", "Dawn", "Closing time"])
        self.assertEqual((shots[1]["data"]["prompt"], shots[1]["data"]["frames"]), ("The camera flies over the roofs.", 124))
        await self.studio.rpc_unread(j["id"])
        self.assertEqual([s["data"]["name"] for s in self.all("shot")], ["First"])

    async def test_told_twice_and_badly(self):
        ep, *_ = await self.cast()
        shot = await self.studio.rpc_add("shot", ep["id"], {})
        a, b = await self.studio.rpc_tell(shot["id"], "Mira waves."), await self.studio.rpc_tell(shot["id"], "Then she sits down.")
        self.assertEqual((a["id"], b["said"]), (b["id"], "Mira waves. Then she sits down."))
        await self.studio.rpc_cancel(a["id"])
        for said in ("", "a naked schoolgirl"):
            with self.assertRaises(engine.Problem):
                await self.studio.rpc_tell(shot["id"], said)
        j = await self.tell(shot["id"], "Mira waves.", "Sorry?", "I can't.")
        self.assertEqual((j["state"], self.studio.item(shot["id"])["data"]), ("failed", {}))

    def test_what_was_really_said(self):
        self.assertEqual(reader.only_moves(["He slams his sword down.", "Hayate shouts, this ends now!"], [{"words": "This ends now!"}]), (["He slams his sword down."], ""))
        self.assertEqual(reader.only_moves(["Mira sits.", "The camera stays still."], []), (["Mira sits."], "The camera stays still."))
        self.assertEqual(reader.only_moves(["Mira asks Ken to sit down."], [{"words": "We are closed."}]), (["Mira asks Ken to sit down."], ""))
        self.assertEqual(reader.only_moves(["Ken falls. Mira turns.", "Mira turns."], []), (["Ken falls. Mira turns."], ""))
        self.assertEqual(reader.only_moves(["Mira turns around and shouts, 'Ken, are you okay?' She runs."], [{"words": "ケン、大丈夫"}]), (["Mira turns around and shouts. She runs."], ""))
        for many in (False, True):
            self.assertEqual([reader.ask_told([], x, many=many).count('{"english":') for x in ("मीरा आटा गूंध रही है", "ケンが走る", "Zoë opens the café")], [1, 1, 0])
        for words, english, kept in (("दुकान बंद है", "", 1), ("The shop is closed", "She says, the shop is closed.", 1), ("I have waited for ten long years", "She says, the shop is closed.", 0)):
            got = reader.told(json.dumps({"english": english, "happens": ["Mira turns."], "who": ["C1"], "lines": [{"who": "C1", "words": words}]}), {"C1": "Mira"}, "मीरा कहती है, दुकान बंद है।")
            self.assertEqual(len(got["lines"]), kept, words)
        for words, said, off in (("They found me", "He trips. He thinks, they found me.", True), ("Long ago", "The narrator says, long ago", True), ("no", "He thinks hard and then says, no", False)):
            self.assertEqual(reader.unseen(words, said), off, said)

    async def test_hints_for_the_listener(self):
        ep, *_ = await self.cast()
        await self.studio.rpc_add("character", ep["parent"], {"name": "凛"})
        at = {"view": "episode", "id": ep["id"]}
        self.assertEqual(self.studio.hints(at, True), "Mira, Ken, 凛.")
        self.assertEqual(self.studio.hints(at, True, "hi"), "凛.")  # names in our letters make it write Hindi in our letters too
        self.assertIn("Render this shot.", self.studio.hints(at, False))
        self.assertIn("Bakery", self.studio.hints(at, False))

    async def test_later_angles_keep_the_style(self):
        ep, mira, _ = await self.cast()
        for name, colour in (("ink.png", "white"), ("paint.png", "red")):
            Image.new("RGB", (64, 64), colour).save(engine.ROOT / name)
        for image, full, words in (("ink.png", False, "without any colour"), ("paint.png", False, "colours as <Picture 1>."), ("ink.png", True, "new angle. "), ("", False, "new angle. ")):
            shot = await self.studio.rpc_add("shot", ep["id"], {"prompt": "She turns.\nShe runs.", "image": image, "characters": [mira["id"]]})
            later = self.studio.prompt_for(shot, 124, (), full).partition("[Shot 2]")[2]
            self.assertIn(words, later, (image, full))

    # ---- voices --------------------------------------------------------------------------------
    async def test_new_mood_is_spoken_again(self):
        ep, mira, _ = await self.cast()
        voice = await self.studio.rpc_add("voice", None, {"name": "V", "gender": "female", "age": "child", "audio": "v.wav", "transcript": "Hello."})
        (engine.ROOT / "v.wav").write_bytes(b"x")
        self.studio.patch(mira["id"], {"voice": voice["id"]})
        shot = await self.studio.rpc_add("shot", ep["id"], {})
        line = await self.studio.rpc_add("line", shot["id"], {"character": mira["id"], "text": "Hello.", "mood": "happy", "audio": "v.wav", "spoken": "Hello."})
        self.assertEqual(self.studio.unspoken(shot), [])  # spoken by an older version, which didn't note the mood
        self.studio.patch(line["id"], {"spokenMood": "happy"})
        self.assertEqual(self.studio.unspoken(shot), [])
        self.studio.patch(line["id"], {"mood": "sad"})
        self.assertEqual([x["id"] for x in self.studio.unspoken(shot)], [line["id"]])
        self.studio.patch(line["id"], {"text": "I am naked."})  # a child's voice is never given words like these
        with self.assertRaises(engine.Problem):
            await self.studio.say(self.studio.queue("line", line["id"]), line["id"])


if __name__ == "__main__":
    unittest.main()
