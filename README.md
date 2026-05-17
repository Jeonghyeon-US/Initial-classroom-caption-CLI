# Classroom Caption Project CLI

로컬 영상·음원에서 수업용 플레이어가 읽을 수 있는 `project.json`과 `VTT` 자막을 생성하는 CLI입니다.

Replit 또는 GitHub Pages에 올라간 플레이어는 실행기 역할만 하고, 이 CLI는 사용자의 컴퓨터에서 사용자의 책임과 권한 범위 안에서 자막 파일을 만듭니다. 원본 영상·음원은 이 CLI 밖으로 업로드되지 않습니다. OpenAI 모드를 쓰는 경우에만 사용자가 선택한 오디오가 사용자의 OpenAI API 계정으로 전송됩니다.

## 출력물

- `파일명.project.json`: 수업용 플레이어의 구간 이동, 반복, 검수 상태까지 포함하는 프로젝트 파일
- `파일명.vtt`: 일반 동영상 플레이어와 브라우저 `<track>`에서도 쓸 수 있는 표준 WebVTT 파일
- `index.json`: 처리한 파일 목록
- `_raw_transcriptions/`: API 또는 로컬 Whisper 원본 응답 캐시

생성된 자막·가사 파일에는 원저작물의 대사나 가사가 포함될 수 있습니다. 수업 목적 범위 안에서만 보관·사용하고 공개 저장소에 올리지 마세요.

## 준비

Python 3.10 이상과 `ffmpeg`가 필요합니다.

```bash
brew install ffmpeg
```

바로 실행하려면 `run_caption_cli.sh`를 쓰면 됩니다. 개발용으로 설치해 명령처럼 쓰려면 아래도 가능합니다.

```bash
python -m pip install -e .
classroom-caption --help
```

OpenAI API를 사용할 때는 `.env.example`을 복사해 `.env`를 만들고 자신의 키를 넣습니다.

```bash
cd "/path/to/openai_transcription"
cp .env.example .env
```

```bash
OPENAI_API_KEY=""
```

`.env`는 `.gitignore`에 포함되어 있으므로 GitHub에 올리지 않습니다.

## OpenAI로 생성

```bash
./run_caption_cli.sh \
  --input "/path/to/media_folder" \
  --output-dir "/path/to/caption_projects" \
  --backend openai \
  --language en \
  --lesson "L5 Don't Touch, Please" \
  --grade "초등학교 4학년 영어"
```

기본 OpenAI 모델은 타임스탬프가 안정적인 `whisper-1`입니다. 긴 파일은 24MB를 넘지 않도록 임시 MP3로 전처리하고 필요한 경우 청크로 나눕니다. 이미 같은 `project.json`과 `VTT`가 있으면 다시 과금되지 않도록 건너뜁니다. 다시 만들 때만 `--force`를 붙입니다.

## 로컬 Whisper로 생성

OpenAI로 전송하지 않고 로컬에서 처리하려면 `faster-whisper`를 사용합니다.

```bash
./run_caption_cli.sh \
  --input "/path/to/media_folder" \
  --output-dir "/path/to/caption_projects" \
  --backend local-whisper \
  --local-model large-v3 \
  --device cpu \
  --compute-type int8 \
  --language en
```

`large-v3`는 정확도가 좋지만 CPU에서는 오래 걸릴 수 있습니다. 빠르게 확인하려면 `--local-model medium` 또는 `--local-model small`로 테스트한 뒤 최종본만 `large-v3`로 다시 생성하세요.
로컬 Whisper 의존성은 운영체제와 Python 버전에 따라 휠 지원이 달라질 수 있으므로, 설치 문제가 있으면 Python 3.10~3.12 가상환경에서 실행하는 편이 안전합니다.

## 노래와 가사 이동

파일명에 `song`, `parade`, `chant`, `lyric`이 들어가면 자동으로 `lyric` 구간으로 처리되어 플레이어에서 클릭 이동과 반복 연습에 맞게 쓰입니다. 강제로 지정할 수도 있습니다.

```bash
./run_caption_cli.sh --input "/path/to/song.mp4" --segment-type lyric
```

## 플레이어에서 사용

1. Replit/GitHub Pages 플레이어를 엽니다.
2. 영상·음원 파일과 생성된 `project.json` 또는 `VTT`를 선택합니다.
3. 수업 전 구간과 타이밍을 검수합니다.
4. 수업 모드에서 큰 자막 토글과 가사 줄 클릭 이동을 사용합니다.

`project.json`은 검수 상태, 구간 종류, 반복 가능 여부를 담습니다. `VTT`는 호환성이 좋은 표준 자막 파일입니다.

## 주요 옵션

```bash
./run_caption_cli.sh --help
```

- `--recursive`: 하위 폴더까지 미디어 검색
- `--prompt` 또는 `--prompt-file`: OpenAI 전사 힌트 지정
- `--segment-type caption|lyric|auto`: 일반 자막 또는 가사 이동 구간 지정
- `--denoise`: 약한 노이즈 제거 적용
- `--preprocess-only`: API 호출 없이 임시 오디오 생성만 확인
- `--keep-audio`: 전처리 오디오를 지우지 않고 남김
- `--force`: 기존 결과와 원본 응답 캐시를 무시하고 재생성

## 저작권·윤리 고지

이 도구는 중립적인 자막 생성 자동화 도구입니다. 사용자는 자신이 처리하는 영상·음원에 대해 전사, 외부 API 전송, 자막 저장, 수업 활용 권한이 있는지 직접 확인해야 합니다. 공개 저장소에는 원본 영상, 음원, 생성 자막, API key를 올리지 마세요.
