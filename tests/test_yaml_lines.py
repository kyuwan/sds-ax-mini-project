"""yml 줄마다 출처 붙이기 테스트 (T28)."""

from j2a.graph.state import Citation
from j2a.yaml_lines import annotate, path_lines

YML = """\
name: ci
on:
  push:
    branches: [main]
jobs:
  build:
    runs-on: [self-hosted, linux]
    steps:
      - uses: actions/checkout@v4
      - name: 빌드
        run: |
          make build
          make test
"""


def test_path_lines_maps_keys_and_items():
    lines = path_lines(YML)
    assert lines["name"] == 1
    assert lines["on"] == 2  # on을 불리언으로 읽지 않는다
    assert lines["on.push.branches"] == 4
    assert lines["on.push.branches[0]"] == 4
    assert lines["jobs.build.runs-on"] == 7
    assert lines["jobs.build.steps[0]"] == 9
    assert lines["jobs.build.steps[0].uses"] == 9
    assert lines["jobs.build.steps[1].run"] == 11


def test_path_lines_broken_yaml_is_empty():
    assert path_lines("jobs: [\n") == {}
    assert path_lines("") == {}


def cite(path: str, source: str) -> Citation:
    return Citation(yaml_path=path, value="v", source=source)


def test_annotate_puts_sources_on_lines():
    citations = [
        cite("jobs.build.runs-on", "data/guide/a.md:10"),
        cite("jobs.build.runs-on", "data/guide/a.md:10"),  # 중복은 한 번만
        cite("jobs.build.steps[0].uses", "data/guide/a.md:20"),
        cite("jobs.build.steps[1].run", "Jenkinsfile:5"),
        cite("jobs.deploy", "Jenkinsfile:9"),  # 없는 경로
    ]
    rows, unplaced = annotate(YML, citations)
    assert len(rows) == len(YML.splitlines())
    assert rows[6].number == 7 and rows[6].sources == ["data/guide/a.md:10"]
    assert rows[8].sources == ["data/guide/a.md:20"]
    assert rows[10].sources == ["Jenkinsfile:5"]
    assert rows[0].sources == []
    assert [c.yaml_path for c in unplaced] == ["jobs.deploy"]
