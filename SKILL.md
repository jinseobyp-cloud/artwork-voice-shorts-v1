---
name: artwork-voice-shorts-v1
version: 1.0.0
description: >
  유튜브 쇼츠·인스타그램 릴스·틱톡(60초+) 3대 플랫폼 동시 공략을 위한
  Google AI Studio TTS 음성 지원 명화·아카이브 쇼츠 전용 독립 엔진.
  기존 artwork-shorts-v6.2와 painting-cinema-v1은 일체 수정하지 않고,
  별도 독립 폴더에서 구동한다.
---

# 음성 지원 명화 쇼츠 독립 엔진 (`artwork-voice-shorts-v1`)

기존 무성 쇼츠 엔진(`artwork-shorts-v6.2`)의 9:16 화면 연출·안전구역·자막 품질과
롱폼 엔진(`painting-cinema-v1`)의 오디오 중심 타임라인·3-Bus 믹싱 구조를 결합하되,
**Google AI Studio TTS 음성과 틱톡 60초+ 규격**에 맞춰 새롭게 구축하는 완전 독립 엔진이다.

## 1. 절대 보존 및 기술 원칙
1. **기존 엔진 수정 금지**: `artwork-shorts-v6.2` 및 `painting-cinema-v1` 폴더와 내부 파일은 읽기 참고만 허용하며, 단 한 줄도 수정하거나 덮어쓰지 않는다.
2. **가벼운 순수 엔진 유지**: 영상 편집 래퍼 라이브러리(`MoviePy`, `ffmpeg-python`)는 사용하지 않으며, `Pillow + fonttools + 시스템 FFmpeg/FFprobe` 기반으로 frames와 오디오를 직접 합성한다.
3. **API 키 보안**: Google AI Studio API 키는 반드시 프로젝트 내부 `.env` 파일(`GEMINI_API_KEY`)로만 관리하고, `.gitignore`에 `.env`를 등록해 GitHub 등에 유출되지 않게 한다.
4. **초보자 친화 실행**: 사용자에게 복잡한 터미널 명령어를 직접 입력시키지 않고, 안티그래비티가 환경 점검·패키지 설치·실행을 직접 대행한다.

## 2. 틱톡 60초+ 대응 듀얼 러닝타임 규격
- **`tiktok_60plus` (기본값, 권장 61.0 ~ 72.0초)**:
  - 틱톡 60초+ 수익화 기준을 안전하게 충족하면서 유튜브 쇼츠(최대 3분)와 인스타 릴스(최대 90초)에 원소스로 동시 업로드할 수 있는 표준 규격.
- **`shorts_compact` (선택값, 권장 35.0 ~ 55.0초)**:
  - 호흡이 짧은 작품이나 빠른 테스트용 규격.

## 3. Google AI Studio TTS 음성 파이프라인 (`voice_tts.py`)
1. **컷별 음성 자동 생성**: `project.json`의 각 컷에 작성된 `narration_{lang}`(실제 읽을 구어체 대본)과 `voice_direction`(예: "낮고 차분한 다큐멘터리 톤", "반전 직전 살짝 멈추며 속삭이듯")을 Google AI Studio TTS로 전송해 `cut_01.wav`, `cut_02.wav` 형태로 컷별 음성을 생성한다.
2. **음성 주도 타임라인 (Audio-Driven)**:
   - 글자 수 계산 공식을 폐기하고, 생성된 각 WAV 파일의 실제 재생 길이를 `ffprobe`로 측정한다.
   - 각 컷의 음성 앞뒤로 `0.15 ~ 0.35초`의 자연스러운 숨 고르기 여백(`padding_sec`)을 더해 컷 길이를 자동 확정한다.
3. **0.2초 즉각 보이스 훅**:
   - Cut 1은 `cold_open_macro` 확대 구도로 시작하며, 영상 시작 `0.2초 이내`에 첫 내레이션(역설적 질문 또는 충격적 단서)이 터져 초반 이탈을 방어한다.

## 4. 대본(`narration`)과 화면 자막(`subtitle`) 분리 규칙
- **`narration_{lang}` (귀로 듣는 대본)**: 자연스럽게 들리는 스토리텔링 구어체·서사체.
- **`subtitle_{lang}` (눈으로 보는 자막)**: 내레이션 전체를 그대로 띄우지 않고 핵심 문장 1~2줄로 간결하게 정리한다.
- **타이포 및 안전구역**:
  - `cinema_lyric` 세리프 스타일(`48px`, 물리 폭 `<= 720px`, 부드러운 그림자, 시맨틱 강조색 골드/레드/블루)을 유지한다.
  - 유튜브 쇼츠·인스타 릴스·틱톡 UI에 가려지지 않도록 하단 자막 상한을 **`y <= 1380px`**로 제한하고, 렌더링 후 `debug_safezone_grid.jpg`를 자동 생성한다.

## 5. 3-Bus 오디오 믹싱 & 엔딩 최적화
1. **3-Bus 구조 (`audio_mixer.py`)**:
   - **Voice Bus**: TTS 음성을 가장 선명하게 배치(노이즈 정리 및 적정 음량 유지).
   - **BGM Bus**: 작품 분위기에 맞는 음악을 배치하되, 음성이 나올 때만 `-14dB` 수준으로 부드럽게 낮아지고(`sidechaincompress`) 컷 사이 여백이나 반전 구간에서 자연스럽게 살아나도록 믹싱한다. (명화에 부적합한 트랩·공포·드론 장르 차단 유지)
   - **SFX Bus**: 필요 시 종이 넘김음(`paper_turn.wav`) 등 절제된 효과음만 소량 배치.
   - 최종 음압은 `-16.0 LUFS`로 균일하게 맞춘다.
2. **짧고 여운 있는 엔딩 (`gallery_linger_voice`)**:
   - 마지막 내레이션이 끝난 뒤 시청자 이탈을 막기 위해 엔딩 도록은 **`2.5 ~ 3.5초`**로 압축한다.
   - 웜 화이트(`#F7F5F0`) 배경 위 3줄 세리프 명판(작품명·작가명·소장처)만 표시하고, `(Public Domain)` 같은 법무 표기는 설명란으로 이관한다.

## 6. 출력물 및 3단계 언어 운영
- **저장 경로**: 기존 무성 쇼츠와 섞이지 않도록 `E:\유튜브 쇼츠\완성본_음성\{project}\{lang}\` 폴더에 자동 저장한다.
- **기본 출고 세트**: `final_{lang}.mp4` + `reels_cover_{lang}.jpg`(3:4 프로필 그리드 안전구역 준수) + `title_{lang}.txt` + `description_{lang}.txt` + `pinned_comment_{lang}.txt` + `reels_caption_{lang}.txt` + `debug_safezone_grid.jpg`.
- **단계별 제작**: 한국어(`ko`)를 먼저 완성해 보고한 뒤, 영어(`en`)·일본어(`ja`) 변주 버전과 4:5 캐러셀 제작 여부를 순서대로 물어본다.
- **품질 검증**: 저작권 4중 확인(`evidence/`), 어미 반복 및 상투적 평가어(`걸작`, `충격적인` 등) 금지, 음성 끊김·무음 오류 체크를 통과해야 최종 출고한다.

---

## 7. 독립 엔진 스크립트 구조 (`scripts/`)
- `scripts/voice_tts.py`: Google AI Studio TTS(`google-genai`) 기반 컷별 WAV 생성 + `ffprobe` 실측 + 숨 고르기 여백(`padding_sec`) 기반 Audio-Driven 타임라인 확정기 (API 키 없을 시 테스트용 무음/스크래치 모드 지원)
- `scripts/render_engine.py`: 9:16(1080×1920) Pillow AFFINE 서브픽셀 카메라 샷(`cold_open_macro`, `push_in`, `pull_out`, `pan_lr`, `gallery_linger_voice`), `ambient_blur_bg`, `cinema_lyric` 세리프 자막(`48px`, 폭 `<= 720px`, `y <= 1380px`), `reels_cover_{lang}.jpg`, `debug_safezone_grid.jpg` 렌더러
- `scripts/audio_mixer.py`: FFmpeg 3-Bus(Voice + BGM `-14dB` 사이드체인 덕킹 + SFX) 오디오 믹서 (`-16.0 LUFS` 정규화)
- `scripts/qc_validator.py`: 저작권 4중 확인(`evidence/`), 금지 평가어·어미 반복·법무 괄호 유출 차단, BGM 무드 가드, 음성 끊김/무음 및 `-16.0 LUFS` 오차 검증기
- `scripts/pipeline.py`: 위 4개 모듈을 하나로 묶어 `project.json` → `E:\유튜브 쇼츠\완성본_음성\{project}\{lang}\` 자동 출고까지 원클릭으로 실행하는 마스터 파이프라인

---

## 8. 고흐 10편 특별전 확정 기본값 (Permanent Series Preset)
- **음성**: `Charon` 고정, 1.0배속, **전체 대사 단 1회 API 호출 + 무음 구간 DP 자동 분할(`single_call_tts=True`)**. 엔딩 멘트는 `"고흐 특별 전시, N번째 작품..."` 형태로 작성해 오발음(`특별천`) 방지.
- **자막 & 그라데이션**: `NotoSerifKR-Bold.otf` `58px` (`<= 720px`, `y <= 1380px`), 컷당 핵심 단어 1~2개 `[gold]`(`#FFD84D`) 강조, 경계선 없는 하단 smoothstep 그라데이션.
- **상단 배지**: `series_badge` (`"고흐 특별전 · NN/10"`) 알약형 반투명 배지 + 얇은 골드 테두리 (`고흐 특별전` 골드 / `· NN/10` 흰색).
- **공용 표지 (`cover_{lang}.jpg`)**: `1080×1920` (인스타 3:4 / 틱톡 / 쇼츠 공용 안전구역 `y=340~1440`, 좌우 여백 `90px`), `42px` 배지(`y=380`) + `80px` 2줄 후킹(`y=1120~1315`) + 골드 구분선 + `30px` 작품명(연도)(`y=1368`). `include_cover_intro=true` 시 맨 앞 `0.1초`(3프레임) 삽입 가능.
- **고정 연출**: 인물 머리 잘림 방지(`_compute_roi_box`), 은은한 3-Bus BGM 덕킹(`-14dB`, `-16.0 LUFS`), 웜 화이트(`#F7F5F0`) 액자 도록 엔딩 유지.
- **마스터 편성표**: `references/gogh_special_10_master_schedule.json` 및 `.md` 참조. 회차 요청 시 표의 `cover_line1` (흰색) + `cover_line2` (골드)로 `cover_ko.jpg` 생성 및 `title_ko`를 결과 안내에 함께 제공.
