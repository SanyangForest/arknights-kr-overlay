# 운영 순서 (RUNBOOK)

CN 업데이트를 반영해 사전을 고치고, 폰·PC 사용자에게 내보내는 순서입니다. 개발 PC가 아닌 곳에서도 이것만 보고 할 수 있게 적습니다.
명령은 저장소 맨 위에서, 파이썬은 `.venv\Scripts\python.exe`로 돌립니다.

## 0. 처음 한 번 (새 PC)

1. 저장소를 받고 `.venv`를 만든 뒤 필요한 패키지를 깝니다 (`overlay/`의 import 참고: rapidocr_onnxruntime, onnxruntime-directml,
   opencv-python, numpy, Pillow, pystray, pywin32, pyinstaller).
2. 아래 "백업할 것"을 되살립니다. 특히 `tmp/published`(지난번 올린 판)가 없으면 다음 발행이 패치가 아닌 전체 사전이 됩니다.
3. 개인정보 검사 훅을 깝니다: `python privacy_check.py --install-hook`
   (push 때 나가는 커밋에 박사 이름이 있으면 막음. `overlay/settings.json`의 `nickname`이 기준이며, 비어 있으면 검사가 실패합니다)
4. 게임 데이터: `data/gamedata`에 ArknightsAssets/ArknightsGamedata를 받습니다. 폴더 소유자가 다르면
   `git -c safe.directory=<경로> …`로 돌립니다 (전역 설정은 바꾸지 않음).

## 1. CN 업데이트 → 사전

1. `data/gamedata`에서 `fetch` 뒤 `merge --ff-only origin/master`.
2. `finalize.bat` (merge_translations → unify_names → build_dict → build_recruit → build_story …).
3. `out/untranslated.tsv`의 새 글을 번역합니다. 이름은 한국 서버 공식 → namu.wiki → arca.live → 직접 순.
   손으로 고친 번역은 `unify_names.py`의 RULES나 `chunks/*.out.part*.jsonl`에 넣습니다 (`extra/claude_*.tsv`만 고치면
   다음 `merge_translations.py`가 되돌림).
   `unify_names.py`는 규칙 뒤에 여러 줄 문장 속 상투구 줄을 똑같은 공식 줄로 바꿉니다 (`--dry --report`로 바뀔 줄과 그대로 둔 까닭을 봄).
   규칙을 고친 뒤에는 `merge_translations.py` → `unify_names.py`를 다시 돌려 `extra/`가 그대로인지 확인합니다.
4. `term_check.py`로 공식 용어와 다른 우리 용어를 봅니다 (읽기만 함). `[3]`에 나온 한섭 배너 이름은 ID가 서버마다 달라 자동으로 짝지어지지 않은 것이니, 여는 순서와 뜻으로 중섭 이름을 찾아 `extra/override.tsv`에 넣습니다.

## 2. 시험

- 게임 데이터가 바뀌어 폰 시험(MatcherParityTest)이 실패하면: `mobile/app/build/parity_diffs.tsv`의 `NEW` 줄을 먼저 봅니다. 새 공식 번역으로 바뀐 것뿐이면 `python mobile/make_cases.py`로 기준을 다시 만들고, 뜻이 틀어진 것은 `extra/override.tsv`에서 바로잡습니다.
- PC: `overlay/`의 `test_*.py`, 맨 위의 `test_*.py` (publish_update.py가 모두 돌림)
- 폰: `mobile\gradlew.bat --offline testDebugUnitTest`

## 3. 내보내기 (사람이 승인한 뒤)

1. 먼저 시험 삼아: `python publish_update.py --dry-run`
   → `tmp/published/update.dry-run.json`, 패치 크기, 개인정보 검사(올릴 파일 + 아직 안 올린 커밋) 결과를 봅니다.
2. 실제로: `python publish_update.py` (새 APK는 `--apk`, PC 배포판 zip도 올리려면 `--pc-app`)
   - 릴리스를 만들고 `update.json`을 커밋·push합니다. push 때 pre-push 훅이 한 번 더 검사합니다.
3. PC 배포판만 따로 묶기: `python build_pc.py` → `dist/ak-kr-overlay/`와 `dist/ak-kr-overlay-pc-<판>.zip`.
   한글·띄어쓰기 경로에서 `--selftest`(글자 그림·사전·스토리·OCR)와 개인정보 검사를 통과해야 끝납니다.

## 백업할 것 (git에 없는 운영 자산)

| 무엇 | 어디 | 없으면 |
|---|---|---|
| 폰 앱 서명 키 | `%USERPROFILE%\.android\debug.keystore` | 폰 사용자가 앱을 지워야 새 판을 깔 수 있음 |
| 지난번 올린 사전 | `tmp/published/dict-<판>.db`, `pc-<판>.db` (최신 2판) | 다음 발행이 패치 대신 전체(폰 약 65MB, PC 약 100MB) |
| 번역 원본 | `chunks/` (`*.out.part*.jsonl`) | 손으로 고친 번역이 다음 merge에서 사라짐 |
| OCR 모델 | `tools/ocr_models/` (`current.json`이 가리키는 것) | 배포판을 다시 묶지 못함 |

두 곳 이상에 둡니다. 박사 이름이 든 `overlay/settings.json`, 녹화(`overlay/captures/`), 기록(`overlay/data/`)은 공개 저장소·릴리스에 올리지 않습니다.

## 손을 놓을 때

- 자동으로 도는 것은 없습니다. 사전은 사람이 내보낼 때만 바뀌고, 앱은 지금 사전으로 계속 동작합니다.
- 새 CN 이벤트의 글은 번역이 없어 원문(중국어)으로 남습니다.
