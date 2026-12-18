# Virtual-Keyboard

파이썬으로 제작한 가상 키보드입니다.
웹캠 앞에서 검지를 화면 속 키 위에 두고 **중지를 붙이면** 그 글자가 입력돼요.

## 준비

파이썬 3.9 이상과 웹캠이 필요해요. mediapipe가 지원하는 파이썬 버전인지 먼저 확인하세요.

```bash
python -m venv .venv
pip install -r requirements.txt
```

저장소에 들어 있는 `venv/` 폴더는 예전에 만든 윈도우용 파이썬 3.8 환경이라 그대로 쓰지 말고, 위처럼 새로 만들어 주세요.
처음 실행할 때 cvzone이 손 인식 모델 파일(`hand_landmarker.task`)을 실행한 폴더에 내려받아요.

## 실행

```bash
python main.py
```

- 입력한 글자는 **지금 선택된 창**으로 들어가요. 메모장 같은 창을 먼저 골라 두고 실행하세요.
- 화면에만 써 보고 싶으면: `python main.py --no-send`
- 끝내기: 화면에서 `Esc`를 누르거나 창을 닫아요. 글자 키(q 등)는 가상 키보드가 보낼 수도 있어서 끝내기로 쓰지 않아요.
- 다른 카메라 쓰기: `python main.py --camera 1`
- 해상도 바꾸기: `python main.py --width 1280 --height 720`

## 쓰는 법

- 검지 끝이 올라간 키는 진한 보라색, 손가락을 붙이고 있는 동안은 초록색이 돼요.
- 손가락을 한 번 붙일 때 한 글자만 들어가요. 같은 글자를 또 치려면 손가락을 뗐다가 다시 붙이세요.
- 아래 글상자에는 마지막 12글자가 보여요.
- 잘 안 눌리면 밝은 곳에서 손을 화면 가운데로 가져오세요. 붙었다고 보는 거리(`PINCH_PX`, 30픽셀)와 뗐다고 보는 거리(`RELEASE_PX`, 45픽셀)는 `main.py` 위쪽에서 바꿀 수 있어요.

## 테스트

카메라와 실제 키보드 없이 도는 테스트예요.

```bash
python -m unittest discover tests
```

## 참고

- 손 인식은 [cvzone](https://github.com/cvzone/cvzone)의 HandDetector(mediapipe), 키 입력은 [pynput](https://github.com/moses-palmer/pynput)을 써요. cvzone 1.4 이하와 1.5 이상을 둘 다 지원해요.
- 영상은 컴퓨터 안에서만 처리하고 저장하거나 보내지 않아요.
- macOS에서는 키 입력을 보내려면 '손쉬운 사용' 권한이 필요할 수 있어요.
