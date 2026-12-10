import ctypes
import json
import os
import re
import queue
import shutil
import socket
import subprocess
import threading
import time
import winsound
from difflib import SequenceMatcher
from urllib.parse import quote_plus
import numpy as np
import pyautogui
import sounddevice as sd
import speech_recognition as sr

SAMPLE_RATE = 16000
CHUNK_SECONDS = 0.1
SILENCE_LEVEL = 500
SILENCE_CHUNKS = 6
MAX_CHUNKS = 100
HIDE = 0x08000000

# Game paths live in games.json next to this file (not uploaded to GitHub).
# Format: {"Blur": "C:\\path\\to\\Blur.exe", "PES 21": "...", "GTA 5": "...", "Mortal Kombat": "..."}
GAMES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "games.json")

def load_game_paths():
    try:
        with open(GAMES_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print("Could not read games.json:", e)
        return {}

GAME_PATHS = load_game_paths()

recognizer = sr.Recognizer()
speech_queue = queue.Queue()

# ---------------- Speaking ----------------

def say_with_windows(text):
    ps = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.Rate = 1; "
        "$s.Speak('" + text.replace("'", "") + "')"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=HIDE)

def speech_worker():
    while True:
        text = speech_queue.get()
        try:
            say_with_windows(text)
        except Exception as e:
            print("Speech error:", e)

threading.Thread(target=speech_worker, daemon=True).start()

def speak(text):
    print("Saying:", text)
    speech_queue.put(text)

# ---------------- Matching helpers ----------------

def norm(text):
    text = re.sub(r"[^a-z0-9' ]", " ", text.lower())
    return " ".join(text.split())

def has(text, *words):
    # whole-word / whole-phrase match, so "pes" does not match "types"
    return any(re.search(r"\b" + re.escape(w) + r"\b", text) for w in words)

def m(text, variants, fuzzy=False, cutoff=0.8):
    # exact phrase match, plus optional fuzzy match for short sentences
    if has(text, *variants):
        return True
    if fuzzy and len(text.split()) <= 6:
        return any(SequenceMatcher(None, text, v).ratio() >= cutoff for v in variants)
    return False

REX_WORDS = {"rex", "racks", "rax", "wrecks", "wrex", "rects", "reks", "rakes", "ricks", "rick's", "wreck's", "wreck", "recs", "rec's"}

def without_rex(text):
    return " ".join(w for w in text.split() if w not in REX_WORDS)

def whole(text, variants, cutoff=0.85):
    # the whole sentence is just this phrase (ignoring the name Rex)
    t = without_rex(text)
    if not t:
        return False
    if t in variants:
        return True
    return any(SequenceMatcher(None, t, v).ratio() >= cutoff for v in variants)

NUMBER_WORDS = {
    "zero": 0, "one": 1, "won": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
}

def to_number(word):
    if word.isdigit():
        return int(word)
    return NUMBER_WORDS.get(word)

# ---------------- Actions ----------------

def open_url(url):
    subprocess.Popen(["cmd", "/c", "start", "chrome", url], creationflags=HIDE)

def open_from_start(app_name):
    pyautogui.press("win")
    time.sleep(0.8)
    pyautogui.write(app_name, interval=0.03)
    time.sleep(1.2)
    pyautogui.press("enter")

def open_app(spoken_name, search_name):
    speak("OK engineer Marwan, opening " + spoken_name)
    threading.Thread(target=open_from_start, args=(search_name,), daemon=True).start()

def open_game(spoken_name):
    path = GAME_PATHS.get(spoken_name)
    if not path:
        speak("I do not have a path for " + spoken_name + " yet")
        return
    speak("OK engineer Marwan, opening " + spoken_name)
    if not os.path.exists(path):
        print("Game file not found:", path)
        speak("But I cannot find the game file. Please check that the drive is connected")
        return
    try:
        os.startfile(path, cwd=os.path.dirname(path))
    except Exception as e:
        print("Could not start the game:", e)
        speak("Sorry engineer Marwan, I could not start the game")

def open_vscode():
    speak("OK engineer Marwan, opening Visual Studio Code")
    if shutil.which("code"):
        subprocess.Popen(["cmd", "/c", "code"], creationflags=HIDE)
    else:
        threading.Thread(target=open_from_start, args=("Visual Studio Code",), daemon=True).start()

def sleep_computer():
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "[System.Windows.Forms.Application]::SetSuspendState('Suspend', $false, $false)"
    )
    subprocess.Popen(["powershell", "-NoProfile", "-Command", ps], creationflags=HIDE)

def minimize_window():
    # sends the window in front to the taskbar (like the minus button), without closing it
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if hwnd:
        user32.ShowWindow(hwnd, 6)

MARK_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mark_position.txt")
marked_position = None

def load_mark():
    global marked_position
    try:
        with open(MARK_FILE) as f:
            x, y = [int(v) for v in f.read().split(",")]
        marked_position = (x, y)
    except Exception:
        marked_position = None

def save_mark():
    global marked_position
    x, y = pyautogui.position()
    marked_position = (x, y)
    try:
        with open(MARK_FILE, "w") as f:
            f.write(str(x) + "," + str(y))
    except Exception as e:
        print("Could not save the mark file:", e)
    speak("OK engineer Marwan, saved")

def click_mark():
    if marked_position is None:
        speak("I have no saved spot yet. Put the mouse on the place and say mark")
        return
    old_x, old_y = pyautogui.position()
    pyautogui.click(marked_position[0], marked_position[1])
    pyautogui.moveTo(old_x, old_y)

load_mark()

def remind_now():
    for _ in range(3):
        winsound.Beep(1000, 300)
        time.sleep(0.1)
    speak("Engineer Marwan, your reminder time is up")

# ---------------- Reminder ----------------

REMIND_WORDS = {"remind", "reminder", "reminders", "remined", "remaind", "ramind", "rimind", "remine",
                "remain", "remember", "reminded", "remand", "rimined", "timer", "alarm"}
REMIND_DROP = {"set", "start", "create", "make", "hey", "ok", "okay", "a", "the", "new", "please"}
SPECIAL_NUMBERS = {"to": 2, "too": 2, "tu": 2, "a": 1, "an": 1}

def unit_of(word):
    if word.startswith("sec"):
        return ("second", 1)
    if word.startswith("hour") or word in ("hr", "hrs", "our", "ours"):
        return ("hour", 3600)
    if word.startswith("min"):
        return ("minute", 60)
    return None

def handle_reminder(text):
    words = text.split()
    while words and (words[0] in REMIND_DROP or words[0] in REX_WORDS):
        words = words[1:]
    if not words:
        return False
    first = words[0]
    if first not in REMIND_WORDS and SequenceMatcher(None, first, "remind").ratio() < 0.75:
        return False
    rest = words[1:]
    amount = None
    unit = ("minute", 60)
    for i, w in enumerate(rest):
        next_unit = unit_of(rest[i + 1]) if i + 1 < len(rest) else None
        n = to_number(w)
        if n is None and next_unit and w in SPECIAL_NUMBERS:
            n = SPECIAL_NUMBERS[w]
        if n is None:
            joined = re.fullmatch(r"(\d+)([a-z]+)", w)
            if joined and unit_of(joined.group(2)):
                n = int(joined.group(1))
                next_unit = unit_of(joined.group(2))
        if n is None:
            continue
        amount = n
        unit = next_unit or ("minute", 60)
        break
    if not amount or amount * unit[1] > 24 * 3600:
        speak("Sorry engineer Marwan, how long? Say for example, remind me in 10 minutes")
        return True
    label = str(amount) + " " + unit[0] + ("" if amount == 1 else "s")
    speak("OK engineer Marwan, I will remind you in " + label)
    threading.Timer(amount * unit[1], remind_now).start()
    return True

# ---------------- Word lists (many spellings / mishearings) ----------------

CODE_WORDS = {"code", "cod", "coat", "cold", "called", "claude", "cloud", "clode", "clod", "clawed",
              "kod", "kode", "coed", "coad", "cote", "koad", "codes", "cord", "clowd"}

HELLO = {"hello", "hallo", "helo", "hullo", "hallow", "hello there", "ello", "allo", "ellow", "hellow",
         "hell oh", "hell o", "hilo", "hi", "hai", "hay", "hey", "high", "he", "hi there", "hey there",
         "hay there", "ey", "i", "ai", "heyy", "hiya", "hello hello", "yellow", "hollow", "jello"}

HOW_ARE_YOU = ["how are you", "how r you", "how are u", "how r u", "ow are you", "ow r u", "ow are u",
               "how re you", "how a you", "how ar you", "hau are you", "how are yo", "how are your",
               "how are you doing", "how you doing", "how is it going", "how's it going", "hows it going",
               "how do you do", "how u doing", "ow you doing", "how are ya", "how aru", "how are", "ow are",
               "what's up", "whats up", "wassup", "sup", "how are you rex"]

I_AM_GOOD = ["i am good", "i'm good", "im good", "i am fine", "i'm fine", "im fine", "i am great", "i'm great",
             "im great", "i am okay", "i'm okay", "im okay", "i am ok", "i'm ok", "i am well", "i'm well",
             "am good", "am fine", "i good", "i fine", "fine thanks", "good thanks", "i am doing good",
             "i'm doing good", "i am doing great", "not bad", "all good"]

WHAT_TIME = ["what time now", "what time is it", "what time is it now", "what's the time", "what is the time",
             "what time", "time now", "the time", "current time", "wat time now", "what time know",
             "what time no", "hat time now", "at time now", "what times now", "what time not", "watt time now",
             "what tim now", "what time nao", "what time is now", "whats the time", "what the time"]

NEXT_SONG = ["next song", "next track", "next", "nest song", "net song", "next sung", "next son", "text song",
             "next long", "next some", "nex song", "next songs", "skip song", "skip track", "skip the song",
             "next tune", "necks song"]

SPEED_RISKY = ["spid", "spead", "speeed", "sped", "speat", "speet", "spood", "speeds", "speeding", "speedy"]

# hide / minimize (the minus button)
HIDE_SAFE = ["hide", "hide it", "hide this", "hide that", "hide window", "hide the window", "hyde", "hight",
             "hied", "haid", "heid", "haidd", "hi d", "hide e", "hide a", "hied it", "hyde it", "haid it",
             "minimize", "minimise", "minimized", "minimizing", "minimize it", "minimize window",
             "minimise window", "mini mize", "mini mise"]
HIDE_RISKY = ["height", "highd", "hind", "hype", "hid", "hite", "hait", "hayed", "hi de", "hi dee", "high d",
              "hie", "hy d", "hay d", "hayd", "haide", "hyed", "hited", "hid it", "hid this", "minimal",
              "minimum", "minnie mize", "many mize", "menu mize", "minimizer", "mini", "minimus",
              "ide", "eyed", "eye d", "i d", "tide", "side", "ride", "wide", "died", "dyed", "tied", "tight",
              "bite", "site", "sight", "hi t", "hi te", "hi tee",
              "high t", "hay t", "hey d", "hey t", "hi di", "high de", "aid", "ayd", "eid", "ied",
              "yide", "jide", "gide", "kide", "vide", "hyde", "hyd", "haid", "haide", "hayde"]

# play = space bar
PLAY_SAFE = ["play", "plays", "played", "playing", "pause", "resume", "space", "spase", "spaces", "space bar",
             "spacebar", "pley", "plei", "plae", "plai", "blay"]
PLAY_RISKY = ["pay", "plane", "lay", "clay", "pla", "pose", "paws", "pase", "pos", "spice", "spays", "spaz",
              "bley", "flay", "pray", "prey", "slay", "ply", "plee", "plea", "pass"]

# enter key
ENTER_SAFE = ["enter", "press enter", "hit enter", "enter key", "enters", "entered", "entering", "enter it",
              "enterr", "enteer"]
ENTER_RISKY = ["inter", "center", "centre", "entre", "entry", "anter", "enta", "intr", "enner", "ender",
               "winter", "entar", "inner", "ente", "return", "entr", "eenter", "enda", "andar", "antar",
               "intar", "ent", "ntr", "enteh", "enterh", "antr", "aunter", "interr", "entor", "yenter",
               "renter", "hunter", "under", "anther", "entour",
               "inta", "intah", "intor", "enta", "entah", "ender", "endor", "indar", "indor", "inder",
               "unter", "untar", "anta", "antah", "antor", "anter", "anda", "andah", "aunter", "ounter",
               "counter", "canter", "banter", "minter", "printer", "tinter", "enter e", "en ter", "in ter",
               "an ter", "ent er", "int er", "wanter", "wonder", "ender it", "anter it", "inter it", "interr",
               "ennter", "einter", "eenta", "yinter", "yanter", "jenter", "gender", "tender", "center it"]


# mark = remember where the mouse is, click = click on the remembered spot
MARK_SAFE = ["mark", "marks", "marked", "marking", "mark it", "mark this", "mark here", "mark spot", "mark position",
             "mark the spot", "mark that", "mart", "marc", "marq", "mak", "mork", "mock", "murk", "mac",
             "mack", "mar", "mart it", "marc it", "mark up", "mark a", "mark e", "marked it"]
MARK_RISKY = ["park", "dark", "bark", "lark", "hark", "shark", "spark", "mart", "march", "mask", "mars",
              "mach", "mock it", "mark's", "marcus", "marky", "marcs", "marx", "mach it", "merk", "mirk",
              "mork it", "walk", "talk", "mall"]
CLICK_SAFE = ["click", "clicks", "clicked", "clicking", "click it", "click this", "click here", "click on it",
              "click that", "click on", "klick", "clik", "clic", "cleek", "clique", "clink", "clock", "cleck",
              "clack", "clique it", "click mark", "click the mark", "click the spot"]
GO_SAFE = ["go", "goo", "gow", "goh", "gooo", "go go", "go on", "go now", "go it", "go there", "go here",
           "go ahead", "gone", "going", "goes", "gau", "gou", "goe", "goa", "goal", "gold", "goal it",
           "go go go", "go please", "let's go", "lets go", "let us go", "go click"]
GO_RISKY = ["so", "no", "low", "row", "show", "slow", "flow", "glow", "blow", "dough", "though", "toe",
            "tow", "boe", "bow", "joe", "jo", "koh", "ko", "cow", "co", "gah", "guh", "ghoul", "goh go",
            "coo", "goo go", "gogo", "go u", "go o"]
CLICK_RISKY = ["lick", "lick it", "quick", "kick", "kick it", "tick", "tick it", "pick", "pick it", "flick",
               "slick", "stick", "sick", "six", "thick", "trick", "brick", "clip", "click e", "glick",
               "glik", "blick", "plick", "clique e", "cleeck", "cleak"]

# games
BLUR_WORDS = ["blur", "blurr", "bler", "blair", "blare", "blurred", "blurs", "bluer", "blor", "blurry",
              "bluur", "blar", "blurre", "blu r", "blue r", "bloor", "blurt", "burr", "blurb"]
PES_SAFE = ["pes", "p e s", "pez", "pess", "peace", "pees", "pro evolution soccer", "pro evolution",
            "efootball", "e football", "pes 21", "pes 2021", "pez 21", "pes twenty one"]
PES_RISKY = ["pis", "pas", "pe s", "p es", "p s", "pesh", "pace", "pest", "paes"]
GTA_SAFE = ["gta", "g t a", "gta 5", "gta five", "gta v", "gtav", "grand theft auto", "gta5", "g t a 5",
            "g t a five", "jta", "gee tee a", "g ta", "gt a", "jt a", "gta fife"]
GTA_RISKY = ["geta", "gita", "getta", "jeta", "gtv", "gt 5", "gte", "gt", "jt", "g t", "gtaa", "gtaaa"]
MK_SAFE = ["mortal kombat", "mortal combat", "mortal kombats", "mortal combo", "mortal comet", "mortal kombat 11",
           "mortal combats", "mortar kombat", "mortar combat", "mk", "m k", "mk 11", "mk11", "m k 11", "mortal",
           "martial kombat", "martial combat", "mortal compat", "mortal commit", "mortal combet",
           "mortal kombad", "mortal kombet", "mortal cumbat", "mortal comcat", "mortal comebat",
           "mortal cobat", "mortal kumbat", "mortal combatt"]

SLEEP_PC = ["sleep computer", "sleep the computer", "sleep my computer", "sleep pc", "sleep my pc",
            "slip computer", "sleeping computer", "sleep campuder", "sleep computers", "sleep compute",
            "put computer to sleep", "put the computer to sleep", "leap computer", "sleep komputer",
            "sleep commuter", "sleep computer now"]

SHUTDOWN_PC = ["shut down computer", "shutdown computer", "shut down the computer", "turn off computer",
               "turn off the computer", "shut down pc", "shutdown pc", "shot down computer", "shut down my computer"]

SEARCH_WORDS = {"search", "serch", "surch", "sirch", "searches", "searching", "research", "searched"}

def is_code(text):
    words = text.split()
    if words and words[0] in ("open", "start", "launch", "run"):
        words = words[1:]
    return " ".join(words) in CODE_WORDS or has(text, "vs code", "visual studio code", "visual studio")

# ---------------- Commands ----------------

def run_command(text):
    text = norm(text)
    if not text:
        return
    print("Heard:", text)

    # ----- dangerous / system -----
    if m(text, SHUTDOWN_PC):
        speak("OK engineer Marwan, shutting down the computer")
        threading.Timer(4, lambda: os.system("shutdown /s /t 5")).start()

    elif m(text, SLEEP_PC):
        speak("OK engineer Marwan, putting the computer to sleep. Good night")
        threading.Timer(4, sleep_computer).start()

    elif m(text, ["screenshot", "screen shot", "screenshots", "screen shots", "take a screenshot", "skreenshot",
                  "screen shoot", "screenshoot", "scream shot", "screen shut"]):
        folder = os.path.join(os.path.expanduser("~"), "Pictures", "Rex")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "shot_" + time.strftime("%Y%m%d_%H%M%S") + ".png")
        pyautogui.screenshot(path)
        print("Screenshot saved:", path)

    # ----- reminder -----
    elif handle_reminder(text):
        pass

    # ----- mark and click -----
    elif m(text, MARK_SAFE) or whole(text, MARK_RISKY, cutoff=0.9):
        save_mark()

    elif m(text, CLICK_SAFE) or m(text, GO_SAFE) or whole(text, CLICK_RISKY, cutoff=0.9) or whole(text, GO_RISKY, cutoff=0.95):
        click_mark()

    # ----- music / video helpers -----
    elif m(text, NEXT_SONG, fuzzy=True, cutoff=0.85):
        speak("OK engineer Marwan, next song")
        pyautogui.press("nexttrack")

    elif has(text, "speed", "faster", "speedy", "speeding") or whole(text, SPEED_RISKY, cutoff=0.9):
        pyautogui.hotkey("shift", ".")

    # ----- hide window (minus button) -----
    elif m(text, HIDE_SAFE):
        speak("OK engineer Marwan, hiding it")
        minimize_window()

    elif m(text, ["close", "close it", "close this", "close window", "close list", "clothes", "close the window"]):
        speak("OK engineer Marwan, closing it")
        pyautogui.hotkey("alt", "f4")

    # ----- volume -----
    elif m(text, ["volume up", "louder", "turn it up", "increase volume", "volume app", "volume op", "olume up"]):
        speak("OK engineer Marwan, volume up")
        for _ in range(5):
            pyautogui.press("volumeup")

    elif m(text, ["volume down", "lower", "turn it down", "decrease volume", "low", "volume dow", "olume down", "volume town"]):
        speak("OK engineer Marwan, volume down")
        for _ in range(5):
            pyautogui.press("volumedown")

    elif m(text, ["mute", "unmute", "silence", "moot", "mood"]):
        speak("OK engineer Marwan")
        pyautogui.press("volumemute")

    # ----- enter key -----
    elif m(text, ENTER_SAFE):
        pyautogui.press("enter")

    # ----- search / websites -----
    elif text.split()[0] in SEARCH_WORDS:
        query = " ".join(text.split()[1:])
        if query.startswith("for "):
            query = query[4:]
        if query:
            speak("OK engineer Marwan, searching for " + query)
            open_url("https://www.google.com/search?q=" + quote_plus(query))

    elif whole(text.replace("open ", "", 1), ["youtube", "you tube", "u tube", "utube", "youtub", "you too", "you toub", "youtubes", "you tubes", "ewtube"]):
        speak("OK engineer Marwan, opening YouTube")
        open_url("https://www.youtube.com")

    elif m(text, ["google", "goggle", "gogle", "googel", "googl", "browser", "chrome", "crome", "krome", "internet"]):
        speak("OK engineer Marwan, opening Google")
        open_url("https://www.google.com")

    # ----- games -----
    elif m(text, BLUR_WORDS):
        open_game("Blur")

    elif m(text, MK_SAFE, fuzzy=True, cutoff=0.85):
        open_game("Mortal Kombat")

    elif m(text, GTA_SAFE) or whole(text, GTA_RISKY, cutoff=0.9):
        open_game("GTA 5")

    elif m(text, PES_SAFE) or whole(text, PES_RISKY, cutoff=0.9):
        open_game("PES 21")

    # ----- apps -----
    elif is_code(text):
        open_vscode()

    elif m(text, ["whatsapp", "whats app", "what's app", "what's up app", "whats up app", "watsapp", "whatsap",
                  "what sap", "hatsapp", "wotsapp", "what sup", "whatsup app"]):
        open_app("WhatsApp", "WhatsApp")

    elif m(text, ["calculator", "calculate", "calc", "calculater", "calculators", "calkulator", "calculata"]):
        speak("OK engineer Marwan, opening the calculator")
        subprocess.Popen("calc.exe")

    elif m(text, ["this pc", "my pc", "my computer", "this computer", "file explorer", "explorer", "this p c", "thispc", "this pea see"]):
        speak("OK engineer Marwan, opening This PC")
        subprocess.Popen(["explorer.exe", "shell:MyComputerFolder"])

    elif m(text, ["spotify", "spotifi", "spotifay", "spot ify", "spotty fy", "spotify app", "spotifye", "spotifai"]):
        speak("OK engineer Marwan, opening Spotify")
        os.system("start spotify:")

    elif m(text, PLAY_SAFE) or whole(text, PLAY_RISKY, cutoff=0.9):
        speak("OK engineer Marwan")
        pyautogui.press("space")

    elif m(text, ["notepad", "note pad", "notepads", "not pad", "nodepad", "node pad", "note bad", "notebad"]):
        speak("OK engineer Marwan, opening Notepad")
        subprocess.Popen("notepad.exe")

    elif m(text, ["start menu", "start", "star", "stat"]):
        speak("OK engineer Marwan, opening the Start menu")
        pyautogui.press("win")

    # ----- loose matches: mis-heard words, even inside a sentence (checked after all real commands) -----
    elif m(text, HIDE_RISKY):
        speak("OK engineer Marwan, hiding it")
        minimize_window()

    elif m(text, ENTER_RISKY):
        pyautogui.press("enter")

    # ----- time -----
    elif m(text, WHAT_TIME, fuzzy=True, cutoff=0.85):
        now = time.strftime("%I:%M %p").lstrip("0")
        speak("It is " + now + ", engineer Marwan")

    # ----- identity -----
    elif m(text, ["what's your name", "what is your name", "whats your name", "wat is your name", "what your name",
                  "your name", "hat is your name", "what is you name", "what is ur name", "who are you", "what's ur name"]):
        speak("My name is Rex")

    elif m(text, ["how old are you", "how old", "your age", "how old r you", "ow old are you", "ow old", "how olds",
                  "how old you", "hao old", "what is your age", "what's your age", "how old are u"]):
        speak("I do not have a specific age. I am an artificial intelligence. Engineer Marwan built me to help him with his computer.")

    elif m(text, ["introduce yourself", "introduce your self", "tell me about yourself", "introduce yourselves",
                  "intro yourself", "introduce your sell", "introduce urself", "entroduce yourself",
                  "introduce yourself rex", "troduce yourself", "introduced yourself"]):
        speak("I am Rex, an artificial intelligence assistant. Engineer Marwan built me to help him control his computer with his voice. I can open Google, YouTube, WhatsApp, Spotify, his games, and more, and I am always listening.")

    elif m(text, ["who made you", "who built you", "who created you", "who is your creator", "who programmed you", "ho made you", "who make you"]):
        speak("Engineer Marwan built me. He is my creator, and I am proud of that. What are we building next?")

    elif m(text, ["what can you do", "what do you do", "what can u do", "wat can you do", "help me", "what you can do"]):
        speak("I can open your apps and games, search Google, open YouTube, set reminders, control the volume, take screenshots, tell you the time, and put the computer to sleep. What would you like?")

    # ----- small talk -----
    elif whole(text, HELLO):
        speak("Hello engineer Marwan! How is your day going?")

    elif m(text, HOW_ARE_YOU, fuzzy=True, cutoff=0.8):
        speak("I am fine, and you?")

    elif m(text, I_AM_GOOD, fuzzy=True, cutoff=0.85):
        speak("Nice, I am glad to hear that, engineer Marwan. Is there anything I can open for you?")

    elif m(text, ["how is your day", "how's your day", "hows your day", "how was your day", "what are you doing",
                  "what you doing", "wat are you doing", "how your day"], fuzzy=True, cutoff=0.85):
        speak("My day is great, because I am helping you. And what about you, what are you up to today?")

    elif m(text, ["are you smart", "are you intelligent", "you are smart", "you smart", "r you smart", "are u smart"], fuzzy=True, cutoff=0.85):
        speak("I try my best. Engineer Marwan built me, so I must be smart. Do you want to test me?")

    elif m(text, ["i am bored", "i'm bored", "im bored", "bored", "i am board", "i'm board"], fuzzy=True, cutoff=0.85):
        speak("Let us fix that. Do you want me to open Spotify or YouTube?")

    elif m(text, ["thank you", "thanks", "thank u", "thanks a lot", "tank you", "than you", "thank you rex", "thanks rex", "thank"], fuzzy=True, cutoff=0.85):
        speak("You are welcome, engineer Marwan. Anything else?")

    elif m(text, ["good morning", "good mourning", "god morning", "ood morning", "good morning rex"], fuzzy=True, cutoff=0.85):
        speak("Good morning engineer Marwan! Did you sleep well?")

    elif m(text, ["good night", "good knight", "god night", "ood night", "goodnight"], fuzzy=True, cutoff=0.85):
        speak("Good night engineer Marwan. Sleep well!")

    elif text and not without_rex(text):
        speak("Yes Marwan, what do you need? How can I help you?")

    elif m(text, ["exit", "quit", "stop listening", "shut down rex", "goodbye", "good bye", "bye", "bye rex"]):
        speak("Goodbye engineer Marwan")
        threading.Timer(3, lambda: os._exit(0)).start()

def recognize_and_run(frames):
    audio = sr.AudioData(np.concatenate(frames).tobytes(), SAMPLE_RATE, 2)
    try:
        text = recognizer.recognize_google(audio, language="en-US")
    except Exception:
        return
    try:
        run_command(text)
    except Exception as e:
        print("Command error:", e)

def internet_ok():
    for host in (("8.8.8.8", 53), ("1.1.1.1", 53)):
        try:
            socket.create_connection(host, timeout=2).close()
            return True
        except OSError:
            continue
    return False

def internet_watcher():
    # tells you when the internet connects, drops, and comes back
    was_online = False
    first_check = True
    fails = 0
    while True:
        ok = internet_ok()
        if ok:
            fails = 0
            if not was_online:
                speak("Internet connected" if first_check else "Internet is back")
                was_online = True
        else:
            fails += 1
            if was_online and fails >= 2:
                speak("Internet disconnected")
                was_online = False
        first_check = False if (ok or fails >= 2) else first_check
        time.sleep(3)

# ---------------- User name (asked once, then remembered) ----------------

NAME_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "user_name.txt")
YES_WORDS = {"yes", "yeah", "yep", "yup", "yea", "yas", "yees", "correct", "right", "sure", "ok", "okay", "ya", "yah", "es", "ass", "yis", "jes"}
NO_WORDS = {"no", "nope", "nah", "wrong", "not", "know", "now", "nay", "naw", "noo"}

def load_user_name():
    try:
        with open(NAME_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""

def save_user_name(name):
    try:
        with open(NAME_FILE, "w", encoding="utf-8") as f:
            f.write(name)
    except Exception as e:
        print("Could not save the name:", e)

def listen_once(seconds=5):
    # records a fixed number of seconds and returns what Google heard (used only for the name question)
    recording = sd.rec(int(seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="int16")
    sd.wait()
    audio = sr.AudioData(recording.tobytes(), SAMPLE_RATE, 2)
    try:
        return norm(recognizer.recognize_google(audio, language="en-US"))
    except Exception:
        return ""

def wait_for_speech():
    time.sleep(0.5)
    while not speech_queue.empty():
        time.sleep(0.2)
    time.sleep(2.5)

def clean_name(text):
    for prefix in ("my name is ", "my name's ", "i am ", "i'm ", "im ", "it is ", "it's ", "this is ", "call me "):
        if text.startswith(prefix):
            text = text[len(prefix):]
    return text.strip().title()

def ask_user_name():
    # asked only when no name is saved yet; the microphone is not used by the main loop at this point
    speak("Hello! I am Rex. What's your name?")
    wait_for_speech()
    for _ in range(5):
        heard = listen_once(5)
        name = clean_name(heard)
        if not name:
            speak("Sorry, I did not catch that. What's your name?")
            wait_for_speech()
            continue
        speak("Did you say " + name + "? Say yes or no")
        wait_for_speech()
        answer = listen_once(4).split()
        if any(w in YES_WORDS for w in answer):
            save_user_name(name)
            return name
        if any(w in NO_WORDS for w in answer):
            speak("OK, let us try again. What's your name?")
            wait_for_speech()
    speak("I will call you engineer Marwan for now")
    return "Marwan"

user_name = load_user_name()
if not user_name:
    user_name = ask_user_name()

print("Welcome " + user_name + "! Rex is online.")
speak("Welcome engineer " + user_name + ". Rex is online. What would you like to do now?")
print("I am listening...")
threading.Thread(target=internet_watcher, daemon=True).start()

frames = []
silent = 0
speaking = False

with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16") as stream:
    while True:
        data, _ = stream.read(int(SAMPLE_RATE * CHUNK_SECONDS))
        loud = np.abs(data).mean() > SILENCE_LEVEL
        if loud:
            speaking = True
            silent = 0
            frames.append(data.copy())
        elif speaking:
            frames.append(data.copy())
            silent += 1
            if silent >= SILENCE_CHUNKS or len(frames) >= MAX_CHUNKS:
                threading.Thread(target=recognize_and_run, args=(frames,), daemon=True).start()
                frames = []
                speaking = False
                silent = 0

How to run: install Python, then run: pip install SpeechRecognition pyautogui sounddevice numpy

Create a file named games.json next to main.py with the full paths of your games.
