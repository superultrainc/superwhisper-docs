#!/usr/bin/env python3
"""Seed and remove fictional demo data for docs screenshots.

  scripts/demo-data.py seed      write demo meetings, dictations, modes, vocabulary
  scripts/demo-data.py status    list what seed created and whether it exists
  scripts/demo-data.py remove    delete exactly what seed created

Target: the app folder of the Xcode debug build (com.superduper.superwhisper.debug),
which "fresh user" mode in the Debug view points at a temp folder. Override with
--app-folder DIR. It refuses the real ~/Documents folder, so it never mixes demo
data into a real profile.

Quit Superwhisper before seed and remove. The app rewrites settings.json, so a
running app would drop the seeded modes and vocabulary.

The manifest sits in the target folder (.demo-data-manifest.json). `remove`
deletes only what it lists. Names, companies and content are invented. Audio is
macOS `say`, so no real voice is stored.
"""
import argparse, json, random, string, subprocess, sys, tempfile, uuid, wave, datetime as dt, shutil
from pathlib import Path

DEBUG_DOMAIN = "com.superduper.superwhisper.debug"
# Private Debug build of origin/main for docs shots (see watch-shots.py). Falls back to Xcode's DerivedData.
DEBUG_APP = next((a for a in [Path.home() / "Library/Caches/superwhisper-docs-build/dd/Build/Products/Debug/superwhisper.app",
                              *sorted(Path.home().glob("Library/Developer/Xcode/DerivedData/superwhisper-*/Build/Products/Debug/superwhisper.app"))]
                  if a.exists()), None)
REAL_ROOTS = {Path.home() / "Documents/superwhisper"}
NOW = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
ROOT = REC = MANIFEST = None  # set in main()

VOICES = ["Samantha", "Daniel", "Karen", "Moira", "Alex"]

# (title, days_ago, hour_utc, speakers, private note, [(speaker idx, line)], summary)
MEETINGS = [
 ("Weekly product sync", 0, 14, ["You", "Priya", "Jordan"],
  "Ask Jordan about the export format.",
  [(0, "Okay, let's start with the launch checklist. Where are we on the release notes?"),
   (1, "Release notes are drafted. I still need a screenshot for the new settings page."),
   (2, "I can get you that by end of day. The build is stable on my machine."),
   (0, "Good. Do we want to ship Thursday or hold until next week?"),
   (1, "Thursday works if QA signs off tomorrow."),
   (2, "QA is on track. One open bug in the export flow, but it has a workaround."),
   (0, "Then we ship Thursday. Priya, please send the announcement draft to me on Wednesday.")],
  "## Summary\nThe team reviewed launch readiness and agreed to ship on Thursday.\n\n## Decisions\n- Ship the release on Thursday.\n- Hold the export bug fix for the next patch.\n\n## Action items\n- [ ] Priya: send the announcement draft on Wednesday\n- [ ] Jordan: share the settings page screenshot today\n- [ ] You: confirm QA sign-off tomorrow\n"),
 ("Design review: onboarding", 1, 16, ["You", "Maya", "Sam"],
  "Maya prefers the shorter flow.",
  [(1, "I cut the onboarding from six steps to four. The permissions step now comes first."),
   (0, "That is cleaner. Does the microphone prompt still appear at the right moment?"),
   (1, "Yes, right after the welcome screen. People see why we need it before the system dialog."),
   (2, "Can we test it with five new users before we commit?"),
   (0, "Let's do that. Sam, can you recruit the testers?"),
   (2, "Sure. I will have five lined up by Friday.")],
  "## Summary\nMaya presented a four step onboarding flow. The group agreed to test it before shipping.\n\n## Decisions\n- Move the permissions step to the start of onboarding.\n- Run a five person test before committing.\n\n## Action items\n- [ ] Sam: recruit five testers by Friday\n- [ ] Maya: share the prototype link\n"),
 ("Customer call: Acme Dental", 2, 15, ["You", "Alex Rivera"],
  "Acme has 12 seats. Wants invoices by email.",
  [(1, "We are a small dental office, twelve people. We mostly dictate patient notes."),
   (0, "Thanks for walking me through that. Do you need the notes to stay on the device?"),
   (1, "Yes, that matters a lot. We would rather nothing leave the office."),
   (0, "Then local models are the right fit. I can show you how to set that up for the whole team."),
   (1, "That would help. We also need invoices sent by email each month."),
   (0, "I will send you both today.")],
  "## Summary\nAcme Dental has 12 seats and needs local-only transcription for patient notes.\n\n## Decisions\n- Use local models for all seats.\n\n## Action items\n- [ ] You: send the local model setup guide today\n- [ ] You: set up monthly invoices by email\n"),
 ("Quarterly planning", 4, 18, ["You", "Jordan", "Priya", "Sam"],
  "Budget cap is a draft until Monday.",
  [(0, "Let's pick the three priorities for next quarter."),
   (1, "Reliability first. Crash rate is the number customers notice most."),
   (2, "I would add faster onboarding. It drives activation."),
   (3, "And documentation. Support keeps answering the same five questions."),
   (0, "Agreed. Reliability, onboarding, docs. Anything we drop to make room?"),
   (1, "We can pause the widget experiment."),
   (0, "Done. I will write this up and share it.")],
  "## Summary\nThe team chose three priorities for next quarter and paused one experiment.\n\n## Decisions\n- Priorities are reliability, onboarding and documentation.\n- Pause the widget experiment.\n\n## Action items\n- [ ] You: write up the plan and share it\n- [ ] Jordan: set a crash rate target\n"),
 ("One on one with Sam", 6, 17, ["You", "Sam"],
  "Talk about the conference talk.",
  [(1, "I would like to move toward more design work next quarter."),
   (0, "That makes sense. What would help you get there?"),
   (1, "Owning the onboarding project would be a good start."),
   (0, "I will propose that in planning. Also, are you still thinking about the conference talk?"),
   (1, "Yes. I would like to submit an abstract this month.")],
  "## Summary\nSam wants more design ownership and plans to submit a conference talk.\n\n## Decisions\n- Propose Sam as owner of the onboarding project.\n\n## Action items\n- [ ] You: raise the onboarding ownership in planning\n- [ ] Sam: submit the conference abstract this month\n"),
]

# (mode, app, days_ago, hour_utc, text)
DICTATIONS = [
 ("Message", "Slack", 0, 15, "Hey team, the new build is out. Please try the meeting notes and tell me what feels slow."),
 ("Mail", "Mail", 0, 16, "Hi Maya, thanks for the update. Could you send the revised timeline by Friday? Best, Jamie."),
 ("Message", "Messages", 0, 17, "Running ten minutes late, start without me."),
 ("Note", "Notes", 1, 14, "Ideas for the demo. Show a quick dictation, then switch modes, then open the history."),
 ("Voice to text", "Safari", 1, 15, "How do I export a transcript as a text file from the history view?"),
 ("Mail", "Mail", 1, 19, "Hello Priya, I reviewed the draft and left comments in the document. The intro needs a stronger first line."),
 ("Message", "Slack", 2, 13, "Can someone review my pull request? It is a small change to the settings page."),
 ("Note", "Notes", 3, 16, "Grocery list. Oat milk, coffee beans, lemons, and a birthday card for Sam."),
 ("Code prompt", "Cursor", 3, 18, "Write a function that takes a list of meeting titles and returns them sorted by date, newest first."),
 ("Message", "Messages", 5, 20, "Thanks for dinner last night. Let's do it again next month."),
]



# Fictional modes. `key` suffixes are random; names line up with DICTATIONS.
MODES = [
 {"type": "custom", "name": "Mail", "iconName": "envelope.fill", "activationApps": ["Mail"],
  "languageModelID": "claude-sonnet-5-5", "description": "Turns a dictation into a short email",
  "prompt": "Rewrite the dictation as a clear, friendly email. Keep it short. Add a greeting and a sign-off."},
 {"type": "message", "name": "Message", "iconName": "", "activationApps": ["Slack", "Messages"],
  "tone": "casual", "description": "Casual chat messages"},
 {"type": "custom", "name": "Note", "iconName": "note.text", "activationApps": ["Notes"],
  "description": "Tidy notes with bullet points",
  "prompt": "Turn the dictation into tidy notes. Use short bullet points. Keep every fact."},
 {"type": "custom", "name": "Code prompt", "iconName": "chevron.left.forwardslash.chevron.right",
  "activationApps": ["Cursor"], "contextFromActiveApplication": True, "contextFromSelection": True,
  "languageModelID": "claude-sonnet-5-5", "description": "Clear prompts for coding agents",
  "prompt": "Rewrite the dictation as a precise instruction for a coding agent. Name files and functions exactly."},
]
VOCAB = ["Acme Dental", "Priya", "Jordan", "Maya", "Postgres", "OKR"]
REPLACEMENTS = [("by the way", "BTW")]

MODE_DEFAULTS = {
    "activationApps": [], "activationSites": [], "autoPaste": False, "autocapitalizeInsert": True,
    "contextFromActiveApplication": False, "contextFromClipboard": False, "contextFromSelection": False,
    "contextTemplate": "", "description": "", "diarize": False, "iconName": "", "language": "en",
    "languageModelID": "sl-1", "literalPunctuation": False, "prompt": "", "promptExamples": [],
    "realtimeOutput": False, "script": "", "scriptEnabled": False, "translateToEnglish": False,
    "useSystemAudio": False, "version": 1, "voiceModelID": "sv-1",
}


def sh(*a):
    subprocess.run(a, check=True, capture_output=True)


def say_wav(text, voice, out):
    with tempfile.TemporaryDirectory() as d:
        aiff = Path(d) / "x.aiff"
        sh("say", "-v", voice, "-o", str(aiff), text)
        sh("afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(out))


def wav_len(p):
    with wave.open(str(p)) as w:
        return w.getnframes() / w.getframerate()


def join_wavs(parts, out, gap=0.6):
    with wave.open(str(parts[0])) as w:
        params = w.getparams()
    silence = b"\x00\x00" * int(params.framerate * gap)
    with wave.open(str(out), "wb") as o:
        o.setparams(params)
        for p in parts:
            with wave.open(str(p)) as w:
                o.writeframes(w.readframes(w.getnframes()))
            o.writeframes(silence)


def when(days_ago, hour):
    t = (NOW - dt.timedelta(days=days_ago)).replace(hour=hour, minute=17, second=0)
    return t if t <= NOW else t - dt.timedelta(days=1)


def folder_for(t, taken):
    n = int(t.timestamp())
    while str(n) in taken or (REC / str(n)).exists():
        n += 1
    return str(n)


def app_version():
    for app in (DEBUG_APP, Path("/Applications/superwhisper.app")):
        if app and (app / "Contents/Info.plist").exists():
            out = subprocess.run(["plutil", "-extract", "CFBundleShortVersionString", "raw", str(app / "Contents/Info.plist")],
                                 capture_output=True, text=True)
            if out.returncode == 0:
                return out.stdout.strip()
    return "unknown"


def app_running():
    return subprocess.run(["pgrep", "-f", "Products/Debug/superwhisper.app/Contents/MacOS/superwhisper"],
                          capture_output=True).returncode == 0


def require_quit():
    if app_running():
        sys.exit("The debug build is running. Quit it first (it rewrites settings.json).")


def resolve_root(arg):
    if arg:
        folder = Path(arg).expanduser()
    else:
        out = subprocess.run(["defaults", "read", DEBUG_DOMAIN, "appFolderDirectory"], capture_output=True, text=True)
        if out.returncode != 0:
            sys.exit(f"no appFolderDirectory in {DEBUG_DOMAIN}. Start fresh user mode, or pass --app-folder.")
        folder = Path(out.stdout.strip())
    root = (folder / "superwhisper").resolve()
    if root in {r.resolve() for r in REAL_ROOTS}:
        sys.exit(f"{root} is the real app folder. Start fresh user mode in the debug build first.")
    return root


def base(t, kind, mode, dur_ms, text):
    return {
        "appVersion": VERSION, "demoData": True, "kind": kind, "modeName": mode,
        "datetime": t.strftime("%Y-%m-%dT%H:%M:%S"), "duration": dur_ms,
        "modelKey": "sv-1", "modelName": "S1-Voice (Cloud)",
        "languageModelKey": "sl-1", "languageModelName": "S1-Language",
        "processingTime": 420, "languageModelProcessingTime": 380,
        "languageSelected": "en", "recordingDevice": "BuiltInMicrophoneDevice",
        "rawResult": text, "result": text, "llmResult": text, "prompt": "",
        "realtimeEnabled": False, "translationEnabled": False,
        "applicationContextEnabled": False, "literalPunctuationEnabled": False,
        "separateSpeakersEnabled": False, "systemAudioEnabled": False, "speakers": [],
    }


def seed_recordings(made):
    REC.mkdir(parents=True, exist_ok=True)
    taken = set()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for title, days, hr, names, note, lines, summary in MEETINGS:
            t = when(days, hr)
            fid = folder_for(t, taken); taken.add(fid)
            parts, segs, cursor = [], [], 1.0
            for i, (spk, text) in enumerate(lines):
                p = tmp / f"{fid}-{i}.wav"
                say_wav(text, VOICES[spk % len(VOICES)], p)
                n = wav_len(p)
                segs.append({"speaker": spk, "start": round(cursor, 3), "end": round(cursor + n, 3),
                             "text": text, "words": []})
                cursor += n + 0.6
                parts.append(p)
            d = REC / fid
            d.mkdir()
            made.append(fid)
            join_wavs(parts, d / "output.wav")
            full = " ".join(s["text"] for s in segs)
            m = base(t, "meeting", "Meeting", int(cursor * 1000), full)
            m.update(title=title, segments=segs, llmResult=summary, privateNotes=note,
                     speakers=[{"number": i, "name": n} for i, n in enumerate(names)],
                     separateSpeakersEnabled=True, systemAudioEnabled=True, attendees=[])
            (d / "meta.json").write_text(json.dumps(m, indent=2))
        for mode, app, days, hr, text in DICTATIONS:
            t = when(days, hr) + dt.timedelta(minutes=len(made))
            fid = folder_for(t, taken); taken.add(fid)
            d = REC / fid
            d.mkdir()
            made.append(fid)
            say_wav(text, "Samantha", d / "output.wav")
            dur = wav_len(d / "output.wav")
            m = base(t, "dictation", mode, int(dur * 1000), text)
            m["segments"] = [{"start": 0.3, "end": round(dur, 3), "text": text}]
            m["promptContext"] = {"systemContext": {"language": "English", "time": t.strftime("%B %d, %Y at %I:%M %p"),
                                                    "timezone": "UTC", "locale": "en_US"},
                                  "applicationContext": {"name": app, "nouns": [], "includeInPrompt": False},
                                  "userContext": {}, "modeContext": {"type": "message", "language": "en", "examples": []}}
            (d / "meta.json").write_text(json.dumps(m, indent=2))


def settings_path():
    return ROOT / "settings/settings.json"


def load_settings():
    p = settings_path()
    return json.loads(p.read_text()) if p.exists() else {}


def save_settings(s):
    p = settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(s, indent=2))


def seed_modes_and_vocab():
    (ROOT / "modes").mkdir(parents=True, exist_ok=True)
    keys = []
    for spec in MODES:
        suffix = "".join(random.choices(string.ascii_uppercase, k=4))
        key = f"{spec['type']}-{suffix}"
        mode = {**MODE_DEFAULTS, **spec, "key": key}
        (ROOT / "modes" / f"{key}.json").write_text(json.dumps(mode, indent=2))
        keys.append(key)
    s = load_settings()
    order = s.get("modeKeys", [])
    if not order:  # empty order sorts unlisted modes last, so keep the app's own modes (e.g. Default) first
        order = sorted((p.stem for p in (ROOT / "modes").glob("*.json")
                        if p.stem not in keys and not p.stem.startswith("system-")),
                       key=lambda k: (k != "default", k))
    s["modeKeys"] = order + keys
    vocab = [v for v in VOCAB if v not in s.get("vocabulary", [])]
    s["vocabulary"] = s.get("vocabulary", []) + vocab
    reps = [{"id": str(uuid.uuid4()).upper(), "original": o, "with": w} for o, w in REPLACEMENTS]
    s["replacements"] = s.get("replacements", []) + reps
    save_settings(s)
    return keys, vocab, [r["id"] for r in reps]


def seed():
    require_quit()
    if MANIFEST.exists():
        sys.exit("manifest exists. Run `remove` first.")
    made = []
    seed_recordings(made)
    keys, vocab, rep_ids = seed_modes_and_vocab()
    MANIFEST.write_text(json.dumps({"created": dt.datetime.now().isoformat(), "folders": made,
                                    "modes": keys, "vocabulary": vocab, "replacements": rep_ids}, indent=2))
    print(f"target {ROOT}")
    print(f"seeded {len(made)} recordings, {len(keys)} modes ({', '.join(keys)}), "
          f"{len(vocab)} vocabulary terms, {len(rep_ids)} replacements")


def load():
    if not MANIFEST.exists():
        sys.exit(f"no manifest in {ROOT}: nothing seeded")
    return json.loads(MANIFEST.read_text())


def status():
    m = load()
    print(f"target {ROOT}")
    for f in m["folders"]:
        p = REC / f / "meta.json"
        if p.exists():
            meta = json.loads(p.read_text())
            print(f"{f}  {meta['kind']:<9} {meta.get('title') or meta['modeName']:<30} demo={meta.get('demoData')}")
        else:
            print(f"{f}  missing")
    for k in m.get("modes", []):
        print(f"mode {k:<16} {'ok' if (ROOT / 'modes' / f'{k}.json').exists() else 'missing'}")
    print(f"vocabulary {', '.join(m.get('vocabulary', []))}")


def remove():
    require_quit()
    m = load()
    gone = 0
    for f in m["folders"]:
        d = REC / f
        p = d / "meta.json"
        if not p.exists():
            continue
        if not json.loads(p.read_text()).get("demoData"):
            # the app may have rewritten meta.json and dropped the marker; the manifest is the second guard
            print(f"note {f}: demo marker gone, removing by manifest")
        shutil.rmtree(d); gone += 1
    for k in m.get("modes", []):
        (ROOT / "modes" / f"{k}.json").unlink(missing_ok=True)
    s = load_settings()
    if s:
        s["modeKeys"] = [k for k in s.get("modeKeys", []) if k not in m.get("modes", [])]
        s["vocabulary"] = [v for v in s.get("vocabulary", []) if v not in m.get("vocabulary", [])]
        s["replacements"] = [r for r in s.get("replacements", []) if r.get("id") not in m.get("replacements", [])]
        save_settings(s)
    MANIFEST.unlink()
    print(f"removed {gone} recordings and {len(m.get('modes', []))} modes from {ROOT}")


def main():
    global ROOT, REC, MANIFEST, VERSION
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["seed", "status", "remove"])
    ap.add_argument("--app-folder", help="folder that holds superwhisper/ (default: debug build's appFolderDirectory)")
    a = ap.parse_args()
    ROOT = resolve_root(a.app_folder)
    REC = ROOT / "recordings"
    MANIFEST = ROOT / ".demo-data-manifest.json"
    VERSION = app_version()
    {"seed": seed, "status": status, "remove": remove}[a.command]()


if __name__ == "__main__":
    main()
