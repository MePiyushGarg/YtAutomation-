import os, re, glob, json, time, wave, base64, random, asyncio, textwrap, subprocess
import datetime as dt
from functools import lru_cache
import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFont, ImageChops

# ---------- CHANNEL THEME (same characters and colours every video) ----------
CHANNEL = "BITTU aur CHAI"
BG, INK, CORAL, CREAM = "#FFC933", "#2D1B69", "#FF5A5F", "#FFF8E7"
W, H, FPS, SR = 720, 1280, 24, 24000
SLOTS = ["13:00", "18:00", "20:00", "21:30"]          # IST times to test
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
# speaker: (Gemini voice, backup Edge voice, backup pitch)
VOICES = {"bittu": ("Puck", "hi-IN-MadhurNeural", "+12Hz"),
          "chai": ("Algenib", "hi-IN-MadhurNeural", "-14Hz")}
API = "https://generativelanguage.googleapis.com/v1beta"

WRITER = """You write Hinglish comedy for the YouTube Shorts channel 'Bittu aur Chai'.
Bittu: lazy, overconfident young Indian. Chai: a talking cutting-chai glass who roasts him with love.
Write 10 very different episodes about relatable daily life (ghar, mummy, office, college, friends,
paisa, phone, weather or festivals near today). Each: 25-40 seconds, 6-9 short lines, strong hook in
line 1, surprise punchline last. Original jokes only. Clean. No real people, brands, politics,
religion or caste. Return a JSON array of objects:
{"title": "Roman Hinglish, under 60 chars", "share": "Roman Hinglish line naming which friend to send this to",
"scene": "ghar|office|class", "lines": [{"who": "bittu|chai", "mood": "talk|laugh|shock|angry|sad|smug", "say": "the line in Devanagari script",
"cap": "the same line in Roman Hinglish, no emoji"}]}"""

EDITOR = """You are a strict comedy editor. Score each episode for funny, relatable and shareable.
Drop weak, repeated or copied jokes and anything offensive. Sharpen hooks and punchlines.
Return the best 7 as a JSON array in exactly the same shape.
"""

# ---------- AGENTS ----------
def hdr():
    return {"x-goog-api-key": os.environ["GEMINI_API_KEY"]}

def models(kind):
    r = requests.get(f"{API}/models?pageSize=200", headers=hdr(), timeout=60)
    r.raise_for_status()
    names = [m["name"].split("/")[-1] for m in r.json()["models"]]
    if kind == "tts":
        names = [n for n in names if "tts" in n and "pro" not in n]
    else:
        names = [n for n in names if re.fullmatch(r"gemini-[\d.]+-flash(-lite)?", n)]
    ver = lambda n: float(re.search(r"\d+(\.\d+)?", n).group())
    return sorted(names, key=lambda n: (ver(n), "lite" not in n), reverse=True)

def ask(prompt):
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"}}
    for model in models("text")[:4]:
        for attempt in range(3):
            r = requests.post(f"{API}/models/{model}:generateContent", headers=hdr(), json=body, timeout=300)
            if r.ok:
                parts = r.json()["candidates"][0]["content"]["parts"]
                return json.loads("".join(p.get("text", "") for p in parts if not p.get("thought")))
            print(model, r.status_code, r.text[:200])
            if r.status_code not in (429, 500, 503):
                break
            time.sleep(30 * (attempt + 1))
    raise SystemExit("Gemini unavailable, the next run will retry")

def plan(history):
    """Writer agent + editor agent make one week of scripts."""
    past = [h["title"] for h in history][-60:]
    best = [h["title"] for h in sorted(history, key=lambda h: h.get("views", 0), reverse=True)[:5]]
    drafts = ask(f"{WRITER}\nToday: {dt.date.today()}\nDo not repeat: {past}\nViewers liked: {best}")
    final = ask(EDITOR + json.dumps(drafts, ensure_ascii=False))
    good = [e for e in final if e.get("title") and e.get("share") and len(e.get("lines", [])) >= 4
            and all(l.get("who") in VOICES and l.get("say") and l.get("cap") for l in e["lines"])]
    if not good:
        raise SystemExit("No usable scripts, run again")
    return good[:7]

# ---------- VOICE AND SOUND ----------
def save_wav(path, data):
    with wave.open(path, "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(SR); f.writeframes(data)

def pcm(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "s16le", "-ac", "1", "-ar", str(SR), "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768

def speak(lines):
    try:
        model, clips = models("tts")[0], []
        for l in lines:
            body = {"contents": [{"parts": [{"text": l["say"]}]}], "generationConfig": {
                "responseModalities": ["AUDIO"], "speechConfig": {"voiceConfig": {
                    "prebuiltVoiceConfig": {"voiceName": VOICES[l["who"]][0]}}}}}
            r = requests.post(f"{API}/models/{model}:generateContent", headers=hdr(), json=body, timeout=120)
            r.raise_for_status()
            data = base64.b64decode(r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]["data"])
            if data[:4] == b"RIFF":
                open("line.wav", "wb").write(data)
            else:
                save_wav("line.wav", data)
            clips.append(pcm("line.wav"))
            time.sleep(21)                              # stay inside free rate limits
        return clips
    except Exception as e:
        print("Gemini voice failed, using Edge voice:", e)
    import edge_tts
    clips = []
    for l in lines:
        _, voice, pitch = VOICES[l["who"]]
        asyncio.run(edge_tts.Communicate(l["say"], voice, rate="+8%", pitch=pitch).save("line.mp3"))
        clips.append(pcm("line.mp3"))
    return clips

def tone(f0, f1, sec, vol=0.25):
    t = np.linspace(0, sec, int(SR * sec), False)
    phase = 2 * np.pi * np.cumsum(np.linspace(f0, f1, len(t))) / SR
    return (np.sin(phase) * np.exp(-3 * t / sec) * vol).astype(np.float32)

def silence(sec):
    return np.zeros(int(SR * sec), np.float32)

def soundtrack(ep):
    track = [tone(1300, 1300, .15), tone(1750, 1750, .25)]   # your signature "ting-ting"
    segs = []
    now = lambda: sum(map(len, track)) / SR
    for i, (l, clip) in enumerate(zip(ep["lines"], speak(ep["lines"]))):
        last = i == len(ep["lines"]) - 1
        if last:
            track.append(silence(.45))                        # comic pause
        track.append(tone(500, 900, .08, .1))
        start = now()
        track.append(clip)
        segs.append((start, now(), l["who"], l["cap"], last, l.get("mood", "talk")))
        track.append(silence(.1))
    boom = now()
    track += [tone(160, 40, .7, .8), silence(1.8)]
    return np.concatenate(track), segs, boom

# ---------- ANIMATION AND EDITING ----------
@lru_cache
def font(size):
    return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", size)

def write(d, text, y, size, fill=CREAM):
    for line in textwrap.wrap(text, int(950 / size)):
        d.text((W / 2, y), line, font=font(size), fill=fill, anchor="mm", stroke_width=5, stroke_fill=INK)
        y += size * 1.3

def pick_clip(who, mood):
    """Your anime clips: clips/bittu_talk.mp4, clips/chai_laugh2.mp4 and so on."""
    found = glob.glob(f"clips/{who}_{mood}*.mp4") or glob.glob(f"clips/{who}_talk*.mp4")
    if not found:
        raise SystemExit(f"Add clips/{who}_talk.mp4 first")
    return random.choice(found)

@lru_cache(maxsize=3)
def clip_frames(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-an", "-vf",
                          f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS}",
                          "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    size = W * H * 3
    return [raw[i:i + size] for i in range(0, len(raw), size)]

def render(ep, out):
    audio, segs, boom = soundtrack(ep)
    save_wav("track.wav", (np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    shots = [pick_clip(x[2], x[5]) for x in segs]
    ff = subprocess.Popen(
        ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
         "-i", "-", "-i", "track.wav", "-vf", "scale=1080:1920", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", out], stdin=subprocess.PIPE)
    step = SR // FPS
    for i in range(len(audio) // step):
        t = i / FPS
        seg = next((s for s in segs if s[0] <= t < s[1]), None)
        k = max((n for n, x in enumerate(segs) if x[0] <= t), default=0)   # hold shot in pauses
        frames = clip_frames(shots[k])
        img = Image.frombytes("RGB", (W, H), frames[int(max(0, t - segs[k][0]) * FPS) % len(frames)])
        if seg and seg[4]:                                    # punchline punch-in
            img = img.resize((W, H), Image.BILINEAR, box=(W * .1, H * .08, W * .9, H * .88))
        if boom <= t < boom + .5:                             # punchline shake
            img = ImageChops.offset(img, random.randint(-14, 14), random.randint(-14, 14))
        d = ImageDraw.Draw(img)
        write(d, CHANNEL, 80, 34, CORAL)
        if t < 2.5:
            write(d, ep["title"], 160, 40)
        if seg:
            words = seg[3].split()
            chunks = [" ".join(words[k:k + 3]) for k in range(0, len(words), 3)]
            n = int((t - seg[0]) / (seg[1] - seg[0]) * len(chunks))
            write(d, chunks[min(n, len(chunks) - 1)], 975, 44)
        if t >= boom + .5:
            write(d, ep["share"], 200, 46)
        ff.stdin.write(img.tobytes())
    ff.stdin.close()
    if ff.wait():
        raise SystemExit("ffmpeg failed")

# ---------- ANALYST, SCHEDULER, UPLOADER ----------
def youtube():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials(None, refresh_token=os.environ["YOUTUBE_REFRESH_TOKEN"],
                        client_id=os.environ["YOUTUBE_WEB_CLIENT_ID"],
                        client_secret=os.environ["YOUTUBE_WEB_CLIENT_SECRET"],
                        token_uri="https://oauth2.googleapis.com/token")
    return build("youtube", "v3", credentials=creds)

def learn(yt, history):
    """Record each video's views about 3 days after it goes live."""
    cutoff = dt.datetime.now(IST) - dt.timedelta(days=3)
    due = [h for h in history if "views" not in h and dt.datetime.fromisoformat(h["at"]) < cutoff][:50]
    if due:
        got = yt.videos().list(part="statistics", id=",".join(h["id"] for h in due)).execute()
        views = {v["id"]: int(v["statistics"].get("viewCount", 0)) for v in got["items"]}
        for h in due:
            h["views"] = views.get(h["id"], 0)

def pick_slot(history):
    used = {s: sum(h["slot"] == s for h in history) for s in SLOTS}
    if min(used.values()) < 3:
        return min(SLOTS, key=used.get)
    if random.random() < .2:
        return random.choice(SLOTS)
    def score(s):
        v = [h["views"] for h in history if h["slot"] == s and "views" in h]
        return np.median(v) if v else 0
    return max(SLOTS, key=score)

def next_time(history, slot):
    now = dt.datetime.now(IST)
    taken = {h["at"][:10] for h in history}
    day = now.date()
    while True:
        at = dt.datetime.combine(day, dt.time.fromisoformat(slot), IST)
        if day.isoformat() not in taken and at > now + dt.timedelta(minutes=45):
            return at
        day += dt.timedelta(days=1)

def upload(yt, ep, path, at):
    from googleapiclient.http import MediaFileUpload
    body = {"snippet": {"title": ep["title"][:90] + " #shorts",
                        "description": ep["share"] + "\n#hinglish #comedy #bittuaurchai",
                        "categoryId": "23", "defaultLanguage": "hi", "defaultAudioLanguage": "hi"},
            "status": {"privacyStatus": "private", "publishAt": at.isoformat(),
                       "selfDeclaredMadeForKids": False}}
    return yt.videos().insert(part="snippet,status", body=body,
                              media_body=MediaFileUpload(path, resumable=True)).execute()["id"]

def save(state):
    with open("plan.json", "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)

def main():
    for who in ("bittu", "chai"):
        pick_clip(who, "talk")                      # stop early if clips are missing
    state = {"queue": [], "history": []}
    if os.path.exists("plan.json"):
        state = json.load(open("plan.json", encoding="utf-8"))
    if not state["queue"]:
        state["queue"] = plan(state["history"])
        save(state)
    ep = state["queue"][0]
    render(ep, "short.mp4")
    if os.getenv("UPLOAD") != "true":
        return print("Test run: video made, nothing uploaded")
    yt, history = youtube(), state["history"]
    try:
        learn(yt, history)
    except Exception as e:
        print("Could not read views:", e)
    slot = pick_slot(history)
    at = next_time(history, slot)
    vid = upload(yt, ep, "short.mp4", at)
    state["queue"].pop(0)
    history.append({"id": vid, "title": ep["title"], "slot": slot, "at": at.isoformat()})
    save(state)
    print(f"Scheduled https://youtu.be/{vid} for {at}")

if __name__ == "__main__":
    main()
