"""카메라·실제 키보드 없이 도는 테스트: python -m unittest discover tests"""
import importlib.util
import pathlib
import sys
import types
import unittest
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

    def run_main(self, argv, frames, keys, hands, visible=()):
        import cvzone.HandTrackingModule as htm

        class Cap:
            released = False
            def __init__(self, idx): self.frames = list(frames)
            def isOpened(self): return True
            def set(self, *a): pass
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
        fake_kb.Controller = FakeController
        fake_pynput.keyboard = fake_kb
        shown = []
        key_iter, vis_iter = iter(keys), iter(visible)
        with mock.patch.dict(sys.modules, {"pynput": fake_pynput, "pynput.keyboard": fake_kb}), \
             mock.patch.object(vk.cv2, "VideoCapture", Cap), \
             mock.patch.object(htm, "HandDetector", Det), \
             mock.patch.object(vk.cv2, "imshow", lambda name, img: shown.append(img.copy())), \
             mock.patch.object(vk.cv2, "waitKey", lambda ms: next(key_iter, -1)), \
             mock.patch.object(vk.cv2, "getWindowProperty", lambda *a: next(vis_iter, 1)), \
             mock.patch.object(vk.cv2, "destroyAllWindows", lambda: None):
            code = vk.main(argv)
        return code, shown, sent, Cap.released

    def frames(self, n):
        return [np.full((720, 1280, 3), 60, np.uint8) for _ in range(n)]

    def test_types_once_and_quits_with_esc(self):
        hands = [hand(*APART(Q)), hand(*PINCH(Q)), hand(*PINCH(Q)), hand(*PINCH(Q))]
        code, shown, sent, released = self.run_main([], self.frames(4), [-1, -1, -1, 27], hands)
        self.assertEqual((code, len(shown), released), (0, 4, True))
        self.assertEqual(sent, [("press", "Q"), ("release", "Q")])
        inside_q = lambda img: tuple(int(v) for v in img[95, 130])   # Q 키 안쪽(글자·모서리 표시와 겹치지 않는 곳)
        self.assertEqual(inside_q(shown[0]), (175, 0, 175))                   # 가리키기만 할 때는 진한 보라
        self.assertTrue(all(inside_q(f) == (0, 255, 0) for f in shown[1:]))  # 붙이고 있는 동안 계속 초록

    def test_green_only_on_the_key_that_was_typed(self):
        W = (190, 90)
        hands = [hand(*PINCH(Q)), hand(*PINCH(W)), hand(*PINCH((600, 600))), hand(*APART(Q)), hand(*PINCH((600, 650))), hand(*PINCH(Q)), None]
        code, shown, sent, _ = self.run_main([], self.frames(7), [-1] * 6 + [27], hands)
        at = lambda img, x: tuple(int(v) for v in img[95, x])
        self.assertEqual(at(shown[0], 130), (0, 255, 0))       # Q를 눌러 입력: 초록
        self.assertEqual(at(shown[1], 230), (175, 0, 175))     # 붙인 채 W로 옮김: 입력 안 됨, 보라
        self.assertEqual(at(shown[5], 130), (175, 0, 175))     # 키 밖에서 붙이고 Q로 옮김: 보라
        self.assertEqual(sent, [("press", "Q"), ("release", "Q")])

    def test_letter_q_does_not_quit(self):
        code, shown, _, _ = self.run_main(["--no-send"], self.frames(3), [ord("q"), ord("Q"), 27], [])
        self.assertEqual((code, len(shown)), (0, 3))

    def test_no_send_types_only_on_screen(self):
        hands = [hand(*PINCH(Q))]
        code, shown, sent, _ = self.run_main(["--no-send"], self.frames(2), [-1, 27], hands)
        self.assertEqual((code, sent), (0, []))
        white = lambda img: int((img[355:445, 55:695] == 255).all(axis=2).sum())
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


if __name__ == "__main__":
    unittest.main()
