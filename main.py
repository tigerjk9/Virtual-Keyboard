"""파이썬으로 제작한 가상 키보드: 웹캠 앞에서 검지를 키 위에 두고 중지를 붙이면 그 글자를 입력한다.

실행: python main.py            (끝내기: 화면에서 Esc 또는 창 닫기)
옵션: --no-send (화면에만 쓰고 실제 키는 보내지 않기), --camera 1, --width 1280 --height 720
"""
import argparse
import functools
import math
import pathlib
import sys
import urllib.error
import zipfile
from collections import namedtuple

import cv2
import cvzone
import numpy as np

keys = [["Q", "W", "E", "R", "T", "Y", "U", "I", "O", "P"],
        ["A", "S", "D", "F", "G", "H", "J", "K", "L", ";"],
        ["Z", "X", "C", "V", "B", "N", "M", ",", ".", "/"]]
SHIFT, LANG, SPACE, BACK, SEND = "⇧", "한/영", "띄어쓰기", "지우기", "보내기"
BOTTOM_ROW = ((SHIFT, 1.5), (LANG, 1.5), (SPACE, 3), (BACK, 1.5), (SEND, 2.5))   # (키, 너비: 글자 키 몇 개만큼)

# 아래 비율은 그린 손으로 정한 값이다. 진짜 손으로 맞춘 값이 아니니 잘 안 맞으면 바꿔도 된다.
PINCH_RATIO = 0.35     # 두 손끝 거리가 손 크기(손목~중지 뿌리)의 이 비율보다 가까우면 '누르기'
RELEASE_RATIO = 0.49   # 이 비율보다 벌어져야 '떼기' (경계에서 떨려 두 번 눌리지 않게)
PINCH_PX = 30          # 손 크기를 못 구했을 때 쓰는 '누르기' 거리(픽셀)
RELEASE_PX = 45        # 손 크기를 못 구했을 때 쓰는 '떼기' 거리(픽셀)
CONFIRM_FRAMES = 2     # 같은 키 위에서 이만큼의 프레임 동안 이어서 붙어 있어야 누른 것으로 본다
LOST_FRAMES = 5        # 손을 이만큼의 프레임 동안 놓쳐도 떼지 않은 것으로 본다
SAME_HAND_RATIO = 0.4  # 두 손의 손끝이 손 크기의 이 비율 안에 겹치면 한 손을 두 번 찾은 것으로 본다
FOLLOW_RATIO = 3.0     # 한 프레임에 손 크기의 이 배수보다 멀리 가면 다른 손으로 본다(안 보인 프레임마다 조금씩 늘린다)
JUMP_RATIO = 1.0       # 한 프레임에 손 크기의 이 배수보다 멀리 튀면 다른 손일 수 있으니, 떨어진 것을 다시 봐야 누른다
HANDOVER_FRAMES = 30   # 치던 손이 이만큼의 프레임 동안 누르지 않아야 다른 손이 이어서 칠 수 있다

WINDOW = "Virtual Keyboard"
FONT = pathlib.Path(__file__).resolve().parent / "fonts" / "screen-font.ttf"
KEEPS_HANGUL = sys.platform in ("win32", "darwin")   # 리눅스(X11)에서는 pynput이 한글을 틀리게 넣는다
TEXT = {
    "idle": "검지로 키를 가리키고 중지를 붙이면 눌러요",
    "sends_next": "‘{}’ 조합 중: 다음 글자나 띄어쓰기를 누르면 보내요",
    "done_next": "‘{}’ 조합 중: 다음 글자나 띄어쓰기를 누르면 완성돼요",
    "on": "보내기 켬: 클릭해 둔 창으로 글자가 들어가요 · 끝내기 Esc",
    "off": "보내기 끔: 이 화면에만 써요 · 끝내기 Esc",
    "no_hangul": "보내기 켬: 영어만 보내고 한글은 이 화면에만 써요(리눅스) · 끝내기 Esc",
    "echo": "글자가 이 창으로 들어왔어요. 글자를 받을 창을 클릭하세요",
    "failed": "다른 창으로 보내지 못했어요. 이 화면에만 반영했어요",
    "locked": "--no-send로 시작해서 켤 수 없어요. 옵션 없이 다시 실행하세요",
    "no_keyboard": "이 컴퓨터에서 키 보내기를 준비하지 못해 켤 수 없어요",
    "no_font": "글꼴을 읽지 못해 한글 자판을 쓸 수 없어요",
}
# 한글 글꼴을 못 읽었을 때 대신 쓰는 말
FALLBACK = {LANG: "KOR", SPACE: "SPACE", BACK: "DEL", "보내기 켬": "SEND ON", "보내기 끔": "SEND OFF"}

Hand = namedtuple("Hand", "tips size")   # tips: (검지 끝, 중지 끝), size: 손 크기(픽셀) 또는 None


# ---- 한글 두벌식 ----

CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
JUNG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
JONG = ["", *"ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"]
DOUBLE = {"ㅗㅏ": "ㅘ", "ㅗㅐ": "ㅙ", "ㅗㅣ": "ㅚ", "ㅜㅓ": "ㅝ", "ㅜㅔ": "ㅞ", "ㅜㅣ": "ㅟ", "ㅡㅣ": "ㅢ",
          "ㄱㅅ": "ㄳ", "ㄴㅈ": "ㄵ", "ㄴㅎ": "ㄶ", "ㄹㄱ": "ㄺ", "ㄹㅁ": "ㄻ", "ㄹㅂ": "ㄼ", "ㄹㅅ": "ㄽ",
          "ㄹㅌ": "ㄾ", "ㄹㅍ": "ㄿ", "ㄹㅎ": "ㅀ", "ㅂㅅ": "ㅄ"}
JAMO = dict(zip("QWERTYUIOPASDFGHJKLZXCVBNM", "ㅂㅈㄷㄱㅅㅛㅕㅑㅐㅔㅁㄴㅇㄹㅎㅗㅓㅏㅣㅋㅌㅊㅍㅠㅜㅡ"))
SHIFT_JAMO = {**JAMO, **dict(zip("QWERTOP", "ㅃㅉㄸㄲㅆㅒㅖ"))}


class Hangul:
    """낱자를 모아 글자를 만든다. 완성된 글자만 내보내므로 다른 창에 보낸 글자를 고칠 일이 없다."""
    def __init__(self):
        self.jamo = []      # 조합 중인 글자의 낱자(누른 순서)

    def parts(self):
        """(첫소리, 가운뎃소리, 끝소리). 없는 자리는 빈 문자열."""
        first = self.jamo[0] if self.jamo and self.jamo[0] in CHO else ""
        rest = self.jamo[1:] if first else self.jamo
        middle = "".join(j for j in rest if j in JUNG)
        last = "".join(j for j in rest if j not in JUNG)
        return first, DOUBLE.get(middle, middle), DOUBLE.get(last, last)

    def text(self):
        first, middle, last = self.parts()
        if first and middle:
            return chr(0xAC00 + (CHO.index(first) * 21 + JUNG.index(middle)) * 28 + JONG.index(last))
        return first + middle

    def add(self, jamo):
        """낱자를 하나 더한다. 앞 글자가 완성됐으면 그 글자를, 아니면 빈 문자열을 돌려준다."""
        first, middle, last = self.parts()
        if jamo in JUNG and last:       # 도깨비불: 받침(겹받침이면 뒤쪽)이 다음 글자의 첫소리가 된다
            moved = self.jamo.pop()
            done, self.jamo = self.text(), [moved, jamo]
            return done
        if jamo in JUNG:
            joins = not middle or middle + jamo in DOUBLE
        else:
            joins = first and middle and (jamo in JONG if not last else last + jamo in DOUBLE)
        done = "" if joins else self.flush()
        self.jamo.append(jamo)
        return done

    def back(self):
        """마지막 낱자를 지운다. 조합 중인 글자가 없으면 False."""
        return bool(self.jamo and self.jamo.pop())

    def flush(self):
        done, self.jamo = self.text(), []
        return done


# ---- 키 ----

class Button():
    def __init__(self, pos, text, size=(85, 85)):
        self.pos = pos
        self.size = size
        self.text = text

    def contains(self, point):
        x, y = self.pos
        w, h = self.size
        return x < point[0] < x + w and y < point[1] < y + h


def make_buttons(width=None, height=None):
    """화면 크기에 맞춘 키 목록. 크기를 안 주면 옛 자리의 글자 키 30개만 만든다."""
    if width is None:
        return [Button([100 * j + 50, 100 * i + 50], key)
                for i, row in enumerate(keys) for j, key in enumerate(row)]
    # 맨 아랫줄도 화면 높이의 70% 안에 둔다. 더 아래면 손목이 화면 밖으로 나가 손 인식이 끊긴다
    step_x = width * 0.092
    step_y = min(height * 0.14, step_x * 1.15)
    gap = step_x * 0.15
    left, top = (width - step_x * 10 + gap) / 2, height * 0.07
    buttonList = []
    for i, row in enumerate([[(key, 1) for key in row] for row in keys] + [BOTTOM_ROW]):
        column = 0
        for key, span in row:
            pos = [int(left + step_x * column), int(top + step_y * i)]
            buttonList.append(Button(pos, key, [int(step_x * span - gap), int(step_y - gap)]))
            column += span
    return buttonList


# ---- 손 읽기 ----

def hand_size(points):
    """손 크기(픽셀): 손목(0)~중지 뿌리(9), 손이 누워 짧아 보이면 손바닥 너비(5~17). 못 구하면 None."""
    if len(points) < 18:
        return None
    return max(math.dist(points[a][:2], points[b][:2]) for a, b in ((0, 9), (5, 17))) or None


def find_hands(detector, img):
    """보이는 손을 모두 Hand 목록으로 돌려준다.

    findPosition이 있는 옛 cvzone(손 하나)과 findHands가 손 목록을 돌려주는 cvzone을 모두 받는다.
    """
    if hasattr(detector, "findPosition"):
        img = detector.findHands(img)
        found = [detector.findPosition(img)[0]]
    else:
        # draw=False: 키와 헷갈리는 보라색 손 테두리를 그리지 않게. 1.5는 이때 손 목록만 돌려준다
        found = detector.findHands(img, draw=False, flipType=False)
        if isinstance(found, tuple):
            found, img = found
        found = [hand["lmList"] for hand in found]
    return [Hand((tuple(p[8][:2]), tuple(p[12][:2])), hand_size(p)) for p in found if p], img


def finger_tips(detector, img):
    """첫 번째 손의 검지 끝(8)과 중지 끝(12)의 (x, y)를 돌려준다. 손이 안 보이면 None."""
    hands, img = find_hands(detector, img)
    return (hands[0].tips if hands else None), img


def drop_twins(hands):
    """손 인식이 한 손을 두 번 찾았으면 하나만 남긴다."""
    kept = []
    for hand in hands:
        if not any(hand.size and max(map(math.dist, hand.tips, other.tips)) < hand.size * SAME_HAND_RATIO
                   for other in kept):
            kept.append(hand)
    return kept


class Typist:
    """한 손의 손가락 위치를 받아 언제 글자를 입력할지 정한다.

    손가락을 붙인 순간 한 번만 입력한다. 다시 입력하려면 손가락을 뗐다가 붙인다.
    손 크기를 알면 거리를 손 크기의 비율로 재고, 한 프레임만 붙은 것으로 잘못 읽힌 것은 무시한다.
    모르면 PINCH_PX·RELEASE_PX로 재고 바로 입력한다. 손을 LOST_FRAMES까지 놓쳐도 떼지 않은 것으로 본다.
    """

    def __init__(self, buttonList):
        self.buttonList = buttonList
        self.pinching = False
        self.pressed = None   # 이번에 붙여서 입력한 키(붙이고 있는 동안 초록으로 보임)
        self.lost = 0
        self.start = None     # 붙이기 시작한 키
        self.count = 0        # 그 키 위에서 이어서 붙어 있던 프레임 수
        self.ready = False    # 떨어져 있는 것을 본 적이 있는가. 붙인 채 나타난 손은 입력하지 않는다

    def step(self, tips, size=None):
        """돌려주는 값: (가리키는 키, 이번에 입력할 키). 없으면 None."""
        if tips is None:
            self.lost += 1      # 몇 프레임 놓친 것으로는 세던 수(count)를 버리지 않는다
            if self.lost > LOST_FRAMES:
                self.pinching = self.ready = False
                self.pressed, self.count = None, 0
            return None, None
        self.lost = 0
        hover = next((b for b in self.buttonList if b.contains(tips[0])), None)
        d = math.dist(*tips)
        near, far = (size * PINCH_RATIO, size * RELEASE_RATIO) if size else (PINCH_PX, RELEASE_PX)
        fire = None
        if d > far:
            self.pinching, self.pressed = False, None
        if d >= near:
            self.count, self.ready = 0, True
        elif not self.pinching:
            # 키 밖에서 붙이기 시작했으면(start가 None) 키 위로 미끄러져 들어와도 입력하지 않는다
            if self.count == 0 or (self.start is not None and hover is not self.start):
                self.start, self.count = hover, 0
            self.count += 1
            if self.count >= (CONFIRM_FRAMES if size else 1):
                self.pinching = True
                if self.ready or not size:
                    fire = self.pressed = self.start
        return hover, fire


class Track:
    """프레임이 바뀌어도 같은 손인지 이어 주는 기록. 손마다 Typist를 따로 둔다."""
    def __init__(self, hand, buttonList):
        self.tips, self.size = hand
        self.home = None        # 마지막으로 누군가 키를 눌렀을 때의 검지 끝
        self.missed = 0         # 연달아 안 보인 프레임 수
        self.hover = None
        self.typist = Typist(buttonList)

    def rests(self):
        """누군가 키를 누른 뒤로 거의 움직이지 않은 손(쉬는 손)인가."""
        return self.home is not None and math.dist(self.home, self.tips[0]) <= (self.size or 0) * JUMP_RATIO

    def see(self, hand, distance):
        """이번 프레임의 손을 잇는다. 다른 손일 수 있을 만큼 멀리 튀었으면 True."""
        jumped = bool(self.size) and distance > self.size * JUMP_RATIO
        if jumped:
            self.typist.ready, self.typist.count = False, 0
        self.tips, self.size, self.missed = hand.tips, hand.size or self.size, 0
        return jumped


# ---- 다른 창으로 보내기 ----

def send_key(keyboard, text):
    # 눌렀으면 반드시 뗀다(떼지 않으면 운영체제에 키가 눌린 채로 남을 수 있다)
    try:
        keyboard.press(text)
    finally:
        keyboard.release(text)


def plain_key(char):
    """윈도우·맥에서 키 자리가 아니라 글자 그대로 보내는 키. 다른 곳에서는 글자를 그대로 돌려준다.

    pynput은 소문자와 문장 부호를 실제 키로 보내서, 입력기가 한글이면 두 글자가 한글 한 글자로 합쳐질 수 있다.
    그러면 보낸 글자 수가 어긋나 지우기가 남의 글까지 지운다.
    """
    if not KEEPS_HANGUL:
        return char
    from pynput.keyboard import KeyCode

    class PlainKey(KeyCode):
        def _parameters(self, is_press):                    # 윈도우: KEYEVENTF_UNICODE(4), KEYUP(2)
            return {"dwFlags": 4 if is_press else 6, "wVk": 0, "wScan": ord(self.char)}

        def _event(self, modifiers, mapping, is_pressed):   # 맥: 키 자리 표를 비우면 글자로 보낸다
            return super()._event(modifiers, {}, is_pressed)

    return PlainKey.from_char(char)


@functools.lru_cache(maxsize=1)
def x_display():
    from Xlib.display import Display
    return Display()


def focused_window():
    """글자가 들어갈 창을 (창 번호, 프로그램 번호)로 돌려준다. 하나라도 알 수 없으면 None.

    X11은 프로그램을 껐다 켜면 창 번호를 다시 쓰므로 창 번호만으로는 같은 창인지 알 수 없다.
    """
    try:
        if sys.platform == "win32":
            import ctypes
            user32, pid = ctypes.windll.user32, ctypes.c_ulong(0)
            window = user32.GetForegroundWindow()
            user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
            pid = pid.value
        elif sys.platform == "darwin":
            import Quartz
            windows = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0)
            front = next(w for w in windows if w["kCGWindowLayer"] == 0)
            window, pid = front["kCGWindowNumber"], front["kCGWindowOwnerPID"]
        else:
            # 프로그램이 스스로 적는 _NET_WM_PID는 없는 창(Tk 등)이 있어, X 서버가 아는 번호를 묻는다
            window = x_display().get_input_focus().focus.id
            pid = x_display().res_query_client_ids([(window, 2)]).ids[0].value[0]     # 2: LocalClientPID
        return (window, pid) if window and pid > 0 else None
    except Exception:       # 창을 모르면 지우기를 보내지 않을 뿐이라 이유를 가리지 않는다
        return None


def send_backspace(keyboard):
    """지우기를 보낸다. 리눅스에서는 글자와 같은 길(XSendEvent)로 보낸다.

    pynput은 글자는 XSendEvent, 지우기 같은 특수키는 XTEST로 보낸다. xterm처럼 XSendEvent를 버리는 창에서는
    글자는 안 들어가고 지우기만 들어가 남의 글이 지워진다. 같은 길로 보내면 둘 다 들어가거나 둘 다 버려진다.
    """
    if KEEPS_HANGUL:
        from pynput.keyboard import Key
        send_key(keyboard, Key.backspace)
        return
    from Xlib import X, XK
    from Xlib.protocol import event
    display = x_display()
    window = display.get_input_focus().focus
    code = display.keysym_to_keycode(XK.XK_BackSpace)
    for kind in (event.KeyPress, event.KeyRelease):
        window.send_event(kind(detail=code, state=0, time=0, root=display.screen().root, window=window, child=X.NONE,
                               same_screen=0, root_x=0, root_y=0, event_x=0, event_y=0))
    display.sync()


class Writer:
    """글상자의 글과, 그 가운데 다른 창에 실제로 보낸 글자를 함께 기억한다."""
    def __init__(self, keyboard=None, locked="locked"):
        self.keyboard = keyboard
        self.on = keyboard is not None
        self.locked = locked    # 보내기를 켤 수 없는 까닭(TEXT의 이름)
        self.text = ""
        self.sent = []          # 글자마다: 지금 선택된 창에 보낸 글자인가(지우기는 이 글자에만 보낸다)
        self.window = None
        self.problem = None

    def look(self):
        """창이 바뀌었거나 어느 창인지 모르면 보낸 글자를 0부터 다시 센다."""
        window = focused_window()
        if window is None or window != self.window:
            self.sent = [False] * len(self.sent)
        self.window = window

    def attempt(self, send, *args):
        try:
            send(self.keyboard, *args)
            return True
        except Exception as error:      # 창이 닫히거나 권한이 없어도 앱은 계속 돈다
            print(f"다른 창으로 보내지 못했어요. 까닭: {type(error).__name__}")
            self.problem = "failed"
            return False

    def write(self, text, allowed=True):
        for char in text:
            sent = False
            if self.on and allowed:
                self.look()
                sent = self.attempt(lambda keyboard: send_key(keyboard, plain_key(char)))
            self.text += char
            self.sent.append(sent)

    def erase(self):
        if not self.text:
            return
        self.look()
        self.text = self.text[:-1]
        if self.sent.pop() and self.on:
            self.attempt(send_backspace)

    def toggle(self):
        if self.keyboard is None:
            self.problem = self.locked
            return
        self.on = not self.on
        self.sent = [False] * len(self.sent)


# ---- 가상 키보드의 상태 ----

class Board:
    """키·손·글의 상태."""
    def __init__(self, width, height, writer=None):
        self.writer = writer or Writer()
        self.hangul = Hangul()
        self.korean = self.shift = False
        self.resize(width, height)

    def resize(self, width, height):
        self.frame = width, height
        self.buttons = make_buttons(width, height)
        self.tracks = []
        self.owner = None       # 치고 있는 손
        self.quiet = 0          # 마지막으로 누른 뒤 지난 프레임 수

    def can_send(self):
        return self.writer.on and (KEEPS_HANGUL or not self.korean)

    def follow(self, hands):
        """이번 프레임의 손을 직전 손끝에 가장 가까운 기록에 이어 붙인다."""
        pairs = sorted((math.dist(track.tips[0], hand.tips[0]), t, h)
                       for t, track in enumerate(self.tracks) for h, hand in enumerate(hands))
        seen, used = set(), set()
        for distance, t, h in pairs:
            size, reach = self.tracks[t].size, FOLLOW_RATIO + self.tracks[t].missed / 2
            if t in seen or h in used or (size and distance > size * reach):
                continue
            if self.tracks[t].see(hands[h], distance) and self.owner is self.tracks[t]:
                self.owner = None
            seen.add(t)
            used.add(h)
        for t, track in enumerate(self.tracks):
            if t not in seen:
                track.missed += 1
        self.tracks = [t for t in self.tracks if t.missed <= LOST_FRAMES]
        self.tracks += [Track(hand, self.buttons) for h, hand in enumerate(hands) if h not in used]

    def update(self, hands):
        """한 프레임만큼 진행한다. 한 번에 한 손만 칠 수 있다."""
        self.follow(drop_twins(hands))
        self.quiet += 1
        for track in self.tracks:
            track.hover, fire = track.typist.step(None if track.missed else track.tips, track.size)
            if fire is None:
                continue
            busy = self.owner in self.tracks and not self.owner.missed and self.quiet <= HANDOVER_FRAMES
            if track is not self.owner and len(self.tracks) > 1 and (busy or track.rests()):
                track.typist.pressed = None
                continue
            self.owner, self.quiet = track, 0
            for other in self.tracks:
                other.home = other.tips[0]
            self.press(fire.text)

    def press(self, key):
        writer, self.writer.problem = self.writer, None
        allowed = self.can_send()
        if key == SHIFT:
            self.shift = not self.shift
        elif key == BACK:
            if not self.hangul.back():
                writer.erase()
        elif key == SEND:
            # 조합 중이던 글자는 보내지 않고 화면에만 남긴다(끄는 순간 새로 보내는 일이 없게)
            writer.write(self.hangul.flush(), False)
            writer.toggle()
        elif self.korean and key in JAMO:
            writer.write(self.hangul.add((SHIFT_JAMO if self.shift else JAMO)[key]), allowed)
            self.shift = False      # 한글은 한 글자만, 영어는 다시 누를 때까지
        else:
            writer.write(self.hangul.flush(), allowed)
            if key == LANG:
                if load_font(20) is None:
                    writer.problem = "no_font"
                else:
                    self.korean, self.shift = not self.korean, False
            else:
                writer.write(" " if key == SPACE else key.lower() if self.shift else key, allowed)

    def face(self, key):
        """키에 보일 (글, 모양)."""
        if key == SEND:
            return ("보내기 켬", "key") if self.writer.on else ("보내기 끔", "off")
        if key == SHIFT:
            return key, "on" if self.shift else "key"
        if key in JAMO:
            if self.korean:
                key = (SHIFT_JAMO if self.shift else JAMO)[key]
            elif self.shift:
                key = key.lower()
        return key, "key"

    def messages(self):
        """화면 아래 두 줄: (지금 할 일, 보내기 상태)."""
        composing = self.hangul.text()
        if self.writer.problem:
            guide = TEXT[self.writer.problem]
        elif composing:
            guide = TEXT["sends_next" if self.can_send() else "done_next"].format(spell(composing))
        else:
            guide = TEXT["idle"]
        return guide, TEXT["on" if self.can_send() else "no_hangul" if self.writer.on else "off"]


# ---- 그리기: 그림 조각(tile)은 한 번 만들어 두고 다시 쓴다 ----

DARK, PLATE, LIGHT, WHITE, YELLOW = (45, 10, 45), (40, 22, 40), (255, 225, 255), (255, 255, 255), (0, 220, 255)
FILLS = {"key": ((255, 0, 255), 115), "on": ((175, 0, 175), 190), "off": ((60, 60, 60), 190),
         "hover": ((175, 0, 175), 190), "press": ((0, 190, 0), 200)}   # 모양: (색 BGR, 불투명도 0~255)


@functools.lru_cache(maxsize=1)
def font_whole():
    """글꼴 파일이 있고 끝까지 온전한가. 잘린 글꼴은 열리기는 해도 글자를 그리다 오류를 낸다."""
    try:
        data = FONT.read_bytes()
    except OSError:
        return False
    number = lambda at: int.from_bytes(data[at:at + 4], "big")
    tables = range(12, 12 + 16 * int.from_bytes(data[4:6], "big"), 16)
    return len(tables) > 0 and all(0 < number(t + 8) + number(t + 12) <= len(data) for t in tables)


@functools.lru_cache(maxsize=None)
def load_font(px):
    """화면 글꼴. Pillow나 글꼴 파일을 못 읽으면 None(한글만 빠지고 영어 자판은 그대로 돈다)."""
    try:
        from PIL import ImageFont
        font = ImageFont.truetype(str(FONT), px) if font_whole() else None
        return font if font is not None and font.getmask("한").getbbox() else None
    except (ImportError, OSError, ValueError):
        return None


@functools.lru_cache(maxsize=4096)
def spell(char):
    """글꼴에 없는 드문 음절은 화면에서만 낱자로 풀어 쓴다(똠 -> 또ㅁ). 보내는 글자는 바뀌지 않는다."""
    font = load_font(20)
    if font is None or not "가" <= char <= "힣":
        return char
    has = lambda c: bytes(font.getmask(c)) != bytes(font.getmask("\uffff"))
    number = ord(char) - 0xAC00
    last = JONG[number % 28]
    if has(char):
        return char
    base = chr(ord(char) - number % 28)
    return (base if last and has(base) else CHO[number // 588] + JUNG[number % 588 // 28]) + last


def text_width(text, px):
    font = load_font(px)
    if font is not None:
        return math.ceil(font.getlength(text))
    return cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, px / 30, max(1, px // 10))[0][0]


def text_mask(text, px):
    """글자 모양(0~255). 높이는 글자와 상관없이 같다. 빈 글이거나 그릴 수 없으면 None."""
    font = load_font(px)
    if font is None:
        text = FALLBACK.get(text, text)
    width = text_width(text, px) + 2 if text else 0
    if width < 3 or (font is None and not text.isascii()):
        return None
    if font is not None:
        from PIL import Image, ImageDraw
        try:
            _, top, _, bottom = font.getbbox("가Hgj")
            image = Image.new("L", (width, bottom - top))
            ImageDraw.Draw(image).text((1, -top), text, fill=255, font=font)
            return np.array(image)
        except (OSError, ValueError):
            return None
    mask = np.zeros((px + px // 3, width), np.uint8)
    cv2.putText(mask, text, (1, px), cv2.FONT_HERSHEY_SIMPLEX, px / 30, 255, max(1, px // 10), cv2.LINE_AA)
    return mask


def fit_mask(text, px, width):
    """너비 안에 들어가게 글자를 줄인 text_mask."""
    mask = text_mask(text, px)
    while mask is not None and mask.shape[1] > width and px > 6:
        px -= 1
        mask = text_mask(text, px)
    return mask


def put_mask(color, alpha, mask, x, y, ink):
    """조각(color, alpha)의 (x, y)에 글자를 ink 색으로 얹는다. 조각을 벗어난 부분은 자른다."""
    x, y = max(0, int(x)), max(0, int(y))
    mask = mask[:color.shape[0] - y, :color.shape[1] - x]
    part = np.s_[y:y + mask.shape[0], x:x + mask.shape[1]]
    m = mask[..., None] / 255
    color[part] = color[part] * (1 - m) + np.array(ink) * m
    alpha[part] = np.maximum(alpha[part], mask)


def finish(color, alpha):
    """붙이기 빠른 꼴로 바꾼다: (색×불투명도, 255-불투명도)."""
    a = alpha[..., None]
    return np.round(color * (a / 255)).astype(np.uint8), np.repeat(255 - a, 3, axis=2)


def paste(img, tile, x, y):
    """조각을 (x, y)에 섞어 붙인다. 화면 밖으로 나간 부분은 자른다. 조각이 없으면 아무것도 안 한다."""
    if tile is None:
        return
    ink, keep = tile
    h, w = ink.shape[:2]
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, img.shape[1]), min(y + h, img.shape[0])
    if x0 < x1 and y0 < y1:
        part = np.s_[y0 - y:y1 - y, x0 - x:x1 - x]
        img[y0:y1, x0:x1] = cv2.add(cv2.multiply(img[y0:y1, x0:x1], keep[part], scale=1 / 255), ink[part])


@functools.lru_cache(maxsize=512)
def key_tile(kind, w, h):
    """글자를 뺀 키 그림. key: 보통, on: 켜진 ⇧, off: 꺼진 보내기, hover: 가리킴, press: 누름."""
    t = max(1, min(w, h) // 30)
    line = t * (5 if kind in ("hover", "press") else 2)
    # 짙은 테두리는 밝은 벽에서, 그 안의 밝은 선은 어두운 벽에서 키를 드러낸다. 가리키면 밝은 선이 굵어진다
    color = np.full((h, w, 3), DARK, np.uint8)
    alpha = np.full((h, w), 255, np.uint8)
    color[t * 2:h - t * 2, t * 2:w - t * 2] = LIGHT
    inner = np.s_[t * 2 + line // 2:h - t * 2 - line // 2, t * 2 + line // 2:w - t * 2 - line // 2]
    color[inner], alpha[inner] = FILLS[kind]
    if kind == "key":
        cvzone.cornerRect(color, (t * 2, t * 2, w - t * 4, h - t * 4), l=min(w, h) // 6, t=t * 2, rt=0)
    elif kind == "on":          # 켜진 ⇧는 아래에 밝은 막대
        bar = np.s_[h - t * 9:h - t * 6, w // 4:w - w // 4]
        color[bar], alpha[bar] = WHITE, 255
    elif kind == "press":       # 누르면 네 귀퉁이에 세모
        c, e = min(w, h) // 3, t * 2
        for x, y, dx, dy in ((e, e, c, c), (w - e, e, -c, c), (e, h - e, c, -c), (w - e, h - e, -c, -c)):
            corner = np.array([[x, y], [x + dx, y], [x, y + dy]], np.int32)
            cv2.fillPoly(color, [corner], WHITE)
            cv2.fillPoly(alpha, [corner], 255)
    return finish(color, alpha)


@functools.lru_cache(maxsize=512)
def label_tile(label, w, h):
    """키에 쓰인 글자 그림. 손끝 표시보다 위에 따로 얹는다. 그릴 수 없으면 None."""
    if label == SHIFT:          # 글꼴에 없는 화살표라 직접 그린다
        s = int(min(w, h) * 0.5)
        arrow = np.array([[.5, .05], [.95, .5], [.7, .5], [.7, .95], [.3, .95], [.3, .5], [.05, .5]])
        mask = np.zeros((s, s), np.uint8)
        cv2.polylines(mask, [(arrow * s).astype(np.int32)], True, 255, max(2, s // 9), cv2.LINE_AA)
    else:
        scale = 0.5 if len(label) > 1 or label.isascii() and label.isalpha() else 0.65     # 낱자와 문장 부호는 크게
        mask = fit_mask(label, max(8, int(h * scale)), int(w * 0.8))
    if mask is None:
        return None
    # 글자 둘레를 짙게 둘러 어떤 벽·손 위에서도 읽히게
    r = max(2, h // 22)
    alpha = cv2.copyMakeBorder(mask, r, r, r, r, cv2.BORDER_CONSTANT)
    alpha = cv2.dilate(alpha, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (r * 2 + 1, r * 2 + 1)))
    color = np.full((*alpha.shape, 3), DARK, np.uint8)
    put_mask(color, alpha, mask, r, r, WHITE)
    return finish(color, alpha)


@functools.lru_cache(maxsize=16)
def bar_tile(text, w, h):
    """어두운 띠에 흰 글자. 글꼴이 없으면 None."""
    mask = fit_mask(text, max(8, int(h * 0.62)), w - h // 2)
    if mask is None:
        return None
    color, alpha = np.full((h, w, 3), PLATE, np.uint8), np.full((h, w), 215, np.uint8)
    put_mask(color, alpha, mask, (w - mask.shape[1]) / 2, (h - mask.shape[0]) / 2, WHITE)
    return finish(color, alpha)


@functools.lru_cache(maxsize=4)
def text_tile(text, composing, w, h):
    """글상자. 길면 끝부분만 보인다. 조합 중인 글자에는 밑줄을 긋는다."""
    color, alpha = np.full((h, w, 3), DARK, np.uint8), np.full((h, w), 255, np.uint8)
    t = max(1, h // 30)
    color[t * 2:h - t * 2, t * 2:w - t * 2] = LIGHT
    color[t * 3:h - t * 3, t * 3:w - t * 3] = PLATE
    alpha[t * 3:h - t * 3, t * 3:w - t * 3] = 215
    px, x = max(8, int(h * 0.55)), h // 4
    shown, tail = "".join(map(spell, text[-100:])), spell(composing)
    while shown and text_width(shown + tail, px) > w - h * 0.6:
        shown = shown[1:]
    mask = text_mask(shown + tail, px)
    if mask is not None:
        put_mask(color, alpha, mask, x, (h - mask.shape[0]) / 2, WHITE)
    end = x + (text_width(shown + tail, px) if shown + tail else 0)
    low = int(h * 0.82)
    marks = [np.s_[int(h * 0.2):low, end + t * 2:end + t * 4]]      # 글자가 들어갈 자리
    if tail:
        marks.append(np.s_[low:low + t * 2, end - text_width(tail, px):end])
    for part in marks:
        color[part], alpha[part] = YELLOW, 255
    return finish(color, alpha)


def draw_label(img, button, label):
    (x, y), (w, h) = button.pos, button.size
    tile = label_tile(label, w, h)
    if tile is not None:
        paste(img, tile, x + (w - tile[0].shape[1]) // 2, y + (h - tile[0].shape[0]) // 2)


def drawAll(img, buttonList):
    for button in buttonList:
        paste(img, key_tile("key", *button.size), *button.pos)
        draw_label(img, button, button.text)
    return img


def draw_pointed(img, button, pressed):
    """가리키는 키는 굵은 흰 테두리, 누른 키는 더 크게 초록과 귀퉁이 세모로."""
    (x, y), (w, h) = button.pos, button.size
    grow = max(3, h // 14) if pressed else 0
    paste(img, key_tile("press" if pressed else "hover", w + grow * 2, h + grow * 2), x - grow, y - grow)


def draw_text(img, text, composing=""):
    """글상자를 화면 크기에 맞춘 키보드 바로 아래에 그린다."""
    height, width = img.shape[:2]
    buttonList = make_buttons(width, height)
    (left, _), (right, bottom), size = buttonList[0].pos, buttonList[-1].pos, buttonList[-1].size
    paste(img, text_tile(text[-100:], composing, right + size[0] - left, size[1]), left, bottom + int(size[1] * 1.25))


def draw_state(img, hover, pressed, finalText):
    if hover is not None:
        draw_pointed(img, hover, pressed)
        draw_label(img, hover, hover.text)
    draw_text(img, finalText)
    return img


def draw_tips(img, tips, pinched):
    """손끝 표시: 떨어져 있으면 흰 고리 두 개(누르는 검지는 속에 점), 붙이면 노란 마름모 하나."""
    r = max(6, min(img.shape[:2]) // 60)     # 세로로 긴 화면은 키가 작으므로 짧은 쪽에 맞춘다
    if pinched:
        (x, y), r = tips[0], int(r * 1.6)
        shape = np.array([[x, y - r], [x + r, y], [x, y + r], [x - r, y]], np.int32)
        cv2.fillPoly(img, [shape], YELLOW, cv2.LINE_AA)
        cv2.polylines(img, [shape], True, DARK, max(2, r // 5), cv2.LINE_AA)
        return
    for tip in tips:
        cv2.circle(img, tip, r, DARK, max(4, r // 2), cv2.LINE_AA)
        cv2.circle(img, tip, r, WHITE, max(2, r // 5), cv2.LINE_AA)
    cv2.circle(img, tips[0], max(2, r // 3), YELLOW, cv2.FILLED, cv2.LINE_AA)


def render(img, board):
    """한 프레임의 화면 전체를 img 위에 그린다."""
    for button in board.buttons:
        paste(img, key_tile(board.face(button.text)[1], *button.size), *button.pos)
    for track in board.tracks:
        if track.hover is not None:
            draw_pointed(img, track.hover, track.hover is track.typist.pressed)
    for track in board.tracks:
        if not track.missed:
            draw_tips(img, track.tips, track.typist.pinching)
    for button in board.buttons:        # 손끝 표시가 글자를 가리지 않게 글자를 나중에 쓴다
        draw_label(img, button, board.face(button.text)[0])
    draw_text(img, board.writer.text, board.hangul.text())
    width, height = board.frame
    bar = max(16, int(min(height * 0.055, width * 0.055)))
    for i, text in enumerate(reversed(board.messages())):
        paste(img, bar_tile(text, width, bar), 0, height - bar * (i + 1))
    return img


# ---- 실행 ----

def model_broken(path):
    """손 인식 모델(zip 꼴)이 받다 만 것처럼 깨졌는가."""
    try:
        with zipfile.ZipFile(path) as model:
            return model.testzip() is not None
    except zipfile.BadZipFile:
        return True


def make_detector():
    """손 인식기를 만든다. 모델 파일을 못 받았거나 깨졌으면 까닭을 알려 주고 None. 다른 오류는 그대로 낸다."""
    from cvzone.HandTrackingModule import HandDetector

    model = pathlib.Path(getattr(HandDetector, "MODEL_NAME", "hand_landmarker.task")).resolve()
    had_model = model.exists()
    try:
        return HandDetector(detectionCon=0.8, maxHands=2)
    except Exception as error:
        if not had_model and isinstance(error, (urllib.error.URLError, ConnectionError, TimeoutError)):
            model.unlink(missing_ok=True)   # 받다 만 파일이 남으면 다음 실행도 실패한다
            print("손 인식 모델 파일을 인터넷에서 받지 못했어요. 처음 한 번은 인터넷이 필요해요.\n"
                  "인터넷 연결을 확인하고 다시 실행하세요. 한 번 받아 두면 다음부터는 인터넷 없이도 돼요.\n"
                  f"  받을 곳: {model}\n  까닭: {error}")
            return None
        if model.exists() and model_broken(model):
            print("손 인식 모델 파일이 깨져 있어요. 받는 도중에 끊긴 것 같아요.\n"
                  "아래 파일을 지우고, 인터넷에 연결한 뒤 다시 실행하세요. 그러면 새로 받아요.\n"
                  f"  지울 파일: {model}")
            return None
        raise


def make_writer(no_send):
    if no_send:
        return Writer()
    try:
        from pynput.keyboard import Controller
        return Writer(Controller())
    except Exception as error:      # 화면 서버나 권한이 없을 때. 화면에 쓰는 것은 그대로 된다
        print(f"다른 창으로 키를 보낼 준비를 하지 못해 화면에만 써요. 까닭: {type(error).__name__}: {error}")
        return Writer(locked="no_keyboard")


def window_visible():
    """창이 보이면 1 이상, 닫혔으면 0. 창이 이미 사라져 물을 수 없으면 None."""
    try:
        return cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE)
    except cv2.error:       # OpenCV 5의 리눅스(Qt) 창은 닫힌 뒤에 물으면 오류를 낸다
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(description="가상 키보드: 손가락으로 글자 입력하기")
    parser.add_argument("--no-send", action="store_true", help="화면에만 쓰고 실제 키는 보내지 않기")
    parser.add_argument("--camera", type=int, default=0, help="카메라 번호 (기본 0)")
    parser.add_argument("--width", type=int, default=1280, help="카메라 가로 해상도 (기본 1280)")
    parser.add_argument("--height", type=int, default=720, help="카메라 세로 해상도 (기본 720)")
    args = parser.parse_args(argv)

    cap = cv2.VideoCapture(args.camera)
    if not cap.isOpened():
        print(f"카메라 {args.camera}번을 열 수 없어요. 웹캠이 연결됐는지, 다른 프로그램이 쓰고 있지 않은지 확인하세요."
              " 다른 카메라는 --camera 1 처럼 번호를 바꿔 보세요.")
        cap.release()
        return 1
    try:
        cap.set(3, args.width)
        cap.set(4, args.height)
        detector = make_detector()
        if detector is None:
            return 1
        writer = make_writer(args.no_send)
        if load_font(20) is None:
            print("화면 글꼴(fonts/screen-font.ttf)이나 Pillow를 읽지 못해 안내 글과 한글 자판 없이 실행해요.")
        if args.no_send:
            print("--no-send: 글자는 화면에만 써요.")
        elif writer.on:
            print("창이 뜨면 글자를 받을 창(메모장 등)을 클릭하세요. 글자는 지금 선택된 창으로 들어가요."
                  + ("" if KEEPS_HANGUL else " 리눅스에서는 한글을 보내지 않고 화면에만 써요."))
        print("검지를 키 위에 두고 중지를 붙이면 입력돼요. 끝내려면 화면에서 Esc를 누르세요.")
        return run(cap, detector, writer)
    finally:
        cap.release()
        cv2.destroyAllWindows()


def run(cap, detector, writer):
    board = None
    misses = 0
    window_seen = False   # 창 상태를 알려 주지 않는 OpenCV(일부 macOS)에서는 X로 닫기 감지를 건너뛴다
    while True:
        success, img = cap.read()
        if not success:
            misses += 1
            if misses > 30:
                print("카메라 화면을 받지 못하고 있어요. 연결을 확인하고 다시 실행하세요.")
                return 1
            continue
        misses = 0
        img = cv2.flip(img, 1)      # 거울처럼 보이게. 손 인식 앞에서 뒤집어야 손끝 자리도 맞는다
        size = img.shape[1], img.shape[0]
        if board is None:
            board = Board(*size, writer)
        elif board.frame != size:   # 요청한 해상도가 아니라 실제로 온 크기에 맞춘다
            board.resize(*size)
        hands, img = find_hands(detector, img)
        board.update(hands)

        cv2.imshow(WINDOW, render(img, board))
        key = cv2.waitKey(1) & 0xFF
        if key == 27:   # Esc. 글자 키는 가상 키보드가 보낸 것일 수 있어 끝내기로 쓰지 않는다
            return 0
        if key < 127 and writer.sent and writer.sent[-1] and chr(key).lower() == writer.text[-1].lower():
            writer.problem = "echo"     # 방금 보낸 글자가 이 창으로 돌아왔다(Qt 창은 Q를 q로 알려 준다)
        visible = window_visible()
        if visible is None or (window_seen and visible < 1):    # 창을 X로 닫음
            return 0
        window_seen = window_seen or visible >= 1


if __name__ == "__main__":
    sys.exit(main())
