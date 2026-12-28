# poe2-kakao-coach

카카오게임즈에서 Path of Exile 2를 하는 한국어 사용자를 위한 독립 커뮤니티 포크입니다.

Based on poe2brain by lifan-builds (https://github.com/lifan-builds/poe2brain)

원본 poe2brain은 PoE2 게임 데이터, 헤드리스 PoB2 계산, 거래소 링크, 제작 확률 계산을 CLI와 MCP 서버로 제공합니다. 이 포크는 원본 기능을 그대로 두고 다음을 더했습니다.

| 추가한 것 | 내용 |
| :--- | :--- |
| 카카오게임즈 서버 | `poe2 init kakao`를 실행하면 거래소 링크가 `poe.kakaogames.com/trade2`로 만들어집니다. |
| 한국어 아이템 텍스트 | 게임에서 `Ctrl+C`나 `Ctrl+Alt+C`로 복사한 한국어 아이템을 바로 분석합니다. |
| `--clipboard` | `poe2 trade parse`와 `poe2 trade check`가 클립보드를 직접 읽습니다. |
| 창고 스캐너 | `poe2 trade stash scan`과 `collect`가 창고에서 값나가는 희귀 아이템을 골라냅니다. |
| 한국어 리그 이름 | `정복자`, `스탠다드`, `하코`, `소자` 같은 이름을 리그로 알아듣습니다. |

## 설치

Windows 10·11 기준의 자세한 순서는 [카카오 Windows 빠른 시작](docs/ko/QUICKSTART_KAKAO_WINDOWS.md)에 있습니다. 이 포크는 PyPI에 올라가 있지 않으므로 저장소를 내려받아 설치합니다. PyPI의 `poe2brain`은 원본이며 이 포크의 기능이 없습니다.

저장소를 내려받아 `uv`로 설치합니다.

```powershell
git clone https://github.com/moongioh/poe2-kakao-coach.git
cd poe2-kakao-coach
uv sync
uv run poe2 init kakao
uv run poe2 bootstrap pob2
uv run poe2 setup-skill
uv run poe2 setup-mcp
```

`pip`을 쓸 때는 Python 3.12 이상이 필요합니다.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e .
poe2 init kakao
poe2 bootstrap pob2
poe2 setup-skill
```

`poe2-kakao`는 `poe2`와 같은 명령이고, MCP 서버는 `poe2-kakao-mcp`로 실행합니다.

## 사용

게임에서 아이템 위에 마우스를 올리고 `Ctrl+C`를 누른 다음 실행합니다. `Ctrl+Alt+C`로 복사하면 옵션의 등급과 수치 범위까지 읽습니다.

```powershell
poe2 trade parse --clipboard          # 아이템 분석: 베이스, 물리 DPS, 치명타, 옵션 종류
poe2 trade check --clipboard          # 시세 확인
poe2 trade parse --file item.txt      # 파일에 저장한 아이템
```

거래소 링크도 만들 수 있습니다. 옵션 이름은 영어로 적습니다.

```powershell
poe2 trade link --base "Spectral Kris" --league "정복자"
```

링크는 `poe.kakaogames.com/trade2`로 열립니다. 시세와 매물 데이터는 공식 거래소 API(`www.pathofexile.com/api/trade2`)에서 가져옵니다.

## 창고에서 값나가는 희귀 아이템 찾기

희귀 장비·주얼·서판·높은 단계 경로석을 골라내는 기능입니다. 화폐·룬·징조는 알바의 화폐 거래소가 더 빠르므로 기본으로 제외합니다.

```powershell
poe2 trade stash scan --account "계정이름#1234" --tab "덤프"   # 공개 탭
poe2 trade stash collect                                       # 비공개 탭
```

- `scan`은 공식 거래소 검색으로 공개 탭을 읽습니다. 가격을 매기지 않은 아이템도 포함합니다.
- `collect`는 게임에서 직접 `Ctrl+C`로 복사한 아이템을 하나씩 점수로 보여 줍니다. 끝내려면 PowerShell 창에서 `Ctrl+C`를 누릅니다.
- 먼저 PC에서 0~100점을 매기고, 45점 이상 중 상위 15개만 거래소에서 시세를 조회합니다. 점수는 조회 순서를 정하는 기준이며 가격이 아닙니다.
- `🔥저평가`는 시세가 등록가의 2.5배 이상이면서 `--min-exalted`(기본 20) 이상인 아이템입니다.
- `--eval-build`를 붙이면 불러온 PoB2 빌드와 비교해 `⭐내빌드`를 표시합니다.

로그인 쿠키(`POESESSID`)를 쓰지 않습니다. 키 입력을 대신하거나 게임 메모리·화면을 읽지도 않습니다.

## 알아둘 점

- 번역표에 없는 한국어 옵션은 버리지 않고 `unrecognized_mods`에 원문 그대로 남깁니다.
- 희귀 아이템의 무작위 이름은 번역하지 않습니다. 검색에는 베이스와 옵션만 쓰입니다.
- `복수`, `보복`, `파편` 할당은 같은 한국어 이름을 가진 주요 패시브가 둘 있어 자동으로 고르지 않습니다.
- ZIP으로 받은 폴더에서는 원본의 자동 업데이트가 이 포크를 원본으로 덮어쓸 수 있습니다. `git clone`으로 받거나 환경 변수 `POE2BRAIN_NO_AUTO_UPDATE=1`을 설정하십시오.
- 번역표는 `python scripts/sync_ko_ee2.py`로 다시 만듭니다. 원본 데이터는 [Exiled-Exchange-2](https://github.com/Kvan7/Exiled-Exchange-2)(MIT)입니다.

## 라이선스와 상표

이 프로그램은 GPL-3.0-only이며 Section 7 추가 조건이 붙습니다. 전문은 [LICENSE](LICENSE), [ATTRIBUTION.md](ATTRIBUTION.md), [NOTICE](NOTICE)에 있습니다. 이 포크를 다시 배포할 때도 다음 문구를 README와 `--version`, MCP `serverInfo` 출력에 남겨야 합니다.

> Based on poe2brain by lifan-builds (https://github.com/lifan-builds/poe2brain)

`poe2brain`과 `lifan-builds`는 lifan-builds의 상표입니다([TRADEMARKS.md](TRADEMARKS.md)). 이 문서에서는 출처를 밝히는 데에만 씁니다. 이 포크는 lifan-builds, 카카오게임즈, Grinding Gear Games와 제휴하지 않았으며 이들의 보증을 받지 않았습니다. Path of Exile 2는 Grinding Gear Games의 상표입니다.
