![Drama Studio](studio/icon/cover.png)

# Drama Studio

Turn manga panels into an animated drama, on your own computer. Drop in a manga page or a character sheet and the app plans the title, episode, shots, characters and voices from it, or plan them yourself. Then watch each panel become a moving shot with speech and matching lips. You can also explain a shot out loud, and tell the app what to do. Then play or save a whole episode as one video.

It is free and needs no account. After the first setup it works offline, and your pictures and stories never leave your computer. When you are online, it only asks GitHub whether a newer version was released.

> [!IMPORTANT]
> **Not for use in the European Union, the United Kingdom, South Korea or the United States.** The video model, MiniMax H3, isn't licensed there, and that includes showing the videos it makes. The voice model is for **non-commercial use only**. See [the rules](NOTICE.md).

## What you need

| | Mac | Windows |
|---|---|---|
| Computer | Apple chip (M1 or newer) | NVIDIA card, RTX 20 series or newer, 16 GB of its own memory or more |
| Memory | 24 GB or more | 32 GB or more |
| System | macOS 15 or newer | Windows 10 or 11, 64-bit, NVIDIA driver 580 or newer |
| Free disk space | 70 GB | 80 GB |

The setup screen checks all of this for you before it downloads anything.

**What has been tested:** the setup, voices, drawn panels, a finished shot with speech, and saving a video, on a Mac mini M6 with 24 GB. The Windows version **has not been tested yet**, so please [tell us](../../issues) how it goes.

## Start it

1. Press the green **Code** button above, then **Download ZIP**, and unzip it. Put the folder where it can stay, with a short path, and not in iCloud Drive, OneDrive or Dropbox. On Windows, `C:\DramaStudio` is a good place.
2. Open the starter:
   - **Mac:** double-click `Drama Studio (Mac).command`. The first time, macOS says it can't check the file. Open System Settings, Privacy & Security, scroll down and press **Open Anyway**. If macOS then asks whether Terminal or Drama Studio may open files in your Desktop, Documents or Downloads folder, press **Allow**: that is where you put the app.
   - **Windows:** double-click `Drama Studio (Windows).bat`. If Windows says it protected your PC, press **More info**, then **Run anyway**.
3. Press **Allow**. A setup screen opens. Read and tick the three rules, press **Allow**, then **Download prerequisites**.

The setup downloads about 59 GB on a Mac and 61 GB on Windows. At 100 Mbit/s that takes about an hour and twenty minutes. You can pause it, close the window or lose the connection: it carries on where it stopped. The studio opens by itself when everything is ready.

To start it like any other program from then on, open **About** in the app and press **Add a Drama Studio icon**, near the end. On a Mac that puts Drama Studio in the Applications folder in your home folder: find it with Spotlight, and keep it in the Dock if you like. It opens in its own window, not in a browser. If macOS asks whether it may open the folder it is in, press **Allow**.

Prefer the terminal? This also avoids the macOS warning:

```bash
git clone https://github.com/proteek-dev/drama-studio.git
cd drama-studio
./"Drama Studio (Mac).command"
```

## What the setup does

| Step | What it checks or downloads | Size |
|---|---|---|
| This computer | System, graphics, memory, free disk space | |
| Python | Its own copy of Python 3.13, inside this folder. Your own Python is left alone. | 23 MB |
| Libraries | The exact versions in [`requirements/`](requirements) | 1.1 GB on a Mac, 3.3 GB on Windows |
| ComfyUI | The program that runs the video models | 14 MB |
| Models | MiniMax H3, Qwen3-VL, Qwen3.5, SeedVR2, Fish Audio S2 Pro, Whisper and two add-ons | 57.6 GB |

It downloads one file at a time and compares each one's SHA-256 fingerprint before using it or starting the next. Nothing is installed outside this folder. To remove Drama Studio, delete the folder.

## Use it

Open **About** at the bottom left. It explains every feature and has a **Create the demo** button: two fighters, two voices, two episodes and eight shots, all made on your computer.

The quick way: on the **Rendering** screen, drop a manga panel, a page or a character sheet under **Start from a picture** and press **Start**. The app reads it, cuts pages into panels and plans everything from it. Check the plan, change what you like, then press **Render**.

Step by step: add a title, make voices, add characters, add an episode, drop your panels on it, say what moves in each shot, add the lines, and press **Render**. No artwork? Describe a panel and the app draws it.

**Voices and moods from lists.** Choose female or male, an age, one of 64 kinds of character, from shy beginner to dark lord, and how the voice sounds. Every line has a list of 95 moods. You can also write either in your own words.

**Talk to it.** Press **Speak**, or ⌘K on a Mac and Ctrl+K on Windows, and say what you want:

| You say | What happens |
|---|---|
| "Mira kneads dough at night. The door opens and Ken walks in, soaking wet. She says, we are closed. Slowly push in on her face." | With a shot open, the app plans it: action, camera, light, sound, who is in it, and the lines with their moods. |
| "Open shot 3", "Next episode", "Go to the voices" | It goes there. |
| "Make line one angry", "Set the length to five seconds", "Mira says: you came back" | It changes the shot. |
| "Make a voice for an old, raspy witch" | It makes the voice. |
| "Render this shot", "Pause the queue", "Play the episode" | It does it. It asks first before it removes anything. |

The microphone beside every text box writes down what you say there. The app understands commands in English. For explaining and dictating you can choose another language, though an explained shot keeps the most detail in English. What you say is understood on your own computer and isn't kept as a recording.

On the Mac mini M6 that it was built on, a 3 second shot takes about 5 minutes and a 5 second shot about 8. Colouring a black and white panel adds about 3 minutes, once.

## Update it

When a new version is released, a notice appears at the top of the app. Press **Update now**, or **Later**: then it stays quiet for three days, and you can update any time in **About**. Nothing is updated without your press.

- **Your work stays.** An update replaces only the app's own files, about 1 MB. It never writes to your titles, clips, voices, queue or models.
- **It waits for you.** A render that is running finishes first, and so does anything you are in the middle of. The rest of the queue goes on in the new version.
- **It goes back by itself.** If the new version doesn't open, the earlier one returns with everything as it was.
- **It tells you first** if the new version needs large downloads.

The app asks GitHub for the newest version when it opens and every six hours. That sends nothing about you or your work, and you can turn it off in **About**.

**From version 1.0.0**, which has no notice yet, or to do it by hand: quit Drama Studio, then download the new ZIP and unzip it.

- **Mac:** don't drag the files over in Finder. Its **Replace** button deletes the old `studio` folder, and your work is in there. Open Terminal instead, type `ditto` and a space, drag the new folder into the window, then the old one, and press Return. That adds the new files and leaves the rest alone.
- **Windows:** copy everything inside the new folder into the old one, and choose **Replace the files in the destination**.
- **If you used `git clone`:** run `git pull`.

Your work is in `studio/data` and `ComfyUI/output/studio`. Copy those two folders to back it up.

## If something goes wrong

| Problem | What helps |
|---|---|
| The setup stops | Press **Try again**. What has arrived is kept. |
| Something is missing or damaged | Open **About** and press **Check and repair prerequisites**, near the end. |
| A render runs out of memory | Close other apps, then try a shorter shot or Draft size. |
| No NVIDIA card is found | Install the newest driver from [nvidia.com](https://www.nvidia.com/drivers). |
| On a Mac, Drama Studio says it can't open its folder | System Settings, Privacy & Security, Files & Folders: allow Drama Studio. |
| Speaking doesn't work | Allow the microphone. On a Mac: System Settings, Privacy & Security, Microphone, then open Drama Studio again. On Windows: Settings, Privacy & security, Microphone, and the icon beside the address. |
| It doesn't start | Look in `studio/data/launch.log` and `studio/data/helper.log`, and [open an issue](../../issues) with the last lines. |

## For developers

- `studio/launch.py` opens the setup screen or the studio. `studio/prereqs.py` checks and downloads. `studio/engine.py` keeps the plan and runs one job at a time. `studio/machine.py` holds every difference between Mac and Windows, except the voices: `studio/speak.py` uses mlx-audio on a Mac and `studio/fish.py` (PyTorch) on Windows.
- `studio/listen.py` writes down what is said, with Whisper. `studio/command.py` decides what a command means, by rules and without a model, and `studio/reader.py` turns an explanation into a plan. `studio/choices.py` holds the lists of voices and moods.
- On a Mac the studio is shown by a small app of its own, [`studio/mac/window.swift`](studio/mac/window.swift). `studio/mac/window` is that file, built, so users need no developer tools. After changing it, build it again with the command at its top. On Windows the studio opens as an app window of Chrome, Edge or Brave.
- [`requirements.txt`](requirements.txt) lists what the app is built on, and [`requirements/`](requirements) the exact versions for each system. After changing them, run `python tools/make_prerequisites.py`.
- `python tests/test_downloads.py` tests the downloader, and `tests/test_voice.py` the voice commands and lists. `tests/test_reading.py`, run with the app's own Python, tests how a picture or an explanation becomes a plan. `tests/test_update.py` puts pretend releases in place in a temporary folder. `tests/first_run.py` plays through a new user's first day. GitHub runs all five on a fresh Windows machine for every change, without the video model. The Mac is tested by hand.
- `studio/update.py` finds and installs new versions. See below for how to release one.
- The app listens only on your own computer (127.0.0.1) and refuses requests from other websites.

### Release an update

Pushing to `main` tells nobody. People get the notice only when a release is published:

1. Put the new number in [`studio/version.txt`](studio/version.txt), such as `1.2.0`, merge to `main`, and wait for the check to pass.
2. On GitHub, open **Releases**, then **Draft a new release**. Create the tag `v1.2.0` on `main`.
3. Write the notes. Their first paragraph is shown in the notice, so say there what is new, in a sentence or two.
4. Keep **Set as the latest release** ticked and press **Publish release**.

A draft, a pre-release, a release that isn't the latest, and a tag that isn't a plain number such as `v1.2.0` are not offered to anyone. The app installs the source code of the tag, so nothing needs to be attached.

An update is installed by the version before it. Keep `--needs` and `--apply` in `studio/update.py`, and `--updated` in `studio/launch.py`, working the way they do now.

## Licence

The code is under the [MIT licence](LICENSE). The models and ComfyUI have their own licences: see [NOTICE.md](NOTICE.md).

Powered by MiniMax H3. **Built with Fish Audio.**
