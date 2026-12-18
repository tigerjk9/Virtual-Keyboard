"""파이썬으로 제작한 가상 키보드: 웹캠 앞에서 검지를 키 위에 두고 중지를 붙이면 그 글자를 입력한다.

실행: python main.py            (끝내기: 화면에서 Esc 또는 창 닫기)
옵션: --no-send (화면에만 쓰고 실제 키는 보내지 않기), --camera 1, --width 1280 --height 720
"""
import argparse
import math
import sys

import cv2
import cvzone
import numpy as np

keys = [["Q", "W", "E", "R", "T", "Y", "U", "I", "O", "P"],
        ["A", "S", "D", "F", "G", "H", "J", "K", "L", ";"],
        ["Z", "X", "C", "V", "B", "N", "M", ",", ".", "/"]]
PINCH_PX = 30      # 검지 끝과 중지 끝이 이 거리(픽셀)보다 가까우면 '누르기'
RELEASE_PX = 45    # 이 거리보다 벌어져야 '떼기' (경계에서 떨려 두 번 눌리지 않게)
LOST_FRAMES = 3    # 손을 이만큼의 프레임 동안 놓쳐도 떼지 않은 것으로 본다
TEXT_CHARS = 12    # 아래 글상자에 보이는 마지막 글자 수


def drawAll(img, buttonList):
    for button in buttonList:
        x, y = button.pos
        w, h = button.size
        cvzone.cornerRect(img, (button.pos[0], button.pos[1], button.size[0], button.size[1]),
                          20, rt=0)
        cv2.rectangle(img, button.pos, (x + w, y + h), (255, 0, 255), cv2.FILLED)
        cv2.putText(img, button.text, (x + 20, y + 65),
                    cv2.FONT_HERSHEY_PLAIN, 4, (255, 255, 255), 4)
    return img


#
# def drawAll(img, buttonList):
#     imgNew = np.zeros_like(img, np.uint8)
#     for button in buttonList:
#         x, y = button.pos
#         cvzone.cornerRect(imgNew, (button.pos[0], button.pos[1], button.size[0], button.size[1]),
#                           20, rt=0)
#         cv2.rectangle(imgNew, button.pos, (x + button.size[0], y + button.size[1]),
#                       (255, 0, 255), cv2.FILLED)
#         cv2.putText(imgNew, button.text, (x + 40, y + 60),
#                     cv2.FONT_HERSHEY_PLAIN, 2, (255, 255, 255), 3)
#
#     out = img.copy()
#     alpha = 0.5
#     mask = imgNew.astype(bool)
#     print(mask.shape)
#     out[mask] = cv2.addWeighted(img, alpha, imgNew, 1 - alpha, 0)[mask]
#     return out


class Button():
    def __init__(self, pos, text, size=[85, 85]):
        self.pos = pos
        self.size = size
        self.text = text

    def contains(self, point):
        x, y = self.pos
        w, h = self.size
        return x < point[0] < x + w and y < point[1] < y + h


def make_buttons():
    buttonList = []
    for i in range(len(keys)):
        for j, key in enumerate(keys[i]):
            buttonList.append(Button([100 * j + 50, 100 * i + 50], key))
    return buttonList


def finger_tips(detector, img):
    """검지 끝(8)과 중지 끝(12)의 (x, y)를 돌려준다. 손이 안 보이면 None.

    cvzone 1.4 이하(findPosition)와 1.5 이상(findHands가 손 목록을 돌려줌)을 둘 다 지원한다.
    """
    if hasattr(detector, "findPosition"):
        img = detector.findHands(img)
        lmList, _ = detector.findPosition(img)
        points = lmList
    else:
        hands, img = detector.findHands(img, flipType=False)
        points = hands[0]["lmList"] if hands else None
    if not points:
        return None, img
    return (tuple(points[8][:2]), tuple(points[12][:2])), img


class Typist:
    """손가락 위치를 받아 언제 글자를 입력할지 정한다.

    손가락을 붙인 순간 한 번만 입력한다. 다시 입력하려면 손가락을 뗐다가 붙인다
    (붙인 채로 있으면 같은 글자가 계속 들어가던 문제를 막는다).
    붙이기는 PINCH_PX보다 가까울 때, 떼기는 RELEASE_PX보다 벌어질 때로 나누고,
    손을 잠깐(LOST_FRAMES 프레임) 놓쳐도 떼지 않은 것으로 본다.
    """

    def __init__(self, buttonList):
        self.buttonList = buttonList
        self.pinching = False
        self.pressed = None   # 이번에 붙여서 입력한 키(붙이고 있는 동안 초록으로 보임)
        self.lost = 0

    def step(self, tips):
        """돌려주는 값: (가리키는 키, 이번에 입력할 키). 없으면 None."""
        if tips is None:
            self.lost += 1
            if self.lost > LOST_FRAMES:
                self.pinching = False
                self.pressed = None
            return None, None
        self.lost = 0
        index_tip, middle_tip = tips
        hover = next((b for b in self.buttonList if b.contains(index_tip)), None)
        d = math.dist(index_tip, middle_tip)
        fire = None
        if not self.pinching and d < PINCH_PX:
            self.pinching = True
            fire = hover
            self.pressed = hover
        elif self.pinching and d > RELEASE_PX:
            self.pinching = False
            self.pressed = None
        return hover, fire


def draw_state(img, hover, pressed, finalText):
    if hover is not None:
        x, y = hover.pos
        w, h = hover.size
        color = (0, 255, 0) if pressed else (175, 0, 175)   # 누르는 동안 초록
        cv2.rectangle(img, (x - 5, y - 5), (x + w + 5, y + h + 5), color, cv2.FILLED)
        cv2.putText(img, hover.text, (x + 20, y + 65),
                    cv2.FONT_HERSHEY_PLAIN, 4, (255, 255, 255), 4)
    cv2.rectangle(img, (50, 350), (700, 450), (175, 0, 175), cv2.FILLED)
    cv2.putText(img, finalText[-TEXT_CHARS:], (60, 430),
                cv2.FONT_HERSHEY_PLAIN, 5, (255, 255, 255), 5)
    return img


def send_key(keyboard, text):
    # 눌렀으면 반드시 뗀다(떼지 않으면 운영체제에 키가 눌린 채로 남을 수 있다)
    keyboard.press(text)
    keyboard.release(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description="가상 키보드: 손가락으로 글자 입력하기")
    parser.add_argument("--no-send", action="store_true", help="화면에만 쓰고 실제 키는 보내지 않기")
    parser.add_argument("--camera", type=int, default=0, help="카메라 번호 (기본 0)")
    parser.add_argument("--width", type=int, default=1280, help="카메라 가로 해상도 (기본 1280)")
    parser.add_argument("--height", type=int, default=720, help="카메라 세로 해상도 (기본 720)")
    args = parser.parse_args(argv)

    from cvzone.HandTrackingModule import HandDetector
    keyboard = None
    if not args.no_send:
        from pynput.keyboard import Controller
        keyboard = Controller()

    cap = cv2.VideoCapture(args.camera)
    if not cap.isOpened():
        print(f"카메라 {args.camera}번을 열 수 없어요. 웹캠이 연결됐는지, 다른 프로그램이 쓰고 있지 않은지 확인하세요."
              " 다른 카메라는 --camera 1 처럼 번호를 바꿔 보세요.")
        cap.release()
        return 1
    cap.set(3, args.width)
    cap.set(4, args.height)
    detector = HandDetector(detectionCon=0.8)

    buttonList = make_buttons()
    typist = Typist(buttonList)
    finalText = ""
    if keyboard is None:
        print("--no-send: 글자는 화면에만 써요.")
    else:
        print("입력한 글자는 지금 선택된 창으로 들어가요. 메모장 같은 창을 먼저 골라 두세요.")
    print("검지를 키 위에 두고 중지를 붙이면 입력돼요. 끝내려면 화면에서 Esc를 누르세요.")
    window = "Image"
    window_seen = False   # 창 상태를 알려 주지 않는 OpenCV(일부 macOS)에서는 X로 닫기 감지를 건너뛴다
    misses = 0
    try:
        while True:
            success, img = cap.read()
            if not success:
                misses += 1
                if misses > 30:
                    print("카메라 화면을 받지 못하고 있어요. 연결을 확인하고 다시 실행하세요.")
                    return 1
                continue
            misses = 0
            tips, img = finger_tips(detector, img)
            img = drawAll(img, buttonList)
            hover, fire = typist.step(tips)
            if fire is not None:
                if keyboard is not None:
                    send_key(keyboard, fire.text)
                finalText += fire.text
            draw_state(img, hover, hover is not None and hover is typist.pressed, finalText)

            cv2.imshow(window, img)
            key = cv2.waitKey(1) & 0xFF
            if key == 27:   # Esc. 글자 키는 가상 키보드가 보낸 것일 수 있어 끝내기로 쓰지 않는다
                break
            visible = cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE)
            if visible >= 1:
                window_seen = True
            elif window_seen:   # 창을 X로 닫음
                break
    finally:
        cap.release()
        cv2.destroyAllWindows()
    return 0


if __name__ == "__main__":
    sys.exit(main())
