"""카메라·실제 키보드 없이 도는 테스트: python -m unittest discover tests"""
import contextlib
import importlib.util
import io
import pathlib
import random
import sys
import tempfile
import types
import unittest
import urllib.error
import zipfile
from unittest import mock

import numpy as np

PATH = pathlib.Path(__file__).resolve().parent.parent / "main.py"
spec = importlib.util.spec_from_file_location("virtual_keyboard", PATH)
vk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vk)


def hand(index_tip, middle_tip):
    pts = [[0, 0, 0] for _ in range(21)]
    pts[8] = [*index_tip, 0]
    pts[12] = [*middle_tip, 0]
    return pts


class NewDetector:
    """cvzone 1.5 이상: findHands가 (손 목록, 그림)을 돌려준다."""
    def __init__(self, pts=None, **kw):
        self.pts = pts

    def findHands(self, img, draw=True, flipType=True):
        return ([{"lmList": self.pts}] if self.pts else []), img


class OldDetector:
    """cvzone 1.4 이하: findHands가 그림만, findPosition이 관절 목록을 돌려준다."""
    def __init__(self, pts=None):
        self.pts = pts

    def findHands(self, img):
        return img

    def findPosition(self, img):
        return ([p[:2] for p in self.pts] if self.pts else []), None


Q = (90, 90)          # 'Q' 키 한가운데 (50~135, 50~135)
PINCH = lambda p: (p, (p[0] + 5, p[1]))
APART = lambda p: (p, (p[0] + 80, p[1]))


class FingerTips(unittest.TestCase):
    img = np.zeros((720, 1280, 3), np.uint8)

    def test_new_and_old_cvzone(self):
        for det in (NewDetector(hand((300, 200), (310, 205))), OldDetector(hand((300, 200), (310, 205)))):
            tips, _ = vk.finger_tips(det, self.img)
            self.assertEqual(tips, ((300, 200), (310, 205)))

    def test_no_hand(self):
        for det in (NewDetector(None), OldDetector(None)):
            self.assertIsNone(vk.finger_tips(det, self.img)[0])


class TypistTest(unittest.TestCase):
    def test_layout_kept(self):
        b = vk.make_buttons()
        self.assertEqual([x.text for x in b], sum(vk.keys, []))
        self.assertEqual(b[0].pos, [50, 50])
        self.assertEqual(b[-1].pos, [950, 250])

    def test_one_letter_per_pinch(self):
        t = vk.Typist(vk.make_buttons())
        hover, fire = t.step(APART(Q))
        self.assertEqual((hover.text, fire), ("Q", None))
        self.assertEqual(t.step(PINCH(Q))[1].text, "Q")
        for _ in range(10):                      # 붙인 채로 있으면 더 들어가지 않음
            self.assertIsNone(t.step(PINCH(Q))[1])
        t.step(APART(Q))
        self.assertEqual(t.step(PINCH(Q))[1].text, "Q")   # 뗐다 붙이면 다시

    def test_pinch_outside_keys_types_nothing(self):
        t = vk.Typist(vk.make_buttons())
        self.assertEqual(t.step(PINCH((600, 600))), (None, None))

    def test_sliding_onto_key_while_pinched_does_not_type(self):
        t = vk.Typist(vk.make_buttons())
        t.step(PINCH((600, 600)))
        self.assertIsNone(t.step(PINCH(Q))[1])

    def test_brief_hand_loss_does_not_type_twice(self):
        t = vk.Typist(vk.make_buttons())
        self.assertEqual(t.step(PINCH(Q))[1].text, "Q")
        for _ in range(vk.LOST_FRAMES):              # 손을 잠깐 놓침
            self.assertEqual(t.step(None), (None, None))
        self.assertIsNone(t.step(PINCH(Q))[1])

    def test_long_hand_loss_releases(self):
        t = vk.Typist(vk.make_buttons())
        t.step(PINCH(Q))
        for _ in range(vk.LOST_FRAMES + 1):
            t.step(None)
        self.assertEqual(t.step(PINCH(Q))[1].text, "Q")

    def test_jitter_around_threshold_types_once(self):
        t = vk.Typist(vk.make_buttons())
        at = lambda d: (Q, (Q[0] + d, Q[1]))
        fired = [t.step(at(d))[1] for d in (29, 31, 29, 40, 28, 44, 29)]
        self.assertEqual([f.text for f in fired if f], ["Q"])
        t.step(at(vk.RELEASE_PX + 1))                 # 확실히 떼면
        self.assertEqual(t.step(at(29))[1].text, "Q")  # 다시 입력


class SendKey(unittest.TestCase):
    def test_press_then_release(self):
        calls = []
        kb = types.SimpleNamespace(press=lambda k: calls.append(("press", k)),
                                   release=lambda k: calls.append(("release", k)))
        vk.send_key(kb, "A")
        self.assertEqual(calls, [("press", "A"), ("release", "A")])


class MainLoop(unittest.TestCase):
    """가짜 카메라·가짜 손·가짜 키보드로 main()을 끝까지 돌린다(창은 띄우지 않음)."""

    def run_main(self, argv, frames, keys, hands, visible=(), opened=True, controller=None):
        import cvzone.HandTrackingModule as htm

        class Cap:
            released = False
            def __init__(self, idx): self.frames = list(frames)
            def isOpened(self): return opened
            def set(self, *a): asked.append(a)
            def read(self):
                f = self.frames.pop(0) if self.frames else None
                return (f is not None), f
            def release(self): Cap.released = True

        hand_iter = iter(hands)

        class Det:
            def __init__(self, **kw): pass
            def findHands(self, img, draw=True, flipType=True):
                pts = next(hand_iter, None)
                return ([{"lmList": pts}] if pts else []), img

        sent = []

        class FakeController:
            def press(self, k): sent.append(("press", k))
            def release(self, k): sent.append(("release", k))

        fake_pynput = types.ModuleType("pynput")
        fake_kb = types.ModuleType("pynput.keyboard")
        fake_kb.Controller = controller or FakeController
        fake_pynput.keyboard = fake_kb
        shown = []
        self.asked = asked = []
        key_iter, vis_iter = iter(keys), iter(visible)

        def window_property(*a):
            value = next(vis_iter, 1)
            if isinstance(value, Exception):
                raise value
            return value

        with mock.patch.dict(sys.modules, {"pynput": fake_pynput, "pynput.keyboard": fake_kb}), \
             mock.patch.object(vk.cv2, "VideoCapture", Cap), \
             mock.patch.object(htm, "HandDetector", Det), \
             mock.patch.object(vk.cv2, "imshow", lambda name, img: shown.append(img.copy())), \
             mock.patch.object(vk.cv2, "waitKey", lambda ms: next(key_iter, -1)), \
             mock.patch.object(vk.cv2, "getWindowProperty", window_property), \
             mock.patch.object(vk.cv2, "destroyAllWindows", lambda: None):
            code = vk.main(argv)
        return code, shown, sent, Cap.released

    def key_color(self, img, key):
        """키 안쪽 아래 귀퉁이(글자·테두리·손끝 표시와 겹치지 않는 곳)의 색. 벽은 회색 60이다."""
        button = next(b for b in vk.make_buttons(1280, 720) if b.text == key)
        x, y, h = button.pos[0], button.pos[1], button.size[1]
        b, g, r = (int(v) for v in img[y + h - 18, x + button.size[0] // 2])
        if g > b + 60 and g > r + 60:
            return "초록"
        self.assertTrue(b > g + 60 and r > g + 60, (b, g, r))
        return "진한 보라" if g < 25 else "보라"

    def frames(self, n):
        return [np.full((720, 1280, 3), 60, np.uint8) for _ in range(n)]

    def test_types_once_and_quits_with_esc(self):
        hands = [hand(*APART(Q)), hand(*PINCH(Q)), hand(*PINCH(Q)), hand(*PINCH(Q))]
        code, shown, sent, released = self.run_main([], self.frames(4), [-1, -1, -1, 27], hands)
        self.assertEqual((code, len(shown), released), (0, 4, True))
        self.assertEqual(sent, [("press", "Q"), ("release", "Q")])
        self.assertEqual(self.key_color(shown[0], "Q"), "진한 보라")            # 가리키기만 할 때는 진한 보라
        self.assertEqual({self.key_color(f, "Q") for f in shown[1:]}, {"초록"})  # 붙이고 있는 동안 계속 초록

    def test_green_only_on_the_key_that_was_typed(self):
        W = (190, 90)
        hands = [hand(*PINCH(Q)), hand(*PINCH(W)), hand(*PINCH((600, 600))), hand(*APART(Q)), hand(*PINCH((600, 650))), hand(*PINCH(Q)), None]
        code, shown, sent, _ = self.run_main([], self.frames(7), [-1] * 6 + [27], hands)
        self.assertEqual(self.key_color(shown[0], "Q"), "초록")          # Q를 눌러 입력: 초록
        self.assertEqual(self.key_color(shown[1], "W"), "진한 보라")     # 붙인 채 W로 옮김: 입력 안 됨, 보라
        self.assertEqual(self.key_color(shown[5], "Q"), "진한 보라")     # 키 밖에서 붙이고 Q로 옮김: 보라
        self.assertEqual(self.key_color(shown[0], "W"), "보라")
        self.assertEqual(sent, [("press", "Q"), ("release", "Q")])

    def test_letter_q_does_not_quit(self):
        code, shown, _, _ = self.run_main(["--no-send"], self.frames(3), [ord("q"), ord("Q"), 27], [])
        self.assertEqual((code, len(shown)), (0, 3))

    def test_no_send_types_only_on_screen(self):
        hands = [hand(*PINCH(Q))]
        code, shown, sent, _ = self.run_main(["--no-send"], self.frames(2), [-1, 27], hands)
        self.assertEqual((code, sent), (0, []))
        white = lambda img: int((img[456:538, 62:1216] == 255).all(axis=2).sum())   # 키 줄이 늘어 글상자가 아래로 갔다
        self.assertGreater(white(shown[0]), 100)           # 화면 글상자에 'Q'가 써짐
        code, shown_empty, _, _ = self.run_main(["--no-send"], self.frames(1), [27], [])
        self.assertEqual(white(shown_empty[0]), 0)         # 입력이 없으면 글상자는 비어 있음

    def test_window_x_and_camera_loss(self):
        code, shown, _, released = self.run_main(["--no-send"], self.frames(5), [], [], visible=[1, 1, 0])
        self.assertEqual((code, len(shown), released), (0, 3, True))
        code, _, _, released = self.run_main(["--no-send"], [], [], [])
        self.assertEqual((code, released), (1, True))

    def test_opencv_without_window_state_keeps_running(self):
        code, shown, _, _ = self.run_main(["--no-send"], self.frames(4), [-1, -1, -1, 27], [], visible=[-1] * 4)
        self.assertEqual((code, len(shown)), (0, 4))

    def test_closing_window_when_opencv_raises(self):
        # OpenCV 5.1(리눅스 Qt)은 창이 닫힌 뒤 상태를 물으면 0 대신 cv2.error를 낸다
        gone = vk.cv2.error("NULL guiReceiver (please create a window)")
        for visible, count in (([1, 1, gone], 3), ([gone], 1)):
            code, shown, _, released = self.run_main(["--no-send"], self.frames(5), [], [], visible=visible)
            self.assertEqual((code, len(shown), released), (0, count, True))

    def test_picture_is_mirrored_before_reading_hands(self):
        frame = np.zeros((480, 640, 3), np.uint8)
        frame[:, :320] = 200                                    # 카메라 그림의 왼쪽이 밝으면
        with mock.patch.object(vk, "find_hands", side_effect=lambda d, img: (seen.append(img.copy()), ([], img))[1]):
            seen = []
            self.run_main(["--no-send"], [frame], [27], [])
        self.assertEqual((seen[0][350, 20].max(), seen[0][350, 620].min()), (0, 200))   # 인식할 그림은 오른쪽이 밝다

    def test_layout_follows_real_frame_size(self):
        frames = [np.full((480, 640, 3), 60, np.uint8), np.full((720, 1280, 3), 60, np.uint8)]
        _, shown, _, _ = self.run_main(["--no-send", "--width", "1920", "--height", "1080"], frames, [-1, 27], [])
        self.assertEqual(self.asked, [(3, 1920), (4, 1080)])
        for img in shown:                                       # 청한 크기가 아니라 온 크기에 맞춘다
            for button in vk.make_buttons(img.shape[1], img.shape[0])[:-1]:
                self.assertGreater(np.ptp(img[button.pos[1] + 8, button.pos[0] + button.size[0] // 2].astype(int)), 60)

    def test_camera_or_keyboard_or_model_missing(self):
        def broken():
            raise OSError("no display")
        code, shown, sent, _ = self.run_main([], self.frames(2), [-1, 27], [hand(*PINCH(Q))], controller=broken)
        self.assertEqual((code, len(shown), sent), (0, 2, []))  # 키보드를 못 써도 화면에는 쓴다
        self.assertEqual(self.run_main([], [], [], [], opened=False)[0], 1)
        with mock.patch.object(vk, "make_detector", lambda: None):
            self.assertEqual(self.run_main([], self.frames(1), [], [])[0::3], (1, True))

    def test_letter_coming_back_to_own_window_is_told(self):
        with mock.patch.object(vk, "render", side_effect=lambda img, board: (boards.append(board), img)[1]):
            boards = []
            self.run_main([], self.frames(2), [113, 27], [hand(*PINCH(Q))])     # 대문자 Q를 보내도 Qt 창은 113(q)을 준다
        self.assertEqual((boards[0].writer.text, boards[0].writer.problem), ("Q", "echo"))


def real_hand(key, gap, size=100, buttons=None, dx=0):
    """손 크기를 아는 손: 검지 끝이 key 가운데, 중지 끝은 손 크기의 gap배만큼 떨어져 있다. key는 키 이름이나 (x, y)."""
    if not isinstance(key, tuple):
        button = next(b for b in buttons or vk.make_buttons(1280, 720) if b.text == key)
        key = button.pos[0] + button.size[0] // 2 + dx, button.pos[1] + button.size[1] // 2
    return vk.Hand((key, (key[0] + round(gap * size), key[1])), size)


CLOSE, OPEN = 0.25, 0.6         # 붙인 손, 벌린 손(손 크기에 대한 비율)


class PinchRatio(unittest.TestCase):
    def types(self, gaps, size=100, key="Q"):
        t = vk.Typist(vk.make_buttons(1280, 720))
        fired = [t.step(*(real_hand(key, g, size) if g else (None, None)))[1] for g in gaps]
        return "".join(f.text for f in fired if f)

    def test_same_gesture_same_answer_near_and_far(self):
        for size in (30, 60, 120, 240):
            self.assertEqual(self.types([OPEN, CLOSE, CLOSE, OPEN, CLOSE, CLOSE], size), "QQ", size)
            self.assertEqual(self.types([OPEN, CLOSE, CLOSE, 0.42, CLOSE, CLOSE], size), "Q", size)   # 덜 벌리면 떼지 않은 것
            self.assertEqual(self.types([OPEN, 0.42, 0.42, 0.42], size), "", size)

    def test_one_wrong_frame_does_not_type(self):
        self.assertEqual(self.types([OPEN, CLOSE, OPEN, CLOSE, None, OPEN, CLOSE, OPEN]), "")

    def test_missed_frames_do_not_restart_the_count(self):
        for missed in range(vk.LOST_FRAMES + 1):
            self.assertEqual(self.types([OPEN, CLOSE] + [None] * missed + [CLOSE, OPEN]), "Q", missed)
        lost = [None] * (vk.LOST_FRAMES + 1)            # 오래 놓쳤으면 새로 나타난 손이다
        self.assertEqual(self.types([OPEN, CLOSE] + lost + [CLOSE] * 4), "")
        self.assertEqual(self.types([OPEN, CLOSE] + lost + [CLOSE, 0.42, CLOSE, CLOSE]), "Q")
        self.assertEqual(self.types([CLOSE, None, CLOSE, CLOSE]), "")

    def test_hand_that_appears_pinched_does_not_type(self):
        self.assertEqual(self.types([CLOSE] * 5 + [OPEN, CLOSE, CLOSE]), "Q")
        self.assertEqual(self.types([OPEN, CLOSE, CLOSE] + [None] * (vk.LOST_FRAMES + 1) + [CLOSE] * 4), "Q")

    def test_starting_outside_or_passing_by_does_not_type(self):
        for path, typed in ((((600, 600), "Q", "Q", "Q"), ""), (("Q", "W", "E"), ""), (("Q", "W", "W"), "W"),
                            (("Q", None, "W", None, "E"), "")):         # 옮기는 중에 놓쳐도 헛 입력이 없다
            t = vk.Typist(vk.make_buttons(1280, 720))
            t.step(*real_hand("Q", OPEN))
            fired = [t.step(*(real_hand(key, CLOSE) if key else (None, None)))[1] for key in path]
            self.assertEqual("".join(f.text for f in fired if f), typed, path)

    def test_hand_size(self):
        pts = hand((300, 200), (310, 205))
        self.assertIsNone(vk.hand_size(pts))
        self.assertIsNone(vk.hand_size(pts[:13]))
        pts[0], pts[9] = [100, 300, 0], [100, 210, 0]
        self.assertEqual(vk.hand_size(pts), 90)
        pts[5], pts[17] = [80, 200, 0], [200, 200, 0]      # 손이 카메라 쪽으로 누우면 손바닥 너비를 쓴다
        self.assertEqual(vk.find_hands(NewDetector(pts), None)[0], [(((300, 200), (310, 205)), 120)])


class Layout(unittest.TestCase):
    def test_every_key_is_on_screen_and_apart(self):
        for width, height in ((640, 480), (800, 600), (1280, 720), (1920, 1080), (480, 640), (720, 1280), (320, 240)):
            buttons = vk.make_buttons(width, height)
            self.assertEqual([b.text for b in buttons], sum(vk.keys, []) + [k for k, _ in vk.BOTTOM_ROW])
            for i, b in enumerate(buttons):
                (x, y), (w, h) = b.pos, b.size
                self.assertTrue(0 < x and x + w < width and 0 < y and y + h <= height * 0.7, (width, height, b.text))
                for other in buttons[:i]:
                    (x2, y2), (w2, h2) = other.pos, other.size
                    self.assertTrue(x >= x2 + w2 or x2 >= x + w or y >= y2 + h2 or y2 >= y + h, (b.text, other.text))


INVERSE = {**{j: k for k, j in vk.SHIFT_JAMO.items()}, **{j: k for k, j in vk.JAMO.items()}}
SPLIT = {joined: pair for pair, joined in vk.DOUBLE.items()}


def jamo_of(text):
    """글자를 두벌식으로 누르는 낱자 목록으로."""
    out = []
    for char in text:
        n = ord(char) - 0xAC00
        for j in (vk.CHO[n // 588], vk.JUNG[n % 588 // 28], vk.JONG[n % 28]):
            out += SPLIT.get(j, j)
    return out


class HangulTest(unittest.TestCase):
    def compose(self, jamo):
        h = vk.Hangul()
        return "".join(map(h.add, jamo)) + h.flush()

    def test_every_syllable(self):
        for code in range(0xAC00, 0xD7A4):
            self.assertEqual(self.compose(jamo_of(chr(code))), chr(code))

    def test_random_words(self):
        rng = random.Random(7)
        for _ in range(5000):
            word = "".join(chr(rng.randrange(0xAC00, 0xD7A4)) for _ in range(5))
            self.assertEqual(self.compose(jamo_of(word)), word)

    def test_only_finished_letters_come_out(self):
        h = vk.Hangul()
        steps = [(h.add(j), h.text()) for j in "ㄱㅏㅂㅅㅣ"]      # 갑 -> 값 -> 갑시: 겹받침의 뒤쪽만 넘어간다
        self.assertEqual(steps, [("", "ㄱ"), ("", "가"), ("", "갑"), ("", "값"), ("갑", "시")])
        self.assertEqual(self.compose("ㅋㅋㅏㅏㅗㅏㅃㅏㅃ"), "ㅋ카ㅏㅘ빠ㅃ")

    def test_back_removes_one_jamo_at_a_time(self):
        h = vk.Hangul()
        for j in jamo_of("뷁"):
            h.add(j)
        seen = [h.text()]
        while h.back():
            seen.append(h.text())
        self.assertEqual(seen, ["뷁", "뷀", "붸", "부", "ㅂ", ""])


class BoardCase(unittest.TestCase):
    """가짜 키보드와 가짜 '지금 선택된 창'. outside는 그 창에 들어 있는 글."""
    korean_ok = True

    def setUp(self):
        self.window, self.windows, self.broken = 1, {1: "남의 글", 2: "다른 글"}, False
        self.held = set()
        for name, value in (("KEEPS_HANGUL", self.korean_ok), ("focused_window", lambda: self.window),
                            ("plain_key", lambda char: char), ("send_backspace", lambda kb: vk.send_key(kb, "BACK"))):
            patch = mock.patch.object(vk, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.board = vk.Board(1280, 720, vk.Writer(self))

    outside = property(lambda self: self.windows[self.window or 1])

    def press(self, key):
        self.held.add(key)
        if self.broken:
            raise OSError("창이 없음")
        at = self.window or 1
        self.windows[at] = self.windows[at][:-1] if key == "BACK" else self.windows[at] + key

    def release(self, key):
        self.held.discard(key)

    def type(self, *names):
        for name in names:
            for key in [name] if name in (vk.SHIFT, vk.LANG, vk.SPACE, vk.BACK, vk.SEND) else name:
                self.board.press(key)

    def type_hangul(self, text):
        for j in jamo_of(text):
            if j not in vk.JAMO.values():
                self.type(vk.SHIFT)
            self.type(INVERSE[j])


class Typing(BoardCase):
    def test_english_is_upper_and_shift_makes_lower(self):
        self.type("AB", vk.SPACE, vk.SHIFT, "CD,", vk.SHIFT, "E")
        self.assertEqual((self.outside, self.board.writer.text), ("남의 글AB cd,E", "AB cd,E"))

    def test_unfinished_hangul_stays_on_screen_until_done(self):
        self.type(vk.LANG)
        self.type_hangul("안녕")
        self.assertEqual((self.outside, self.board.hangul.text()), ("남의 글안", "녕"))
        self.assertIn("‘녕’ 조합 중: 다음 글자나 띄어쓰기를 누르면 보내요", self.board.messages())
        self.type(vk.SPACE)
        self.type_hangul("예쁜까치")
        self.type(vk.LANG, "OK")
        self.assertEqual((self.outside, self.board.writer.text), ("남의 글안녕 예쁜까치OK", "안녕 예쁜까치OK"))

    def test_back_edits_unfinished_letter_first(self):
        self.type(vk.LANG)
        self.type_hangul("가나")
        self.type(vk.BACK, vk.BACK)
        self.assertEqual((self.outside, self.board.hangul.text()), ("남의 글가", ""))
        self.type(vk.BACK)
        self.assertEqual((self.outside, self.board.writer.text), ("남의 글", ""))

    def test_faces_show_what_will_be_typed(self):
        face = lambda *keys: "".join(self.board.face(k)[0] for k in keys)
        self.assertEqual(face(*"QTO;"), "QTO;")
        self.type(vk.SHIFT)
        self.assertEqual((face(*"QTO;"), self.board.face(vk.SHIFT)[1]), ("qto;", "on"))
        self.type(vk.LANG)
        self.assertEqual(face(*"QTO;"), "ㅂㅅㅐ;")
        self.type(vk.SHIFT)
        self.assertEqual(face(*"QTO;"), "ㅃㅆㅒ;")


class Safety(BoardCase):
    def test_back_never_deletes_what_others_wrote(self):
        self.type("AB", *[vk.BACK] * 6)
        self.assertEqual(self.outside, "남의 글")
        self.type("AB", vk.SEND, *[vk.BACK] * 3, "C", vk.SEND, *[vk.BACK] * 6)    # 껐다 켜면 0부터
        self.assertEqual((self.outside, self.board.writer.text), ("남의 글AB", ""))

    def test_switching_off_and_on_starts_from_zero(self):
        self.type("AB", vk.SEND, vk.SEND, vk.BACK)      # 꺼 둔 사이에 그 창의 글이 바뀌었을 수 있다
        self.assertEqual((self.outside, self.board.writer.text), ("남의 글AB", "A"))
        self.type("C", vk.BACK, vk.BACK)
        self.assertEqual((self.outside, self.board.writer.text), ("남의 글AB", ""))

    @unittest.skipUnless(importlib.util.find_spec("Xlib"), "python-xlib은 리눅스에서만 깔린다")
    def test_restarted_program_with_the_same_window_number(self):
        mock.patch.stopall()
        display, number = mock.MagicMock(), lambda pid: mock.Mock(ids=[mock.Mock(value=[pid])])
        display.get_input_focus.return_value.focus.id = 0x400016
        display.res_query_client_ids.return_value = number(100)
        with mock.patch.object(vk, "x_display", lambda: display), mock.patch.object(vk.sys, "platform", "linux"), \
             mock.patch.object(vk, "plain_key", lambda c: c), mock.patch.object(vk, "send_backspace") as back:
            self.type("AB", vk.BACK)
            self.assertEqual(back.call_count, 1)
            display.res_query_client_ids.return_value = number(101)     # 껐다 켜면 창 번호는 같고 프로그램만 다르다
            self.type(vk.BACK, "CD")
            for unknown in (number(0), mock.Mock(ids=[])):              # 프로그램을 모르면 0부터
                display.res_query_client_ids.return_value = unknown
                self.assertIsNone(vk.focused_window())
                self.type(vk.BACK)
            self.assertEqual(back.call_count, 1)

    def test_count_restarts_when_window_changes_or_is_unknown(self):
        self.type("AB")
        self.window = 2
        self.type(vk.BACK, "C", *[vk.BACK] * 3)
        self.assertEqual(self.windows, {1: "남의 글AB", 2: "다른 글"})
        self.type("DE")
        self.window = 1
        self.type(vk.BACK)
        self.window = 2
        self.type(vk.BACK)
        self.assertEqual(self.windows, {1: "남의 글AB", 2: "다른 글DE"})
        self.window = None
        self.type("F", vk.BACK, vk.BACK)
        self.assertEqual(self.windows[1], "남의 글ABF")

    def test_switch_is_always_on_screen(self):
        self.assertEqual((self.board.face(vk.SEND), self.board.messages()[1]), (("보내기 켬", "key"), vk.TEXT["on"]))
        self.type(vk.LANG, "RK", vk.SEND)                       # 조합 중에 꺼도 그 글자가 새로 나가지 않는다
        self.assertEqual((self.board.face(vk.SEND), self.board.messages()[1]), (("보내기 끔", "off"), vk.TEXT["off"]))
        self.type("SK", vk.SPACE)
        self.assertEqual((self.outside, self.board.writer.text), ("남의 글", "가나 "))
        self.type(vk.SEND, "D", "K", vk.SPACE)
        self.assertEqual(self.outside, "남의 글아 ")

    def test_no_send_cannot_be_switched_on(self):
        self.board = vk.Board(1280, 720, vk.Writer())
        self.type(vk.SEND, "A")
        self.assertEqual((self.board.writer.on, self.outside), (False, "남의 글"))
        self.type(vk.SEND)
        self.assertEqual(self.board.messages(), (vk.TEXT["locked"], vk.TEXT["off"]))

    def test_failed_sending_is_told_and_released(self):
        self.type("A")
        self.broken = True
        with contextlib.redirect_stdout(io.StringIO()):
            self.type("B")
        self.assertEqual((self.held, self.board.messages()[0]), (set(), vk.TEXT["failed"]))
        self.broken = False
        self.type(vk.BACK, vk.BACK, vk.BACK)                    # 못 보낸 B 몫의 지우기는 보내지 않는다
        self.assertEqual(self.outside, "남의 글")

    @unittest.skipUnless(importlib.util.find_spec("Xlib"), "python-xlib은 리눅스에서만 깔린다")
    def test_linux_backspace_goes_the_same_way_as_letters(self):
        mock.patch.stopall()
        display, order = mock.MagicMock(), []
        display.get_input_focus.return_value.focus.send_event = order.append
        with mock.patch.object(vk, "x_display", lambda: display), mock.patch.object(vk, "KEEPS_HANGUL", False), \
             mock.patch("Xlib.protocol.event.KeyPress", lambda **k: "press"), \
             mock.patch("Xlib.protocol.event.KeyRelease", lambda **k: "release"):
            self.assertEqual(vk.plain_key("a"), "a")
            vk.send_backspace(None)             # XTEST를 쓰는 pynput 키보드를 거치지 않는다
        self.assertEqual(order, ["press", "release"])

    def test_windows_letters_do_not_depend_on_input_method(self):
        mock.patch.stopall()
        kb = types.ModuleType("pynput.keyboard")
        kb.KeyCode = type("KeyCode", (), {"from_char": classmethod(lambda cls, c: (setattr(k := cls(), "char", c), k)[1])})
        with mock.patch.dict(sys.modules, {"pynput": types.ModuleType("pynput"), "pynput.keyboard": kb}), \
             mock.patch.object(vk, "KEEPS_HANGUL", True):
            key = vk.plain_key("a")             # 키 자리(wVk) 없이 유니코드로 누르고 뗀다
        self.assertEqual([key._parameters(True), key._parameters(False)],
                         [{"dwFlags": 4, "wVk": 0, "wScan": 97}, {"dwFlags": 6, "wVk": 0, "wScan": 97}])


class Linux(BoardCase):
    korean_ok = False

    def test_hangul_is_never_sent_but_english_is(self):
        self.type("A", vk.LANG)
        self.assertEqual(self.board.messages()[1], vk.TEXT["no_hangul"])
        self.type_hangul("안녕")
        self.assertIn("완성돼요", self.board.messages()[0])
        self.type(vk.SPACE, vk.LANG, "B")
        self.assertEqual((self.outside, self.board.writer.text), ("남의 글AB", "A안녕 B"))
        self.type(*[vk.BACK] * 9)                               # 보낸 A, B만큼만 지운다
        self.assertEqual((self.outside, self.board.writer.text), ("남의 글", ""))


class TwoHands(BoardCase):
    def play(self, hands, frames=1):
        for _ in range(frames):
            self.board.update(list(hands))

    def tap(self, key, *others):
        for gap in (OPEN, OPEN, CLOSE, CLOSE, OPEN):
            self.play([*others, real_hand(key, gap)])

    def test_resting_hand_does_not_type_or_steal(self):
        for gap in (OPEN, CLOSE):
            for rest in ((1200, 600), "M"):
                self.setUp()
                self.tap("H")
                self.play([real_hand(rest, gap)])               # 치던 손을 놓친 순간 쉬는 손이 먼저 보인다
                for key in "ELLO":
                    self.tap(key, real_hand(rest, gap))
                self.assertEqual(self.board.writer.text, "HELLO", (gap, rest))

    def test_shaking_resting_hand_is_ignored(self):
        self.tap("H", real_hand("M", OPEN))
        self.play([real_hand("H", OPEN), real_hand("M", OPEN)], vk.HANDOVER_FRAMES + 1)
        for _ in range(5):
            self.play([real_hand("H", OPEN), real_hand("M", CLOSE)], 3)
            self.play([real_hand("H", OPEN), real_hand("M", OPEN)])
        self.assertEqual(self.board.writer.text, "H")

    def test_other_hand_can_take_over_after_a_pause(self):
        still = real_hand("Q", OPEN)
        self.tap("Q", real_hand((1200, 600), OPEN))
        self.tap("P", still)                                    # 바로 이어서는 안 된다
        self.assertEqual(self.board.writer.text, "Q")
        self.play([still, real_hand("P", OPEN)], vk.HANDOVER_FRAMES)
        self.tap("P", still)
        self.assertEqual(self.board.writer.text, "QP")

    def test_new_hand_after_a_jump_must_open_first(self):
        self.tap("Q")
        self.play([])
        self.play([real_hand("W", CLOSE, dx=80)], 4)            # 사라진 손 가까이에 붙인 채 나타난 다른 손
        self.assertEqual(self.board.writer.text, "Q")

    def test_one_hand_found_twice_is_one_hand(self):
        self.play([real_hand("Q", OPEN), real_hand("Q", OPEN, dx=5)])
        self.assertEqual(len(self.board.tracks), 1)


def luminance(color):
    b, g, r = (np.where(c <= 0.03928, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
               for c in np.moveaxis(np.asarray(color) / 255, -1, 0))
    return 0.0722 * b + 0.7152 * g + 0.2126 * r


def contrast(a, b):
    return (np.maximum(a, b) + 0.05) / (np.minimum(a, b) + 0.05)


WALLS = [(v, v, v) for v in range(0, 256, 15)] + [(255, 0, 255), (0, 255, 0), (150, 0, 150), (0, 255, 255), (140, 170, 215)]


class Look(BoardCase):
    def clear(self):
        for cached in (vk.font_whole, vk.load_font, vk.spell, vk.label_tile, vk.bar_tile, vk.text_tile):
            cached.cache_clear()

    def show(self, wall=(128, 128, 128), size=(1280, 720), hands=()):
        self.board.resize(*size)
        self.board.update(list(hands))
        return vk.render(np.full((size[1], size[0], 3), wall, np.uint8), self.board)

    def test_letters_are_readable_on_any_wall(self):
        self.type("HELLO", vk.LANG, "R")
        for size in ((1280, 720), (640, 480)):
            for wall in WALLS:
                img = self.show(wall, size, [real_hand("G", OPEN, 60, vk.make_buttons(*size))])
                white = (img == 255).all(axis=2).astype(np.uint8)
                light = luminance(img)
                box = self.board.buttons[-1].pos[1] + self.board.buttons[-1].size[1]
                areas = [(b.pos[0], b.pos[1], *b.size) for b in self.board.buttons]
                areas += [(areas[0][0], box, 200, size[1] - box)]                   # 글상자와 안내
                for x, y, w, h in areas:
                    part = np.s_[y + h // 5:y + h - h // 5, x + w // 5:x + w - w // 5]
                    glyph = white[part]
                    self.assertGreater(glyph.sum(), 0)
                    edge = glyph > vk.cv2.erode(glyph, np.ones((3, 3), np.uint8))   # 글자 획의 가장자리와 맞닿은 둘레
                    around = vk.cv2.erode(light[part], np.ones((5, 5), np.uint8))[edge]
                    # 'ㅆ'처럼 획이 붙은 틈의 점 몇 개는 뺀다
                    self.assertGreaterEqual(np.percentile(contrast(1.0, around), 3), 4.5, (size, wall, x, y))

    def test_key_edges_stand_out_on_any_wall(self):
        for wall in WALLS:
            img = self.show(wall)
            x, y = self.board.buttons[0].pos
            edge = luminance(img[y:y + 8, x + 50])
            self.assertGreaterEqual(contrast(edge, luminance(np.array(wall))).max(), 3, wall)

    def test_pointing_and_pressing_differ_in_shape(self):
        bright = []
        for kind in ("key", "hover", "press"):
            ink, keep = vk.key_tile(kind, 100, 84)
            bright.append(((ink.min(axis=2) > 220) & (keep[..., 0] == 0)).sum())   # 색을 빼고 본 밝은 부분의 넓이
        self.assertTrue(bright[0] * 2 < bright[1] and bright[1] * 1.3 < bright[2], bright)
        hand_seen = vk.key_tile("key", 100, 84)[1][42, 20]
        self.assertGreater(hand_seen.min(), 100)                # 키가 반투명해 손이 비친다

    def test_tip_mark_is_smaller_than_a_key(self):
        for width, height in ((1280, 720), (720, 1280), (640, 480), (480, 640)):
            img = np.zeros((height, width, 3), np.uint8)
            vk.draw_tips(img, ((width // 2, height // 2),) * 2, True)
            ys, xs = np.nonzero(img.any(axis=2))
            key = vk.make_buttons(width, height)[0].size
            self.assertLess(np.ptp(xs), key[0] * 0.8, (width, height))
            self.assertLess(np.ptp(ys), key[1] * 0.8, (width, height))

    def test_text_box_shows_the_end(self):
        w, h = 575, 57
        self.assertTrue((vk.text_tile("가나다" * 30 + "끝", "", w, h)[0] == vk.text_tile("가나다" * 20 + "끝", "", w, h)[0]).all())
        self.assertFalse((vk.text_tile("가" * 40, "나", w, h)[0] == vk.text_tile("가" * 40, "다", w, h)[0]).all())
        self.assertFalse((vk.text_tile("가 ", "", w, h)[0] == vk.text_tile("가", "", w, h)[0]).all())   # 띄어쓰기도 보인다
        ink, _ = vk.text_tile("W" * 100, "", w, h)
        self.assertTrue((ink[10:-10, -10:-4] < 100).all())      # 넓은 글자도 넘치지 않는다

    def test_empty_and_blank_text(self):
        self.assertIsNone(vk.text_mask("", 20))
        for text in ("", " ", "   "):
            for size in ((575, 57), (60, 16)):
                self.assertEqual(vk.text_tile(text, "", *size)[0].shape, (size[1], size[0], 3))

    def test_messages_fit(self):
        for width in (480, 640, 1280):
            for text in vk.TEXT.values():
                ink, _ = vk.bar_tile(text.format("뷁"), width, 26)
                self.assertTrue((ink[:, :2] < 60).all() and (ink[:, -2:] < 60).all(), text)

    def test_rare_syllable_is_spelled_out_only_on_screen(self):
        self.assertEqual([vk.spell(c) for c in ("한", "톢", "A", "")], ["한", "토ㄲ", "A", ""])
        missing = bytes(vk.load_font(20).getmask("\uffff"))
        for char in set("".join(vk.TEXT.values())) - set("{} "):
            self.assertNotEqual(bytes(vk.load_font(20).getmask(char)), missing, char)

    def test_works_without_whole_font(self):
        self.addCleanup(self.clear)
        whole = vk.FONT.read_bytes()
        cases = [None, b"", b"junk" * 50, *(whole[:len(whole) * n // 10] for n in range(1, 10)), whole[:-40],
                 whole[:60000] + bytes(300000) + whole[360000:]]
        for i, data in enumerate(cases):
            with tempfile.TemporaryDirectory() as folder:
                path = pathlib.Path(folder) / "f.ttf"
                if data is not None:
                    path.write_bytes(data)
                self.clear()
                with mock.patch.object(vk, "FONT", path):
                    self.board = vk.Board(640, 480, vk.Writer(self))
                    self.type("HI", vk.SPACE, vk.LANG)
                    img = self.show(size=(640, 480))
                    q = self.board.buttons[0]
                    if i < len(cases) - 1:                      # 한글 자판은 못 켜고 영어 자판은 그대로
                        self.assertEqual((self.board.korean, self.board.writer.problem), (False, "no_font"))
                        part = img[q.pos[1] + 12:q.pos[1] + 45, q.pos[0] + 12:q.pos[0] + 38]
                        self.assertTrue((part == 255).all(axis=2).any(), i)

    def test_old_names_still_work(self):
        img = np.full((720, 1280, 3), 60, np.uint8)
        buttons = vk.make_buttons()
        self.assertIs(vk.drawAll(img, buttons), img)
        self.assertFalse((img[60:130, 60:130] == 60).all())
        before = img.copy()
        self.assertIs(vk.draw_state(img, buttons[0], True, "HELLO"), img)
        self.assertFalse((img == before).all())
        vk.draw_state(img, None, False, "")
        self.assertEqual((vk.Button((1, 2), "A").size, vk.Typist(buttons).step(None)), ((85, 85), (None, None)))


class Model(unittest.TestCase):
    """인터넷이 없거나 모델 파일이 깨졌을 때."""

    def make(self, error, content=None, leave_partial=False):
        import cvzone.HandTrackingModule as htm

        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "hand_landmarker.task"
            if content is not None:
                path.write_bytes(content)

            class Det:
                MODEL_NAME = str(path)
                def __init__(self, **kw):
                    if leave_partial:
                        path.write_bytes(b"half")
                    raise error

            said = io.StringIO()
            with mock.patch.object(htm, "HandDetector", Det), contextlib.redirect_stdout(said):
                self.assertIsNone(vk.make_detector())
            return said.getvalue(), path.exists()

    def test_no_internet(self):
        said, left = self.make(urllib.error.URLError("no route"), leave_partial=True)
        self.assertIn("인터넷 연결을 확인", said)
        self.assertFalse(left)          # 받다 만 파일을 남기지 않는다

    def test_broken_file(self):
        said, left = self.make(RuntimeError("Unable to open zip archive."), content=b"PK half")
        self.assertIn("깨져", said)
        self.assertTrue(left)           # 파일은 사용자가 지운다

    def test_other_errors_are_not_hidden(self):
        good = io.BytesIO()
        with zipfile.ZipFile(good, "w") as z:
            z.writestr("a", "b")
        for error in (OSError("libGLESv2.so.2"), RuntimeError("x"), urllib.error.URLError("x")):
            with self.assertRaises(type(error)):
                self.make(error, content=good.getvalue())
        with self.assertRaises(OSError):
            self.make(OSError("libGLESv2.so.2"))


if __name__ == "__main__":
    unittest.main()
