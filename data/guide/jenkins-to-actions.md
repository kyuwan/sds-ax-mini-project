# 사내 Jenkins → GitHub Actions 전환 가이드

> **[데모용 가상 데이터]** 이 문서의 runner, 설치 도구 버전, 사내 Action, secret 이름, 서버 주소는 모두 데모를 위해 만든 가상 값입니다. 운영 전에 실제 사내 값으로 바꾸고, 바꾼 뒤에는 Chroma에 다시 색인해야 합니다.
>
> 이 문서는 H2(`##`) 단위로 잘라 검색합니다. 그래서 각 H2 섹션은 다른 섹션을 읽지 않아도 이해할 수 있도록 썼습니다.

## 1. 가이드 사용 규칙

이 섹션은 Jenkins → Actions 전환에 공통으로 적용하는 규칙입니다.

- 사내 GHES 주소는 `https://github.example.com`입니다. (가상 값)
- **우선순위**: 이 가이드가 GitHub와 Jenkins 공식 문서보다 우선합니다.
  - 두 문서의 내용이 다르면 이 가이드를 따르고, 차이가 있다는 점을 답변에 적습니다.
- **매핑이 없는 항목**
  - 이 가이드에 매핑이 없는 Jenkins 문법, 플러그인, 도구는 추측해서 변환하지 않습니다.
  - 그 부분은 `# TODO(j2a): <원본 내용> - 가이드에 매핑 없음` 주석으로 남기고, 변환 보고서에 기록합니다.
  - TODO로 남긴 부분에는 변환한 값을 함께 쓰지 않습니다. 예: TODO로 남긴 `when` 조건에 `if`를 붙이지 않습니다.
- **기본값**
  - 사용할 수 있는 기본값은 이 문서에 "기본값"으로 적힌 것뿐입니다.
- **값 계산**
  - 단위나 시간대를 바꿔야 하는 값(`timeout`, `cron`)은 18절 표대로 계산합니다. 표에 없는 계산은 하지 않습니다.
- **step 이름**
  - step의 `name:`은 stage 이름을 그대로 씁니다.
  - stage에서 나오지 않은 step(`post` 알림, 추가한 checkout 등)에는 `name:`을 붙이지 않습니다. 이름을 새로 짓지 않습니다.
- **Shared Library**
  - 호출한 함수의 소스(`vars/`, `src/`)가 있으면 소스가 하는 일을 이 가이드 규칙대로 step으로 펼칩니다.
  - 소스가 없으면 동작을 추측하지 않고 TODO로 남깁니다(16절).
- **runner**
  - GitHub 호스팅 runner(`ubuntu-latest`, `windows-latest` 등)는 사내 GHES에서 쓸 수 없습니다.
  - 반드시 2절의 사내 self-hosted runner 라벨을 씁니다.
- **Action**
  - 쓸 수 있는 Action은 6절(사내 inner-actions)과 7절(공개 Action)에 적힌 것뿐입니다.
  - 버전은 6·7절 표에 적힌 ref(태그나 브랜치)를 그대로 씁니다. 커밋 SHA는 쓰지 않습니다. 예: `@v2`
- **워크플로 파일**
  - 위치는 `.github/workflows/`입니다.
  - 파일 이름은 전환을 요청할 때 정한 워크플로 이름입니다. 정하지 않으면 `ci.yml`입니다. 영문 소문자, 숫자, `-`만 씁니다. 예: `build-and-test.yml`

## 2. 사내 Runner 목록

사내에서 쓸 수 있는 self-hosted runner와 `runs-on`에 적을 라벨입니다. `runs-on`에는 표의 라벨 배열을 **그대로** 씁니다.

| Runner 그룹 | `runs-on` 라벨 | OS | 용도 | 동시 실행 |
|---|---|---|---|---|
| linux-standard | `[self-hosted, linux, x64, standard]` | Ubuntu 22.04 | 일반 빌드와 테스트 (Java, Node, Python, Go) | 40 |
| linux-docker | `[self-hosted, linux, x64, docker]` | Ubuntu 22.04 | Docker 이미지 빌드·푸시, `container:` 작업 | 20 |
| linux-large | `[self-hosted, linux, x64, large]` | Ubuntu 22.04 | 메모리를 많이 쓰는 빌드 (16 vCPU / 64 GB) | 8 |
| linux-gpu | `[self-hosted, linux, x64, gpu]` | Ubuntu 22.04 | CUDA 빌드, ML 테스트 | 4 |
| windows-msbuild | `[self-hosted, windows, x64, msbuild]` | Windows Server 2022 | .NET, MSBuild, Visual Studio 빌드 | 10 |
| macos-xcode | `[self-hosted, macos, arm64, xcode]` | macOS 15 | iOS, macOS 빌드 | 4 |
| linux-security | `[self-hosted, linux, x64, security]` | Ubuntu 22.04 | Blackduck, SonarQube 등 보안 스캔 (스캔 서버로 가는 네트워크가 열려 있음) | 6 |

- **기본값**: Jenkins의 `agent any`와 라벨이 없는 agent는 `[self-hosted, linux, x64, standard]`로 변환합니다.
- 표에 없는 라벨은 만들지 않습니다.
- 3~5절에 각 runner에 설치된 도구와 버전이 있습니다.

## 3. Runner 설치 도구: linux-standard, linux-large, linux-security

`[self-hosted, linux, x64, standard]`, `[self-hosted, linux, x64, large]`, `[self-hosted, linux, x64, security]` runner에 공통으로 설치된 도구입니다.

| 도구 | 설치 버전 | 기본 버전 | 버전 선택 방법 |
|---|---|---|---|
| Git | 2.47 | 2.47 | - |
| JDK (Temurin) | 8, 11, 17, 21, 25 | 17 | runner OS 환경 변수 `JAVA_HOME_8_X64`, `JAVA_HOME_11_X64`, `JAVA_HOME_17_X64`, `JAVA_HOME_21_X64`, `JAVA_HOME_25_X64` 중 하나를 step에서 `echo "JAVA_HOME=$JAVA_HOME_21_X64" >> "$GITHUB_ENV"`처럼 넣습니다. 이 변수들은 `${{ env.* }}`로 읽을 수 없습니다. 기본 버전(17)이면 이 step이 필요 없습니다. |
| Maven | 3.9.9 | 3.9.9 | `mvn`. 사내 미러 설정은 8절을 따릅니다. |
| Gradle | 8.14, 9.1 | 8.14 | 프로젝트에 wrapper(`./gradlew`)가 있으면 wrapper를 우선 사용합니다. |
| Node.js | 20, 22, 24 | 22 | `actions/setup-node@v4`의 `node-version`으로 고릅니다. 설치된 버전을 쓰므로 다운로드하지 않습니다. |
| Python | 3.11, 3.12, 3.13 | 3.12 | `actions/setup-python@v5`의 `python-version`으로 고릅니다. |
| Go | 1.24, 1.25 | 1.25 | `actions/setup-go@v5`의 `go-version`으로 고릅니다. |
| Docker CLI | 28.x | 28.x | 이 runner에는 Docker 데몬이 없습니다. 이미지를 빌드하려면 linux-docker runner를 씁니다. |
| kubectl | 1.33 | 1.33 | - |
| Helm | 3.18 | 3.18 | - |
| jq, yq, curl, zip | 최신 | - | - |

- **linux-security runner**에는 추가로 Black Duck Detect 10.x와 SonarScanner CLI 7.x가 설치되어 있습니다.
  - 다만 스캔은 직접 실행하지 않고, 6절의 `inner-actions/blackduck-scan@v2`를 씁니다(12절).

## 4. Runner 설치 도구: linux-docker, linux-gpu

`[self-hosted, linux, x64, docker]`와 `[self-hosted, linux, x64, gpu]` runner의 설치 도구입니다. 3절의 도구는 모두 들어 있고, 아래 도구가 추가로 설치되어 있습니다.

| 도구 | 설치 버전 | 설치된 runner | 비고 |
|---|---|---|---|
| Docker Engine + Buildx | 28.x / 0.25 | linux-docker | `container:`와 `services:`를 쓸 수 있습니다. |
| 사내 레지스트리 로그인 설정 | - | linux-docker | 레지스트리는 `registry.example.com`입니다. 로그인은 `inner-actions/docker-build-push@v1`이 처리합니다. |
| NVIDIA Driver | 570.x | linux-gpu | |
| CUDA Toolkit | 12.4, 12.8 | linux-gpu | 기본 버전은 12.8입니다. `CUDA_HOME_12_4`나 `CUDA_HOME_12_8`을 `CUDA_HOME`에 넣어 고릅니다. |
| cuDNN | 9.x | linux-gpu | |

- `container:`와 `services:`는 linux-docker runner에서만 동작합니다. 다른 runner에서 쓰면 변환 오류입니다.

## 5. Runner 설치 도구: windows-msbuild, macos-xcode

### windows-msbuild (`[self-hosted, windows, x64, msbuild]`)

| 도구 | 설치 버전 | 비고 |
|---|---|---|
| Visual Studio Build Tools | 2022 (17.x) | `msbuild`가 PATH에 있습니다. |
| .NET SDK | 8.0, 9.0 | 기본 버전은 8.0입니다. `actions/setup-dotnet@v4`로 고릅니다. |
| JDK (Temurin) | 17, 21 | 기본 버전은 17입니다. |
| Git for Windows | 2.47 | |
| PowerShell | 7.5 | **기본값**: 이 runner의 `run:` 기본 셸은 `pwsh`입니다. |
| NuGet CLI | 6.x | 사내 NuGet 미러 설정은 8절을 따릅니다. |

### macos-xcode (`[self-hosted, macos, arm64, xcode]`)

| 도구 | 설치 버전 | 비고 |
|---|---|---|
| Xcode | 16.4, 26.0 | 기본 버전은 16.4입니다. `sudo xcode-select -s /Applications/Xcode_26.0.app`으로 바꿉니다. |
| CocoaPods | 1.16 | |
| fastlane | 2.228 | |
| Node.js | 22 | |
| Ruby | 3.3 | |

## 6. 사용 가능한 Action: 사내 inner-actions

사내 Action은 `inner-actions` org에 있습니다. `uses:`에는 아래 표의 값을 **그대로** 씁니다.

| `uses` | 용도 | 주요 입력 (`with`) | 필요한 secret |
|---|---|---|---|
| `inner-actions/setup-mirror@v1` | Maven, Gradle, npm, pip, NuGet이 사내 미러를 쓰도록 설정합니다. | `tools` (예: `maven,npm`) | 없음 (runner에 설정되어 있음) |
| `inner-actions/blackduck-scan@v2` | Black Duck 스캔을 실행합니다. | `project-name`, `version-name`, `scan-mode` (`RAPID` 또는 `INTELLIGENT`), `fail-on-severity` | `BLACKDUCK_TOKEN` |
| `inner-actions/sonarqube-scan@v1` | SonarQube 정적 분석을 실행합니다. | `project-key`, `sources` | `SONAR_TOKEN` |
| `inner-actions/nexus-upload@v1` | 빌드 산출물을 사내 Nexus에 업로드합니다. | `repository`, `files` | `NEXUS_USERNAME`, `NEXUS_PASSWORD` |
| `inner-actions/docker-build-push@v1` | 이미지를 빌드해 사내 레지스트리에 푸시합니다. | `image`, `tags`, `context`, `dockerfile` | `REGISTRY_USERNAME`, `REGISTRY_PASSWORD` |
| `inner-actions/junit-report@v1` | JUnit XML 결과를 요약해 워크플로 결과 화면에 표시합니다. | `report-paths` | 없음 |
| `inner-actions/notify-messenger@v1` | 사내 메신저 채널로 알림을 보냅니다. | `channel`, `message`, `status` | `MESSENGER_WEBHOOK` |
| `inner-actions/notify-mail@v1` | 사내 메일로 알림을 보냅니다. | `to`, `subject`, `body` | 없음 (사내 SMTP 릴레이 사용) |
| `inner-actions/ssh-agent@v1` | SSH 개인 키를 ssh-agent에 등록합니다. | `private-key` | 키를 담은 secret |

- 표에 없는 `inner-actions/*`는 쓰지 않습니다. 필요한 Action이 없으면 TODO로 남깁니다.

## 7. 사용 가능한 Action: 공개 Action (GHES 동기화)

사내 GHES에 동기화된 공개 Action 중 쓸 수 있는 목록입니다. 이 표와 6절에 없는 Action은 쓰지 않습니다.

| `uses` | 용도 | 비고 |
|---|---|---|
| `actions/checkout@v4` | 소스를 체크아웃합니다. | |
| `actions/setup-java@v4` | JDK를 설정합니다. | 설치된 JDK(3절)를 쓰는 편이 빠릅니다. |
| `actions/setup-node@v4` | Node.js를 설정합니다. | |
| `actions/setup-python@v5` | Python을 설정합니다. | |
| `actions/setup-go@v5` | Go를 설정합니다. | |
| `actions/setup-dotnet@v4` | .NET SDK를 설정합니다. | windows-msbuild runner |
| `actions/cache@v4` | 의존성을 캐시합니다. | |
| `actions/upload-artifact@v3` | 산출물을 업로드합니다. | **사내 GHES에서는 v4를 지원하지 않으므로 v3을 씁니다.** (가상 규칙. 실제 GHES 버전에서 확인 필요) |
| `actions/download-artifact@v3` | 산출물을 내려받습니다. | upload-artifact와 버전을 맞춥니다. |

## 8. 사내 미러와 프록시

- 사내 runner는 외부 인터넷에 바로 접근할 수 없습니다.
- 패키지는 사내 미러에서 받습니다.
- Jenkins에서 `settings.xml`, `.npmrc`, `pip.conf`를 `configFileProvider`로 넣었다면, `inner-actions/setup-mirror@v1` 한 단계로 바꿉니다.

| Jenkins 원본 | Actions 변환 |
|---|---|
| `configFileProvider([configFile(fileId: 'maven-settings', ...)])` | `- uses: inner-actions/setup-mirror@v1` + `with: { tools: maven }` |
| `.npmrc`를 넣는 단계 | `- uses: inner-actions/setup-mirror@v1` + `with: { tools: npm }` |
| `pip.conf`를 넣는 단계 | `- uses: inner-actions/setup-mirror@v1` + `with: { tools: pip }` |

- 미러 주소는 Action 안에 들어 있으므로 워크플로에 직접 적지 않습니다.

## 9. Jenkins 문법 → Actions 매핑

Declarative Pipeline 문법을 Actions로 바꾸는 규칙입니다. 표에 없는 문법은 16절대로 TODO로 남깁니다.

### 실행 환경 (agent, tools)

| Jenkins | Actions | 비고 |
|---|---|---|
| `pipeline { }` | 워크플로 파일 1개 | |
| `agent any` | `runs-on: [self-hosted, linux, x64, standard]` | 기본값 (2절) |
| `agent { label 'x' }` | 10절 라벨 매핑 표의 `runs-on` | |
| `agent { docker { image 'img' } }` | job에 `runs-on: [self-hosted, linux, x64, docker]` + `container: img` | |
| `agent none` + stage별 agent | stage마다 job을 하나씩 만들고, 각 job에 `runs-on`을 둡니다. | |
| `tools { jdk 'jdk17' }` | 생략. 기본 JDK가 17입니다. | 3절 |
| `tools { jdk 'jdk21' }` 등 17이 아닌 버전 | checkout 다음 step에 `- run: echo "JAVA_HOME=$JAVA_HOME_21_X64" >> "$GITHUB_ENV"` | 3절 표에 있는 버전만 씁니다. 표에 없는 버전은 TODO로 남깁니다. |
| `tools { maven 'maven3' }` | 생략 (runner에 Maven 3.9.9가 설치되어 있음) | |
| `tools { nodejs 'node20' }` | `- uses: actions/setup-node@v4` + `with: { node-version: 20 }` | |

### stage와 명령

| Jenkins | Actions | 비고 |
|---|---|---|
| `stages { stage('A') { } }` | 같은 agent를 쓰는 stage들은 job 1개의 step 묶음으로, agent가 다르면 job을 나눕니다. | step `name:`에 stage 이름을 적습니다. |
| `steps { sh 'cmd' }` | `- run: cmd` | Linux와 macOS의 기본 셸은 bash입니다. |
| `bat 'cmd'` | `- run: cmd` + `shell: cmd` | |
| `powershell 'cmd'` | `- run: cmd` + `shell: pwsh` | |
| `checkout scm` | `- uses: actions/checkout@v4` | 모든 job의 첫 step입니다. |
| `dir('sub') { sh 'cmd' }` | `- run: cmd` + `working-directory: sub` | |
| `environment { K = 'v' }` | `env: { K: v }` (workflow, job, step 수준 중 원래 위치에 맞게) | 자격 증명이면 11절을 따릅니다. |
| `parallel { stage('A') {} stage('B') {} }` | job A와 job B를 따로 만듭니다(`needs` 없음). | 같은 명령을 축만 바꿔 돌린다면 `strategy.matrix`를 씁니다. |

### 파라미터와 트리거

| Jenkins | Actions | 비고 |
|---|---|---|
| `parameters { string(name: 'X', defaultValue: 'd') }` | `on.workflow_dispatch.inputs.X` (`type: string`, `default: d`) | 참조는 `${{ inputs.X }}`로 합니다. |
| `parameters { booleanParam(...) }` | `workflow_dispatch.inputs` (`type: boolean`) | |
| `parameters { choice(...) }` | `workflow_dispatch.inputs` (`type: choice`, `options`) | |
| `triggers { cron('H 2 * * *') }` | `on.schedule: - cron: '0 17 * * *'` | `H`를 0으로 바꾸고 KST 시각을 UTC로 바꿉니다. 계산법은 18절에 있습니다. |
| `triggers { pollSCM(...) }` | `on.push` (대상 브랜치 지정) | |
| `triggers { upstream(...) }` | `on.workflow_run` | 상위 워크플로 이름을 사용자에게 확인합니다. TODO로 남깁니다. |
| `triggers`가 없음 | 15절 트리거 기본값 | |

### options

| Jenkins | Actions | 비고 |
|---|---|---|
| `options { timeout(time: 30, unit: 'MINUTES') }` | job에 `timeout-minutes: 30` | 단위가 `MINUTES`가 아니면 18절대로 분으로 바꿉니다. stage 안의 `timeout(...) { }`은 그 step에 `timeout-minutes`를 붙입니다. |
| `options { timestamps() }`, `ansiColor` | 삭제 | Actions가 기본으로 제공합니다. |
| `options { buildDiscarder(...) }` | 삭제 | 보관 기간은 저장소 설정으로 관리합니다. |
| `options { retry(n) }` | TODO | Actions에는 job 재시도 문법이 없습니다. |
| `options { disableConcurrentBuilds() }` | `concurrency: { group: ${{ github.workflow }}-${{ github.ref }}, cancel-in-progress: false }` | |

### 조건 (when)

| Jenkins | Actions | 비고 |
|---|---|---|
| `when { branch '<브랜치>' }` | `if: github.ref == 'refs/heads/<브랜치>'` | `<브랜치>`에는 원본의 브랜치 이름을 그대로 넣습니다. |
| `when { anyOf { branch 'a'; branch 'b' } }`, `when { allOf { ... } }` | 조건마다 위 규칙대로 바꿔 `anyOf`는 `\|\|`, `allOf`는 `&&`로 잇습니다. | 조건마다 그 원본 줄을 인용합니다. 바꿀 수 없는 조건이 하나라도 있으면 `if` 전체를 TODO로 남깁니다. |
| `when { environment name: '<이름>', value: '<값>' }` | step에 `if: env.<이름> == '<값>'` | job 수준 `if`에서는 `env`를 쓸 수 없으므로 step마다 붙입니다. |
| `when { expression { ... } }` | `if:` 식으로 바꿉니다. Groovy 식을 그대로 옮길 수 없으면 TODO로 남깁니다. | |

### 산출물과 테스트 결과

| Jenkins | Actions | 비고 |
|---|---|---|
| `stash` / `unstash` | `actions/upload-artifact@v3` / `actions/download-artifact@v3` + `needs` | 이름은 17절을 따릅니다. |
| `archiveArtifacts 'x'` | `actions/upload-artifact@v3` + `with: { path: x }` | Nexus에 올려야 하면 `inner-actions/nexus-upload@v1`을 씁니다. |
| `junit 'reports/*.xml'` | `inner-actions/junit-report@v1` + `with: { report-paths: reports/*.xml }` + `if: always()` | |

### 빌드 후 처리 (post)

| Jenkins | Actions | 비고 |
|---|---|---|
| `post { always { } }` | 마지막 step들에 `if: always()` | |
| `post { success { } }` | `if: success()` | |
| `post { failure { } }` | `if: failure()` | |
| `post { cleanup { } }` | 삭제 | self-hosted runner는 job이 끝나면 작업 공간을 정리합니다. |

### 승인과 다른 job 연동

| Jenkins | Actions | 비고 |
|---|---|---|
| `input message: '...'` | job에 `environment: production` (환경의 required reviewers로 승인) | 환경 이름과 승인자는 TODO로 남깁니다. |
| `build job: 'other'` | TODO | 다른 워크플로를 실행하려면 대상 저장소와 권한을 확인해야 합니다. |
| `copyArtifacts` | TODO | |
| `lock(...)`, `milestone` | TODO | 비슷한 효과가 필요하면 `concurrency`를 검토합니다. |

## 10. Jenkins agent 라벨 → runs-on 매핑

사내 Jenkins에서 쓰던 agent 라벨을 Actions runner 라벨로 바꾸는 표입니다.

| Jenkins 라벨 | `runs-on` |
|---|---|
| (라벨 없음), `any`, `linux`, `build`, `centos7`, `ubuntu` | `[self-hosted, linux, x64, standard]` |
| `docker`, `docker-build` | `[self-hosted, linux, x64, docker]` |
| `highmem`, `large` | `[self-hosted, linux, x64, large]` |
| `gpu`, `cuda` | `[self-hosted, linux, x64, gpu]` |
| `windows`, `win`, `msbuild`, `dotnet` | `[self-hosted, windows, x64, msbuild]` |
| `mac`, `macos`, `ios`, `xcode` | `[self-hosted, macos, arm64, xcode]` |
| `security`, `scan`, `blackduck` | `[self-hosted, linux, x64, security]` |
| `kubernetes { }` agent, Scripted `podTemplate(...) { node(POD_LABEL) { } }` | TODO. 사내 Actions에는 Kubernetes pod runner가 없습니다. job을 만들지 않고 `# TODO(j2a):` 주석만 남깁니다. `containerTemplate`의 이미지가 있어도 docker runner나 `container:`로 바꾸지 않습니다. |
| 위 표에 없는 라벨 | TODO. 추측해서 매핑하지 않습니다. |

- 라벨 식(`'linux && docker'`)은 더 구체적인 쪽으로 매핑합니다. 예: `linux && docker` → docker runner
- 구체성을 판단할 수 없으면 TODO로 남깁니다.

## 11. 자격 증명 (withCredentials → secrets)

Jenkins의 `withCredentials`와 `credentials()`를 GitHub Actions secret으로 바꾸는 규칙입니다.

### secret 이름 규칙

- Jenkins `credentialsId`를 대문자로 바꾸고, `-`와 `.`을 `_`로 바꾼 값이 secret 이름입니다.
  - 예: `nexus-deploy` → `NEXUS_DEPLOY`
- `usernamePassword` 자격 증명은 secret 두 개로 나눕니다.
  - `<이름>_USERNAME`과 `<이름>_PASSWORD`
- `file` 자격 증명은 파일 내용을 base64로 인코딩해 `<이름>_B64` secret 하나로 저장합니다.
  - 예: `kubeconfig-dev` → `KUBECONFIG_DEV_B64`
- secret 값은 워크플로에 절대 적지 않습니다.
- `env:`를 통해 step에 넣고, `${{ secrets.X }}`로만 참조합니다.

### 종류별 변환

| Jenkins | Actions |
|---|---|
| `string(credentialsId: 'api-token', variable: 'TOKEN')` | step `env: { TOKEN: ${{ secrets.API_TOKEN }} }` |
| `usernamePassword(credentialsId: 'nexus-deploy', usernameVariable: 'U', passwordVariable: 'P')` | step `env: { U: ${{ secrets.NEXUS_DEPLOY_USERNAME }}, P: ${{ secrets.NEXUS_DEPLOY_PASSWORD }} }` |
| `file(credentialsId: 'kubeconfig', variable: 'KCFG')` | secret `KUBECONFIG_B64`(base64 값, 이름 규칙은 위와 같음)을 step에서 `echo "$KUBECONFIG_B64" \| base64 -d > "$RUNNER_TEMP/kcfg"`로 파일로 만든 뒤 `KCFG`에 그 경로를 넣습니다. |
| `sshUserPrivateKey(credentialsId: 'deploy-key', ...)` | `- uses: inner-actions/ssh-agent@v1` + `with: { private-key: ${{ secrets.DEPLOY_KEY }} }` |
| `environment { X = credentials('id') }` | job `env: { X: ${{ secrets.ID }} }` (usernamePassword면 `X_USR`, `X_PSW`를 각각 매핑) |

### 공용 secret (org 수준에 이미 등록됨)

아래 secret은 사내 플랫폼팀이 org 수준에 등록해 두었습니다. 저장소에서 따로 등록할 필요가 없습니다.

| Secret | 용도 |
|---|---|
| `BLACKDUCK_TOKEN` | Black Duck 스캔 |
| `SONAR_TOKEN` | SonarQube 분석 |
| `NEXUS_USERNAME`, `NEXUS_PASSWORD` | Nexus 업로드 |
| `REGISTRY_USERNAME`, `REGISTRY_PASSWORD` | 사내 Docker 레지스트리 |
| `MESSENGER_WEBHOOK` | 사내 메신저 알림 |

- Jenkins credential이 위 용도에 해당하면 위의 공용 secret 이름을 씁니다.
  - 예: Jenkins `nexus-deploy` → `NEXUS_USERNAME` / `NEXUS_PASSWORD`
- 그 밖의 secret은 저장소 관리자가 직접 등록해야 합니다.
  - 변환 보고서에 "등록해야 할 secret 목록"으로 남깁니다.

## 12. Black Duck 스캔

Jenkins에서 Black Duck(Synopsys Detect)을 돌리던 단계를 Actions로 바꾸는 규칙입니다.

### 실행 환경

- **runner**: Black Duck 스캔 job은 `[self-hosted, linux, x64, security]`에서 실행합니다.
  - 다른 runner에서는 스캔 서버로 가는 네트워크가 막혀 있습니다.
- **Action**: `inner-actions/blackduck-scan@v2`를 씁니다.
  - `curl -s https://detect.synopsys.com/detect.sh | bash`처럼 스크립트를 직접 받아 실행하는 방식은 쓰지 않습니다.
- **secret**: `BLACKDUCK_TOKEN`은 org 공용 secret입니다(11절).
- **스캔 모드 기본값**
  - PR에서는 `RAPID`를 씁니다.
  - 기본 브랜치 push와 schedule에서는 `INTELLIGENT`를 씁니다.

### Jenkins 원본과 변환 규칙

| Jenkins 원본 | 변환 |
|---|---|
| `synopsys_detect 'detect.project.name=X detect.project.version.name=Y'` | `inner-actions/blackduck-scan@v2` + `with: { project-name: X, version-name: Y }` |
| `sh 'bash <(curl -s .../detect.sh) --blackduck.url=... --detect.project.name=X'` | 위와 같음. `--blackduck.url`은 Action에 들어 있으므로 옮기지 않습니다. |
| `--detect.policy.check.fail.on.severities=BLOCKER` | `with: { fail-on-severity: BLOCKER }` |

### 예시

```yaml
  blackduck:
    runs-on: [self-hosted, linux, x64, security]
    needs: build
    steps:
      - uses: actions/checkout@v4
      - uses: inner-actions/blackduck-scan@v2
        with:
          project-name: my-service
          version-name: ${{ github.ref_name }}
          scan-mode: ${{ github.event_name == 'pull_request' && 'RAPID' || 'INTELLIGENT' }}
          fail-on-severity: BLOCKER
        env:
          BLACKDUCK_TOKEN: ${{ secrets.BLACKDUCK_TOKEN }}
```

## 13. 빌드 알림 (메일, 메신저)

Jenkins `post` 블록의 알림을 Actions로 바꾸는 규칙입니다.

| Jenkins | Actions |
|---|---|
| `mail to: 'a@example.com', subject: ..., body: ...` | `inner-actions/notify-mail@v1` + `with: { to, subject, body }` |
| `emailext(...)` | `inner-actions/notify-mail@v1`. 템플릿(`${DEFAULT_CONTENT}` 등)은 옮기지 않고 TODO로 남깁니다. |
| `slackSend channel: '#ch', message: ...` | `inner-actions/notify-messenger@v1` + `with: { channel: ch, message: ..., status: ${{ job.status }} }` + `env: { MESSENGER_WEBHOOK: ${{ secrets.MESSENGER_WEBHOOK }} }` |

- 사내에는 Slack이 없습니다. Slack 알림은 사내 메신저 알림으로 바꿉니다.
- `post { failure { ... } }`에 있던 알림은 `if: failure()`, `post { always { ... } }`에 있던 알림은 `if: always()`를 붙여 job의 마지막 step으로 둡니다.

## 14. 변환 예시 (Declarative Pipeline 전체)

### Jenkins 원본

```groovy
pipeline {
  agent { label 'linux' }
  tools { jdk 'jdk17' }
  options { timeout(time: 30, unit: 'MINUTES') }
  stages {
    stage('Build') {
      steps {
        configFileProvider([configFile(fileId: 'maven-settings', variable: 'MVN_SETTINGS')]) {
          sh 'mvn -B -s $MVN_SETTINGS clean package'
        }
      }
    }
    stage('Upload') {
      when { branch 'main' }
      steps {
        withCredentials([usernamePassword(credentialsId: 'nexus-deploy', usernameVariable: 'U', passwordVariable: 'P')]) {
          sh 'mvn -B deploy -Dnexus.user=$U -Dnexus.password=$P'
        }
      }
    }
  }
  post {
    always { junit 'target/surefire-reports/*.xml' }
    failure { slackSend channel: '#build-alert', message: "Failed: ${env.JOB_NAME}" }
  }
}
```

### 변환 결과

```yaml
name: build
on:
  push:
    branches: [main]
  pull_request:
jobs:
  build:
    runs-on: [self-hosted, linux, x64, standard]
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@v4
      - uses: inner-actions/setup-mirror@v1
        with:
          tools: maven
      - name: Build
        run: mvn -B clean package
      - name: Upload
        if: github.ref == 'refs/heads/main'
        run: mvn -B deploy -Dnexus.user=$U -Dnexus.password=$P
        env:
          U: ${{ secrets.NEXUS_USERNAME }}
          P: ${{ secrets.NEXUS_PASSWORD }}
      - uses: inner-actions/junit-report@v1
        if: always()
        with:
          report-paths: target/surefire-reports/*.xml
      - uses: inner-actions/notify-messenger@v1
        if: failure()
        with:
          channel: build-alert
          message: "Failed: ${{ github.workflow }}"
          status: ${{ job.status }}
        env:
          MESSENGER_WEBHOOK: ${{ secrets.MESSENGER_WEBHOOK }}
```

### 적용한 규칙

| 원본 | 적용한 규칙 |
|---|---|
| `label 'linux'` | 10절 |
| `tools { jdk 'jdk17' }` | 3절, 9절. 기본 JDK가 17이므로 생략합니다. |
| `timeout` | 9절 |
| `configFileProvider` | 8절 |
| `when { branch }` | 9절 |
| `withCredentials` | 11절. 공용 secret인 `NEXUS_*`를 사용 |
| `junit` | 9절 |
| `slackSend` | 13절 |

- 트리거(`on:`)는 원본에 `triggers`가 없어서 사내 기본값을 썼습니다. 이 기본값은 15절에 있습니다.

## 15. 트리거 기본값

Jenkinsfile에 `triggers`가 없을 때 쓰는 기본값입니다.

- **기본값**
  ```yaml
  on:
    push:
      branches: [main]
    pull_request:
  ```
  - `main`에 push될 때와 PR이 열릴 때 실행합니다.
- 저장소의 기본 브랜치가 `main`이 아니면(예: `master`, `develop`), `branches`를 그 이름으로 바꿉니다.
- 수동 실행이 필요하면(Jenkins에서 "Build Now"로만 돌리던 job) `workflow_dispatch:`를 추가합니다.

## 16. 변환하지 않는 항목 (TODO로 남김)

아래 항목은 자동으로 변환하지 않습니다. `# TODO(j2a): ...` 주석을 남기고, 변환 보고서의 "미변환 항목"에 기록합니다.

| 항목 | 이유 |
|---|---|
| Kubernetes pod agent (`agent { kubernetes { } }`, Scripted `podTemplate`) | 사내에 해당 runner가 없습니다. 그 안의 stage도 job으로 만들지 않습니다. |
| 소스가 없는 Shared Library 호출 | 실제로 무엇을 하는지 알 수 없습니다. |
| `options { retry(n) }` | Actions에 같은 문법이 없습니다. |
| `build job:`, `copyArtifacts` | 다른 job, 저장소, 권한 정보가 필요합니다. |
| `lock`, `milestone` | 같은 동작이 없습니다. |
| `input`의 승인자, 환경 이름 | 저장소 환경 설정이 필요합니다. |
| `emailext` 템플릿 | 사내 메일 Action은 템플릿을 지원하지 않습니다. |
| 가이드 표에 없는 Jenkins 플러그인 step | 매핑 근거가 없습니다. |
| Scripted Pipeline의 Groovy 로직 (`for`, `def`, `try/catch` 등) | 자주 쓰는 패턴이 아니면 변환하지 않습니다. |
| `publishHTML`, `jacoco`, `recordIssues` 등 리포트 게시 플러그인 | 사내에 대응하는 Action이 없습니다. 리포트 파일이 필요하면 `actions/upload-artifact@v3`로 올리는 것을 검토합니다. |
| `container('<이름>') { }` 블록 (Kubernetes pod 안의 컨테이너 전환) | 사내에 Kubernetes pod runner가 없습니다. |
| `currentBuild.description`, `currentBuild.displayName` 변경 | Actions에는 실행 설명을 바꾸는 문법이 없습니다. |

## 17. Jenkins 내장 변수와 환경 변수 설정

Jenkinsfile에서 쓰는 Jenkins 내장 변수와 `env.X` 설정을 Actions로 바꾸는 규칙입니다. 빌드 번호(`BUILD_NUMBER`), 커밋 해시(`GIT_COMMIT`), 브랜치 이름(`BRANCH_NAME`)으로 이미지 태그·버전·알림 메시지를 만들던 부분은 Actions의 `github` 컨텍스트와 기본 환경 변수로 바꿉니다.

| Jenkins 변수 | Actions 식 (`if`, `with`, `env` 값) | `run` 셸 안의 변수 |
|---|---|---|
| `BUILD_NUMBER`, `BUILD_ID` | `${{ github.run_number }}` | `$GITHUB_RUN_NUMBER` |
| `GIT_COMMIT` | `${{ github.sha }}` | `$GITHUB_SHA` |
| `BRANCH_NAME`, `GIT_BRANCH` | `${{ github.ref_name }}` | `$GITHUB_REF_NAME` |
| `JOB_NAME` | `${{ github.workflow }}` | `$GITHUB_WORKFLOW` |
| `WORKSPACE` | `${{ github.workspace }}` | `$GITHUB_WORKSPACE` |
| `BUILD_URL` | `${{ github.server_url }}/${{ github.repository }}/actions/runs/${{ github.run_id }}` | `$GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID` |
| `CHANGE_ID` (PR 번호) | `${{ github.event.pull_request.number }}` | 없음. 필요하면 step `env`로 넘깁니다. |
| `currentBuild.result`, `currentBuild.currentResult` | `${{ job.status }}` | 없음 |

- 표에 없는 Jenkins 내장 변수는 TODO로 남깁니다.
- `script { env.<이름> = '<값>' }`은 step `- run: echo "<이름>=<값>" >> "$GITHUB_ENV"`로 바꿉니다. 다음 step부터 `${{ env.<이름> }}`이나 셸 변수 `$<이름>`으로 읽습니다.
- `script { env.<이름> = sh(script: '<명령>', returnStdout: true).trim() }`은 `- run: echo "<이름>=$(<명령>)" >> "$GITHUB_ENV"`로 바꿉니다.
- `script` 안에 `if`, `for`, `def` 같은 Groovy 로직이 섞여 있으면 변환하지 않고 TODO로 남깁니다(16절).
- `stash name: '<이름>'`과 `unstash '<이름>'`은 `actions/upload-artifact@v3`와 `actions/download-artifact@v3`의 `with: { name: <이름> }`으로 바꿉니다.
- **기본값**: `archiveArtifacts`처럼 원본에 이름이 없는 산출물을 올릴 때 `actions/upload-artifact@v3`의 `name`은 `artifact`입니다.

## 18. 값 변환 규칙 (단위, 시간대)

Jenkins 값을 Actions로 옮길 때 단위나 시간대를 계산해서 바꿔야 하는 경우입니다. 변환 검사기도 이 표를 읽어, 바꾼 값이 원본 값을 표대로 계산한 것인지 확인합니다. 표에 없는 계산은 하지 않습니다.

| Jenkins 원본 | Actions 필드 | 계산 | 예 |
|---|---|---|---|
| `timeout(time: <값>, unit: 'MINUTES')` | `timeout-minutes` | 그대로 | `timeout(time: 30, unit: 'MINUTES')` → `timeout-minutes: 30` |
| `timeout(time: <값>, unit: 'HOURS')` | `timeout-minutes` | × 60 | `timeout(time: 2, unit: 'HOURS')` → `timeout-minutes: 120` |
| `timeout(time: <값>, unit: 'SECONDS')` | `timeout-minutes` | ÷ 60 올림 | `timeout(time: 90, unit: 'SECONDS')` → `timeout-minutes: 2` |
| `cron('<값>')` | `cron` | KST → UTC | `cron('H 5 * * 2-6')` → `cron: '0 20 * * 1-5'` |

- 값은 원본 줄과 이 표의 줄을 함께 인용합니다.

### cron을 UTC로 바꾸는 법

Jenkins 서버는 한국 시간(KST, UTC+9)으로 cron을 실행하고, Actions `schedule`은 UTC로 실행합니다. 같은 시각에 돌게 하려면 다음 순서로 바꿉니다. cron의 다섯 칸은 차례로 분, 시, 일, 월, 요일입니다.

1. `H`를 0으로 바꿉니다. `H/15`처럼 간격이 붙은 `H`는 `*/15`로 씁니다.
2. 시(두 번째 칸)에서 9를 뺍니다.
3. 결과가 0보다 작으면 24를 더하고, 요일(다섯 번째 칸)을 하루 앞으로 당깁니다. 월요일(1)은 일요일(0)이, 일요일(0)은 토요일(6)이 됩니다.

| Jenkins (KST) | Actions (UTC) | 설명 |
|---|---|---|
| `cron('H 12 * * 1-5')` | `cron: '0 3 * * 1-5'` | 평일 12시. 날짜가 바뀌지 않습니다. |
| `cron('H 2 * * *')` | `cron: '0 17 * * *'` | 매일 2시. 전날 17시가 되지만 요일이 `*`라 그대로입니다. |
| `cron('H 5 * * 2-6')` | `cron: '0 20 * * 1-5'` | 화~토 5시. 전날 20시가 되어 요일도 월~금으로 당깁니다. |
| `cron('H/15 * * * *')` | `cron: '*/15 * * * *'` | 15분마다. 시각이 정해져 있지 않아 그대로입니다. |

다음 경우는 한 줄로 바꿀 수 없으므로 TODO로 남깁니다.

- 날짜가 바뀌는데 일(세 번째 칸)이나 월(네 번째 칸)이 지정된 경우. 예: `cron('H 3 1 * *')`(매월 1일 3시는 UTC로 전달 말일)
- 날짜가 바뀌는 시각과 안 바뀌는 시각이 섞였는데 요일이 지정된 경우. 예: `cron('H 3,12 * * 1')`
- 범위를 준 `H`. 예: `cron('H(0-29) 3 * * *')`
