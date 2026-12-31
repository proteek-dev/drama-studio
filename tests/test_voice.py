"""Checks the voice and mood dropdowns, spoken commands and shots explained out loud, with a stand-in for the models. Needs the app's own Python packages, but no models.

    runtime/python/bin/python3 tests/test_voice.py
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "studio"))
import choices  # noqa: E402
import command  # noqa: E402


def item(id, kind, parent=None, pos=1, **data):
    return {"id": id, "kind": kind, "parent": parent, "pos": pos, "data": data}


PLAN = [
    item("t1", "title", name="Night Post"), item("t2", "title", pos=2, name="Rooftop Duel"),
    item("e1", "episode", "t1", 1, name="The Letter"), item("e2", "episode", "t1", 2, name="The Storm"), item("e9", "episode", "t2", 1, name="First blood"),
    item("s1", "shot", "e1", 1, name="At the door", characters=["c1"]), item("s2", "shot", "e1", 2), item("s3", "shot", "e1", 3), item("s4", "shot", "e2", 1),
    item("c1", "character", "t1", 1, name="Rin", voice="v1"), item("c2", "character", "t1", 2, name="Hayate"), item("c3", "character", "t2", 1, name="Mira"),
    item("l1", "line", "s1", 1, character="c1", text="Wait!", audio="a.wav"), item("l2", "line", "s1", 2, character="c2", text="No."),
    item("v1", "voice", name="Rin, dry", audio="v.wav"), item("v2", "voice", pos=2, name="Baba"),
]


def said(text, view="shot", id="s1", **here):
    if view in ("studio", "voices", "about"):
        id = None
    return command.understand(text, {"view": view, "id": id, **here}, PLAN)


class Choices(unittest.TestCase):
    def test_lists(self):
        keys = [k for _, items in choices.ROLES for k, *_ in items]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(len(choices.MOOD), len(set(choices.MOOD)))
        self.assertTrue(set(choices.ALSO) <= set(keys))
        self.assertTrue(set(choices.MEANS) <= set(choices.MOOD))
        self.assertEqual(set(choices.PERSON) - {""}, {k for k, _ in choices.AGES})
        for k, (_, _, line) in choices.ROLE.items():
            self.assertTrue(75 < len(line) < 125, f"{k}: a voice needs a sample of the right length")
            self.assertNotIn("[", line)

    def test_direction(self):
        self.assertEqual(choices.direction({}), "")
        self.assertEqual(choices.direction({"gender": "male", "age": "old", "sound": "raspy", "extra": "[slow]"}), "raspy elderly male voice, slow")
        self.assertEqual(choices.direction({"role": "robot"}), "flat, mechanical robot")
        self.assertEqual(choices.direction({"gender": "nonsense", "age": "x", "role": "y", "sound": "z"}), "voice")

    def test_script(self):
        by_hand = "[low male voice, steady] I trained here."
        self.assertEqual(choices.script({"text": by_hand}), by_hand)  # voices from before the dropdowns stay as they were
        self.assertEqual(choices.script({"text": by_hand, "gender": "female"}), "[female voice] I trained here.")
        self.assertEqual(choices.script({"text": "[whispering] Hush.", "gender": "female"}), "[female voice] [whispering] Hush.")
        self.assertIn("Raise the sails", choices.script({"role": "pirate"}))  # no sample line written: a fitting one
        self.assertEqual(choices.sample({}), choices.LINES[""])

    def test_guess(self):
        for text, want in {
            "low male voice, steady": {"gender": "male", "sound": "low", "extra": "steady"},
            "bright young female voice, confident": {"gender": "female", "age": "young", "sound": "bright", "extra": "confident"},
            "an old man, a villain, with a raspy sound": {"gender": "male", "age": "old", "role": "mastermind", "sound": "raspy", "extra": ""},
            "a little girl": {"gender": "female", "age": "child", "extra": ""}, "16 year old boy": {"gender": "male", "age": "teen", "extra": ""}, "a very old witch": {"gender": "female", "age": "ancient", "role": "witch", "extra": ""},
            "a 70 year old woman": {"gender": "female", "age": "old", "extra": ""}, "": {"extra": ""},
        }.items():
            self.assertEqual(choices.guess(text), want, text)
        self.assertEqual(choices.guess("gruff, calm", "a young man in a quiet coat"), {"gender": "male", "age": "young", "sound": "raspy", "extra": "calm"})  # the rest comes from the looks

    def test_mood(self):
        for text, want in {"Calm": "calm", "angrily": "angry", "whispers": "whispering", "an evil laugh": "laughing cruelly", "very sad": "sad", "out of breath": "out of breath", "gruff": "", "": ""}.items():
            self.assertEqual(choices.mood(text), want, text)


class Commands(unittest.TestCase):
    def step(self, text, *where, **here):
        out = said(text, *where, **here)
        self.assertIn("steps", out, f"{text}: {out}")
        self.assertEqual(len(out["steps"]), 1, text)
        return out["steps"][0]

    def test_moving(self):
        for text, to in {
            "Open episode 2.": "#episode-e2", "go to shot three": "#shot-s3", "Next shot.": "#shot-s2", "Open the third shot": "#shot-s3", "the next one": "#shot-s2", "Show me the last shot": "#shot-s3", "open shot 1 of episode 2": "#shot-s4",
            "Open voices": "#voices", "Could you please go to the rendering screen?": "#studio", "Take me to the home page": "#studio", "open characters": "#characters-t1", "Show the characters.": "#characters-t1", "open help": "#about",
            "Open Night Post": "#title-t1", "open the storm": "#episode-e2", "Open Rooftop Dual": "#title-t2", "open Hayato": "#characters-t1", "Go back.": "#episode-e1", "Go to the title": "#title-t1", "open this episode": "#episode-e1",
        }.items():
            s = self.step(text)
            self.assertEqual((s["do"], s["to"]), ("go", to), text)
        self.assertIn("last shot", said("next shot", "shot", "s3")["lost"])
        self.assertIn("no shot 9", said("open shot nine")["lost"])
        self.assertIn("lost", said("open the character Zoltan"))

    def test_rendering(self):
        for text, want in {
            "Render this shot.": ("render", "s1"), "render it": ("render", "s1"), "Render another take": ("render", "s1"), "Render shot 2": ("render", "s2"), "render": ("render", "s1"), "make another take": ("render", "s1"), "Animate this scene": ("render", "s1"),
            "Render all shots": ("all", "e1"), "render everything": ("all", "e1"), "Render the whole episode": ("all", "e1"), "render episode two": ("all", "e2"), "Sharpen it": ("sharpen", "s1"), "Draw the panel": ("draw", "s1"),
        }.items():
            s = self.step(text)
            self.assertEqual((s["do"], s["id"]), want, text)
        for text, want in {"Pause the queue": ("pause", True), "Resume rendering": ("pause", False), "Stop rendering": ("stop", None), "cancel it": ("stop", None), "Stop.": ("stop", None)}.items():
            s = self.step(text, "studio")
            self.assertEqual((s["do"], s.get("on")), want, text)
        for text in ("Clear all history", "clear the history", "Clear the finished list", "Delete all finished jobs", "Empty the render history"):
            self.assertEqual(self.step(text, "studio")["do"], "clear", text)
        self.assertIn("lost", said("render this shot", "studio"))

    def test_playing(self):
        for text, want in {"Play this episode": ("film", "e1"), "play the whole title": ("film", "t1"), "play it": ("take", "s1"), "Watch episode 2": ("film", "e2"), "Download this episode": ("save", "e1"), "save the video": ("save", "e1")}.items():
            s = self.step(text)
            self.assertEqual((s["do"], s["id"]), want, text)
        self.assertEqual(self.step("play line 1")["path"], "a.wav")
        self.assertEqual(self.step("Play Rin")["path"], "v.wav")
        self.assertIn("no sound", said("play Baba", "voices")["lost"])
        self.assertEqual(self.step("stop playing")["do"], "quiet")

    def test_adding(self):
        s = self.step("Add an episode called The Long Night.", "title", "t1")
        self.assertEqual((s["kind"], s["parent"], s["data"]), ("episode", "t1", {"name": "The Long Night"}))
        s = self.step("Create a new title called Night and Day", "studio")
        self.assertEqual((s["kind"], s["parent"], s["data"]), ("title", None, {"name": "Night and Day"}))
        s = self.step("add a shot", "episode", "e1")
        self.assertEqual((s["kind"], s["parent"], s.get("tell")), ("shot", "e1", None))
        self.assertEqual(self.step("Add a shot where Rin opens the letter in the rain", "episode", "e1")["tell"], "Rin opens the letter in the rain")
        s = self.step("Add a character named Kenji with short black hair and a school blazer.", "characters", "t1")
        self.assertEqual((s["kind"], s["parent"], s["data"]), ("character", "t1", {"name": "Kenji", "look": "Short black hair and a school blazer"}))
        s = self.step("Make a voice of an old man, a villain, with a raspy sound.", "voices")
        self.assertEqual((s["kind"], s["then"], s["data"]), ("voice", "sample", {"gender": "male", "age": "old", "role": "mastermind", "sound": "raspy", "name": "Raspy old mastermind"}))
        self.assertEqual(self.step("Make a voice of an old man. A villain. With a raspy sound.", "voices")["data"]["role"], "mastermind")  # the way Whisper may write it
        s = self.step("Create a soft female voice called Yuki", "voices")
        self.assertEqual(s["data"], {"name": "Yuki", "gender": "female", "sound": "soft"})
        self.assertEqual(self.step("add a voice", "voices")["then"], None)

    def test_lines(self):
        for text, data in {
            "Add a line for Rin: Wait for me!": {"character": "c1", "text": "Wait for me!"}, "Add a line for Hayate. You will never catch me.": {"character": "c2", "text": "You will never catch me."}, "add a line for Hayate, you will never catch me": {"character": "c2", "text": "You will never catch me."},
            "Add a line": {"character": "c1", "text": ""}, "add a line for Hayate": {"character": "c2", "text": ""}, "Make Hayate shout stop right there": {"character": "c2", "text": "Stop right there.", "mood": "shouting"},
            'Rin says, "Wait for me, and don\'t run!"': {"character": "c1", "text": "Wait for me, and don't run!"}, "Rin whispers: come and find me": {"character": "c1", "text": "Come and find me.", "mood": "whispering"}, "Add a line for Rin saying I am here": {"character": "c1", "text": "I am here."},
        }.items():
            s = self.step(text)
            self.assertEqual((s["do"], s["kind"], s["parent"], s["data"]), ("add", "line", "s1", data), text)
        self.assertIn("Zoltan", said("add a line for Zoltan: hello there")["lost"])
        for text, want in {"Make line 1 angry": ("l1", "angry"), "Make it whispering": ("l2", "whispering"), "Set the mood to out of breath": ("l2", "out of breath"), "set the mood of line one to sad": ("l1", "sad"), "make Rin's line furious": ("l1", "furious"), "Make Hayate sound scared": ("l2", "scared"),
                           "mood: grumpy": ("l2", "grumpy"), "change the last line to crying": ("l2", "crying"), "make the line more excited": ("l2", "excited")}.items():
            s = self.step(text)
            self.assertEqual((s["do"], s["id"], s["data"]), ("set", want[0], {"mood": want[1]}), text)
        self.assertEqual(self.step("make it angry", line="l1")["id"], "l1")  # the line that was touched last
        self.assertEqual((self.step("Speak it")["id"], self.step("speak line 1")["id"], len(said("speak all lines")["steps"])), ("l2", "l1", 2))
        self.assertEqual(self.step("wait 2 seconds before line 1"), {"do": "set", "id": "l1", "data": {"wait": 2}, "say": "2 seconds of pause before line 1."})
        self.assertEqual(self.step("pause for one and a half seconds")["data"], {"wait": 1.5})

    def test_shot_fields(self):
        for text, data in {
            "Camera: slow push in on her face": {"camera": "Slow push in on her face"}, "set the camera to follow her from behind": {"camera": "Follow her from behind"}, "Sound: rain and a distant train.": {"sound": "Rain and a distant train"},
            "Make it 5 seconds long": {"frames": 124}, "make this shot three seconds": {"frames": 73}, "Set the length to 2 seconds": {"frames": 56}, "movement action": {"motion": "action"}, "make it calm": {"motion": "calm"}, "Set the movement to lively": {"motion": "lively"},
            "use draft size": {"size": "draft"}, "Size large": {"size": "large"}, "call it The Chase": {"name": "The Chase"}, "Rename this shot to Night and Day": {"name": "Night and Day"}, "light: deep blue night": {"light": "Deep blue night"}, "What happens: Rin turns, and then she runs.": {"prompt": "Rin turns, and then she runs"},
        }.items():
            s = self.step(text, line=None) if text != "make it calm" else self.step(text, "shot", "s2")
            self.assertEqual((s["do"], s["data"]), ("set", data), text)
        s = self.step("Put Hayate in this shot")
        self.assertEqual((s["do"], s["who"], s["on"]), ("who", "c2", True))
        self.assertEqual(self.step("Take Rin out of the shot")["on"], False)
        several = said("Set the camera to slow push in, make it 4 seconds long and render it")
        self.assertEqual([s["do"] for s in several["steps"]], ["set", "set", "render"])

    def test_title_fields(self):
        for text, data in {"Use full colour": {"colour": "full"}, "black and white": {"colour": ""}, "Set the shape to 16 by 9": {"shape": "16:9"}, "make it widescreen": {"shape": "16:9"}, "make it square": {"shape": "1:1"}, "The story is about a courier who can't read": {"logline": "A courier who can't read."}}.items():
            self.assertEqual(self.step(text, "title", "t1")["data"], data, text)

    def test_voices(self):
        for text, id, data in [("Make Baba an old woman", "v2", {"gender": "female", "age": "old"}), ("make it raspy", "v1", {"sound": "raspy"}), ("a young man, husky", "v1", {"gender": "male", "age": "young", "sound": "husky"}), ("Make Baba sound like a pirate", "v2", {"role": "pirate"})]:
            s = self.step(text, "voices", voice="v1")
            self.assertEqual((s["do"], s["id"], s["data"]), ("set", id, data), text)
        self.assertEqual((self.step("make a different voice for Baba", "voices")["do"], self.step("try it again", "voices", voice="v2")["id"]), ("sample", "v2"))
        self.assertEqual(self.step("Give Hayate the voice of Baba", "characters", "t1"), {"do": "set", "id": "c2", "data": {"voice": "v2"}, "say": "Hayate now has the voice “Baba”."})

    def test_removing(self):
        for text, id in {"Remove this shot": "s1", "delete line 2": "l2", "Remove the character Hayate": "c2", "delete episode 2": "e2", "remove it": "s1"}.items():
            s = self.step(text)
            self.assertEqual((s["do"], s["id"], s["ask"][:7]), ("remove", id, "Remove "), text)  # always asks first
        self.assertIn("lost", said("remove Zoltan"))

    def test_descriptions(self):
        """What isn't a command is a description of the shot, or of the next shots."""
        for text in ("Rin runs across the rooftop and jumps over the gap. The camera follows her from behind.", "Camera slow push in. Rin turns around and draws her sword.", "Rin says wait for me and jumps over the gap", "She opens the letter, reads it and starts to cry.",
                     "Hayate shouts at her angrily while the rain gets heavier", "リンは屋上を走って大きくジャンプします。", "It is night and the two of them stand on the roof, then Rin attacks"):
            self.assertEqual(said(text), {"tell": text, "id": "s1"}, text)
            self.assertEqual(said(text, "episode", "e1").get("id"), "e1", text)
        for text in ("banana", "Rin runs across the rooftop and jumps over the gap."):
            self.assertIn("try", said(text, "studio"))
        self.assertIsNone(command.Understand("", {}, PLAN).steps())


class Suggestions(unittest.TestCase):
    def test_real_names(self):
        ask = lambda said, here, items=PLAN: command.understand(said, here, items)
        self.assertEqual(ask("blah", {"view": "voices"}, [])["try"], ["Make a voice of an old man, a villain, raspy"])
        mine = [item("t", "title", name="Bakery"), item("c", "character", "t", name="Mira"), item("v", "voice", name="Old witch"), item("e", "episode", "t"), item("s", "shot", "e")]
        self.assertIn("Give Mira the voice of Old witch", ask("blah", {"view": "characters", "id": "t"}, mine)["try"])
        self.assertIn("Add a line for Mira: Wait for me!", ask("blah", {"view": "shot", "id": "s"}, mine)["try"])
        self.assertIn("Add a character named Rin with short red hair", ask("blah", {"view": "characters", "id": "t"}, mine)["try"])
        for said in ("Set the size to draft and render this shot", "Make it 5 seconds long", "Add a line"):
            self.assertIn("for a shot", ask(said, {"view": "voices"})["lost"], said)
        self.assertNotIn("for a shot", ask("blah blah", {"view": "voices"})["lost"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
