# 카카오 Windows 빠른 시작

Windows 10·11(64-bit)에서 `poe2-kakao-coach`를 설치하고 한국어 아이템을 분석하기까지의 순서입니다. C 컴파일러는 필요하지 않습니다.

Based on poe2brain by lifan-builds (https://github.com/lifan-builds/poe2brain)

## 1. 저장소 받기

[Git](https://git-scm.com/download/win)을 설치하고 PowerShell에서 이 포크 저장소를 받습니다.

```powershell
git clone https://github.com/moongioh/poe2-kakao-coach.git C:\dev\poe2-kakao-coach
cd C:\dev\poe2-kakao-coach
```

ZIP으로 받았다면 원본의 자동 업데이트가 이 포크를 덮어쓰지 않도록 먼저 끄십시오. 설정은 새로 연 PowerShell 창부터 적용됩니다.

```powershell
setx POE2BRAIN_NO_AUTO_UPDATE 1
```

## 2. 설치

`uv`를 쓰면 Python 3.12를 따로 설치하지 않아도 됩니다. `uv`를 설치한 뒤에는 PowerShell 창을 새로 엽니다.

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

```powershell
cd C:\dev\poe2-kakao-coach
uv sync
```

`pip`으로 설치하려면 Python 3.12 이상에서 다음을 실행하고, 아래 명령의 `uv run`은 빼고 입력합니다.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e .
```

## 3. 카카오 서버 선택과 PoB2 준비

```powershell
uv run poe2 init kakao
uv run poe2 bootstrap pob2
uv run poe2 version --json
```

`init kakao`는 거래소 링크를 `poe.kakaogames.com`으로 바꾸고 기본 언어를 한국어로 정합니다. `bootstrap pob2`는 PoB2 계산 엔진을 내려받습니다. 마지막 명령에서 `"pob2_runtime_ready": true`가 보이면 준비가 끝난 것입니다.

영어 이름으로 출력하려면 `uv run poe2 init kakao --lang en`을 실행합니다.

## 4. AI 도구에 연결

```powershell
uv run poe2 setup-skill
uv run poe2 setup-mcp --dry-run
uv run poe2 setup-mcp
```

`setup-skill`은 Claude, Codex, Cursor 등에 사용법을 설치합니다. `setup-mcp`는 MCP 서버를 등록하며, `--dry-run`을 붙이면 바뀔 설정만 보여 줍니다. 등록되는 서버 이름은 원본과 같은 `poe2brain`입니다.

## 5. 한국어 아이템 분석

게임에서 아이템 위에 마우스를 올리고 `Ctrl+C`를 누른 다음 실행합니다.

```powershell
uv run poe2 trade parse --clipboard
uv run poe2 trade check --clipboard
```

`parse`는 베이스, 물리 DPS, 치명타 확률, 방어 수치, 옵션을 보여 줍니다. `check`는 비슷한 매물로 시세를 확인합니다. `Ctrl+Alt+C`로 복사하면 접두어·접미어, 옵션 등급, 분열·훼손 표시까지 읽습니다.

파일이나 문자열로 넘길 수도 있습니다.

```powershell
uv run poe2 trade parse --file item.txt --json
```

## 6. 거래소 링크

```powershell
uv run poe2 trade link --base "Spectral Kris" --league "정복자"
```

`https://poe.kakaogames.com/trade2/search/poe2/...` 주소가 나옵니다. 거래소에 로그인되어 있는 브라우저에서 엽니다.

리그는 `정복자`, `스탠다드`, `하드코어`, `하코`, `소자`, `하코 소자`처럼 적을 수 있습니다. `하드코어`는 상시 하드코어 리그이고, `하코`는 현재 리그의 하드코어입니다.

## 7. 창고 스캔

공개 탭은 계정 이름으로 읽습니다. `#` 뒤의 숫자까지 적습니다.

```powershell
uv run poe2 trade stash scan --account "계정이름#1234" --tab "덤프" --league "정복자"
```

비공개 탭은 직접 복사합니다. 아래 명령을 켜 두고 게임에서 아이템마다 `Ctrl+C`를 1초 정도 간격으로 누르면 점수가 바로 나옵니다. 끝내려면 PowerShell 창에서 `Ctrl+C`를 누릅니다. 그러면 상위 아이템의 시세를 조회합니다.

```powershell
uv run poe2 trade stash collect --save items.txt
uv run poe2 trade stash scan --file items.txt
```

| 옵션 | 뜻 |
| :--- | :--- |
| `--include-currency` | 화폐·룬·징조도 포함합니다. |
| `--min-score 45` | 이 점수보다 낮은 아이템은 시세를 조회하지 않습니다. |
| `--top 15` | 시세를 조회할 최대 개수입니다. 많을수록 거래소 요청 제한에 걸려 오래 걸립니다. |
| `--max-fetch 50` | 공개 탭에서 읽을 최대 개수입니다. 검색 한 번에 100개까지 나옵니다. |
| `--no-live-trade` | 시세 조회 없이 점수만 봅니다. |
| `--build build.xml` | PoB2 파일과 비교해 내 빌드에 좋은 아이템을 표시합니다. |

`--save`는 같은 이름의 파일을 덮어씁니다.

## 문제 해결

| 증상 | 확인할 것 |
| :--- | :--- |
| `poe2`를 찾지 못함 | `pyproject.toml`이 있는 폴더에서 `uv run poe2 ...`로 실행했는지 확인합니다. |
| 클립보드에 텍스트가 없다고 나옴 | 게임에서 아이템 위에 마우스를 둔 채 `Ctrl+C`를 다시 누릅니다. |
| 창고 스캔에 아이템이 안 나옴 | 탭이 공개인지, 계정 이름의 `#` 숫자와 리그가 맞는지 확인합니다. |
| 한글이 깨져 보임 | `chcp 65001`과 `$env:PYTHONUTF8 = "1"`을 실행합니다. |
| 옵션이 `unrecognized_mods`에 남음 | 번역표에 없는 옵션입니다. 나머지 옵션은 정상으로 분석됩니다. |

## 라이선스와 상표

이 포크는 GPL-3.0-only와 Section 7 추가 조건을 따릅니다([LICENSE](../../LICENSE), [ATTRIBUTION.md](../../ATTRIBUTION.md)). `poe2brain`과 `lifan-builds`는 lifan-builds의 상표이며([TRADEMARKS.md](../../TRADEMARKS.md)), 이 포크는 lifan-builds, 카카오게임즈, Grinding Gear Games와 제휴하지 않았습니다.
