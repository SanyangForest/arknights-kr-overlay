"""폰 사전 찾기 시험(MatcherParityTest)의 기준 cases.tsv를 지금 PC판 Matcher 결과로 다시 만든다.

cases.tsv: 녹화에서 실제로 읽힌 OCR 문구 \\t PC판 방식(how) \\t PC판 번역. 첫 칸(입력)은 그대로 두고 둘째·셋째 칸만 새로 채운다.
PC판 규칙(overlay/matcher.py)을 고친 뒤 돌리고, 폰 Matcher.kt를 맞춘 다음 gradle 시험으로 비교한다.

- 박사 이름 대사는 실제 이름 대신 TESTDOC으로 적혀 있다 (공개 저장소에 이름이 남지 않게).
  PC판 Matcher는 settings.json의 이름을 읽어 들이므로 만든 뒤 바로 TESTDOC으로 바꾼다 (실제 이름은 출력·저장하지 않음).
- 번역의 줄바꿈은 띄어쓰기로 (시험도 폰 번역의 줄바꿈을 띄어쓰기로 바꿔 견줌).

사용법: python make_cases.py [cases.tsv 경로]
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "overlay"))

from matcher import Matcher  # noqa: E402

CASES = Path(__file__).with_name("app") / "src" / "test" / "resources" / "cases.tsv"
TEST_NICKNAME = "TESTDOC"  # MatcherParityTest.TEST_NICKNAME과 같아야 함


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else CASES
    texts = [line.split("\t")[0] for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    m = Matcher(str(ROOT / "out" / "dict_zh_ko.json"))
    m.nickname = TEST_NICKNAME
    rows, changed = [], 0
    old = {line.split("\t")[0]: line for line in path.read_text(encoding="utf-8").splitlines()}
    for text in texts:
        hit = m.lookup(text)
        how, ko = (hit[0], hit[2].replace("\r", "").replace("\n", " ")) if hit else ("", "")
        row = f"{text}\t{how}\t{ko}"
        changed += old.get(text) != row
        rows.append(row)
    path.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")
    print(f"{path}: {len(rows)}줄, 바뀐 줄 {changed}")


if __name__ == "__main__":
    main()
